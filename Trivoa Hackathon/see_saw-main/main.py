import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

PROJECT_ROOT = Path(__file__).resolve().parent
BACKEND_ROOT = PROJECT_ROOT / "sentinel-backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BACKEND_ROOT / ".env")

TARGET_URL = os.getenv("TARGET_URL", "").rstrip("/")
SERVICE_NAME = (
    os.getenv("TARGET_SERVICE_NAME")
    or urlparse(TARGET_URL).hostname
    or "target-app"
)

import time

from agent.action_policy import HEALING_ACTIONS, OBSERVE_ONLY_ACTIONS
from agent.decision_engine import evaluate_recommendation
from agent.log_summarizer import summarize_error_logs
from agent.orchestrator import normalize_healing_suggestions, normalize_investigation_report
from agent.tools import check_target_health, get_recent_logs
from auth import create_access_token, get_auth_config, verify_access_token, verify_credentials
from config_store import (
    add_or_update_target,
    get_healing_policy,
    get_integrations_public,
    get_mcp_servers,
    get_primary_api_target,
    get_target_for_service,
    get_targets,
    is_setup_completed,
    remove_mcp_server,
    remove_target,
    save_unified_connections,
    set_setup_completed,
    update_healing_policy,
    update_integrations,
    upsert_mcp_server,
)
import database
from database import (
    get_config_storage_status,
    get_incident,
    get_incident_investigations,
    get_investigation,
    get_open_incident,
    get_recent_incidents,
    get_recent_investigations,
    get_recent_metrics,
    resolve_incident,
    save_incident,
    save_investigation,
    save_metrics,
    update_incident,
    update_investigation,
)
import asyncio
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from agent.code_assistant import analyze_code_file, assist_code_edit
from detection import detect_incident, get_thresholds, set_thresholds
from integrations.env_auditor import audit_environment_variables
from integrations.github_client import (
    github_commit_file,
    github_create_fix_pr,
    github_get_tree,
    github_list_branches,
    github_read_file,
)
from integrations.mcp_client import discover_mcp_tools
from integrations.render_client import (
    delete_render_env_var,
    get_render_deploys,
    get_render_env_vars,
    get_render_service_status,
    redeploy_render_service,
    restart_render_service,
    rollback_render_service,
    update_render_env_var,
)
from integrations.supabase_studio import (
    delete_table_row,
    get_table_rows,
    insert_table_row,
    list_tables,
    update_table_row,
)
from integrations.vercel_client import (
    delete_vercel_env_var,
    get_vercel_deployments,
    get_vercel_env_vars,
    redeploy_vercel_project,
    rollback_vercel_deployment,
    update_vercel_env_var,
)
from monitoring import collect_metrics, probe_target_health
from recovery.executor import execute_recovery
from recovery.verifier import verify_recovery

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sentinel")

latest_metrics = {"status": "starting", "service_name": SERVICE_NAME}
latest_metrics_by_service: dict[str, dict] = {}
active_incident = None
active_incidents: dict[str, dict | None] = {}
_auto_heal_tasks: dict[str, asyncio.Task] = {}
_last_auto_heal_at: dict[str, float] = {}


def _active_service_name() -> str:
    primary = get_primary_api_target()
    return (primary or {}).get("service_name") or SERVICE_NAME


async def _auto_heal_incident(incident: dict):
    incident_id = str(incident["id"])
    service_name = incident.get("service_name") or _active_service_name()
    try:
        from agent.autonomous_orchestrator import run_autonomous_agent

        logger.info("Starting autonomous investigation & self-healing for incident %s (%s)", incident_id, service_name)
        autonomous_result = await run_autonomous_agent(incident)
        report = autonomous_result["investigation"]
        if "decision" not in report or report["decision"] is None:
            report["decision"] = evaluate_recommendation(report)
        await run_in_threadpool(save_investigation, incident_id, report)

        recovery_exec = report.get("recovery_execution") or {}
        verification = report.get("recovery_verification") or {}
        if recovery_exec.get("success") and verification.get("verified") and recovery_exec.get("action") != "github_create_pr":
            target = get_target_for_service(service_name)
            if target:
                fresh = await collect_metrics(target["url"], target.get("target_type", "api"))
                fresh["status"] = "running"
                fresh["service_name"] = service_name
                fresh["target_url"] = target["url"]
                fresh["target_type"] = target.get("target_type", "api")
                fresh["collected_at"] = datetime.now(timezone.utc).isoformat()
                latest_metrics_by_service[service_name] = fresh
                await asyncio.to_thread(save_metrics, fresh, service_name)
                await sync_incident(fresh, service_name, allow_auto_heal=False)
    except Exception:
        logger.exception("Autonomous self-healing failed for incident %s", incident_id)
    finally:
        _auto_heal_tasks.pop(service_name, None)


def _maybe_schedule_auto_heal(incident: dict, service_name: str):
    if not os.getenv("ADAPTION_API_KEY"):
        return
    policy = get_healing_policy()
    if not policy.get("auto_heal_enabled"):
        return
    existing_task = _auto_heal_tasks.get(service_name)
    if existing_task and not existing_task.done():
        return
    now = time.monotonic()
    cooldown = float(policy.get("cooldown_seconds", 120))
    if now - _last_auto_heal_at.get(service_name, 0.0) < cooldown:
        return
    _last_auto_heal_at[service_name] = now
    _auto_heal_tasks[service_name] = asyncio.create_task(_auto_heal_incident(dict(incident)))


async def sync_incident(metrics: dict, service_name: str | None = None, allow_auto_heal: bool = False):
    global active_incident

    target_service = service_name or _active_service_name()
    current_incident = (
        active_incident
        if service_name is None
        else active_incidents.get(target_service)
    )

    detected = detect_incident(metrics)
    if detected is None:
        if current_incident:
            await asyncio.to_thread(resolve_incident, current_incident["id"])
            logger.info("Resolved incident %s for %s", current_incident["id"], target_service)
            active_incidents[target_service] = None
            if service_name is None or target_service == _active_service_name():
                active_incident = None
        return

    if current_incident is None:
        current_incident = await asyncio.to_thread(
            get_open_incident,
            target_service,
        )

    if current_incident is None:
        current_incident = await asyncio.to_thread(
            save_incident,
            detected,
            target_service,
        )
        if current_incident:
            logger.warning(
                "Opened %s incident %s for %s",
                detected["severity"],
                current_incident["id"],
                target_service,
            )
            if allow_auto_heal:
                _maybe_schedule_auto_heal(current_incident, target_service)
        active_incidents[target_service] = current_incident
        if service_name is None or target_service == _active_service_name():
            active_incident = current_incident
        return

    changes = {
        "severity": detected["severity"],
        "description": detected["description"],
    }
    if any(current_incident.get(key) != value for key, value in changes.items()):
        await asyncio.to_thread(update_incident, current_incident["id"], changes)
        current_incident.update(changes)
    active_incidents[target_service] = current_incident
    if service_name is None or target_service == _active_service_name():
        active_incident = current_incident


async def _collect_and_persist_target(target: dict, allow_auto_heal: bool = False) -> dict:
    service_name = target["service_name"]
    target_type = target.get("target_type", "api")
    data = await collect_metrics(target_url=target["url"], target_type=target_type)
    data["status"] = "running"
    data["service_name"] = service_name
    data["target_url"] = target["url"]
    data["target_type"] = target_type
    data["collected_at"] = datetime.now(timezone.utc).isoformat()
    latest_metrics_by_service[service_name] = data

    try:
        await asyncio.to_thread(save_metrics, data, service_name)
    except Exception:
        logger.exception("Could not save metrics for %s", service_name)
    try:
        await sync_incident(data, service_name, allow_auto_heal=allow_auto_heal)
    except Exception:
        logger.exception("Could not update incident state for %s", service_name)
    return data


async def monitoring_loop():
    global latest_metrics, active_incident

    while True:
        try:
            targets = get_targets()
            if not targets:
                latest_metrics = {
                    "status": "running",
                    "service_name": SERVICE_NAME,
                    "collected_at": datetime.now(timezone.utc).isoformat(),
                    "cpu_percent": None,
                    "memory_mb": None,
                    "p95_latency_ms": None,
                    "monitoring_latency_ms": None,
                    "is_healthy": False,
                    "monitoring_error": "No target URL configured. Add a target URL in Settings.",
                    "targets": [],
                }
            else:
                collected = await asyncio.gather(
                    *(_collect_and_persist_target(target, allow_auto_heal=True) for target in targets)
                )
                primary = get_primary_api_target()
                primary_name = (primary or {}).get("service_name")
                primary_data = next(
                    (item for item in collected if item.get("service_name") == primary_name),
                    collected[0],
                )
                latest_metrics = {
                    **primary_data,
                    "targets": collected,
                }
        except Exception:
            logger.exception("Monitoring collection failed")

        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(monitoring_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


_cors_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
]
for _origin in os.getenv("CORS_ORIGINS", "").split(","):
    _cleaned_origin = _origin.strip().rstrip("/")
    if _cleaned_origin and _cleaned_origin not in _cors_origins:
        _cors_origins.append(_cleaned_origin)

app = FastAPI(title="SeeSaw", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^https://[a-zA-Z0-9-]+\.vercel\.app$",
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def backend_health():
    return {"status": "ok", "service": "SeeSaw"}

class LoginRequest(BaseModel):
    username: str
    password: str


def require_operator(authorization: str | None = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required.")
    token = authorization[7:].strip()
    username = verify_access_token(token)
    if not username:
        raise HTTPException(status_code=401, detail="Invalid or expired session token.")
    return username


@app.get("/")
def home():
    return {
        "message": "SeeSaw is running",
        "endpoints": [
            "/auth/login",
            "/status",
            "/services",
            "/metrics",
            "/logs",
            "/incidents",
            "/audit",
            "/recovery",
            "/settings",
        ],
    }


@app.get("/auth/info")
def auth_info():
    default_user, _, using_defaults = get_auth_config()
    return {
        "auth_required": True,
        "using_default_credentials": using_defaults,
        "default_username": default_user if using_defaults else None,
    }


@app.post("/auth/login")
def login(payload: LoginRequest):
    if not verify_credentials(payload.username, payload.password):
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    cleaned_user = payload.username.strip()
    token, expires_at = create_access_token(cleaned_user)
    return {
        "token": token,
        "username": cleaned_user,
        "expires_at": expires_at,
    }


@app.get("/auth/me")
def auth_me(username: str = Depends(require_operator)):
    return {"authenticated": True, "username": username}


@app.get("/status")
def get_status(_: str = Depends(require_operator)):
    return latest_metrics


@app.get("/services")
async def services(_: str = Depends(require_operator)):
    targets = get_targets()
    if not targets:
        return []
    health_results = await asyncio.gather(
        *(probe_target_health(target["url"], target.get("target_type", "api")) for target in targets)
    )
    items = []
    for target, health in zip(targets, health_results):
        service_name = target["service_name"]
        cached = latest_metrics_by_service.get(service_name) or {
            "status": latest_metrics.get("status", "starting"),
            "service_name": service_name,
            "target_url": target["url"],
            "target_type": target.get("target_type", "api"),
            "cpu_percent": None,
            "memory_mb": None,
            "p95_latency_ms": None,
            "monitoring_latency_ms": None,
            "is_healthy": bool(health.get("is_healthy")),
        }
        items.append({
            "id": target["id"],
            "service_name": service_name,
            "url": target["url"],
            "target_type": target.get("target_type", "api"),
            "status": "healthy" if health.get("is_healthy") else "unhealthy",
            "checked_at": cached.get("collected_at") or latest_metrics.get("collected_at"),
            "health": health,
            "metrics": cached,
        })
    return items


@app.get("/metrics")
async def metrics(
    limit: int = Query(default=100, ge=1, le=500),
    service_name: str | None = Query(default=None),
    _: str = Depends(require_operator),
):
    return await run_in_threadpool(get_recent_metrics, limit, service_name)


@app.get("/logs")
async def logs(
    limit: int = Query(default=50, ge=1, le=100),
    service_name: str | None = Query(default=None),
    _: str = Depends(require_operator),
):
    return await run_in_threadpool(get_recent_logs, limit, service_name)


class LogSummarizeRequest(BaseModel):
    limit: int = 100
    service_name: str | None = None


@app.post("/logs/summarize")
async def summarize_logs(
    payload: LogSummarizeRequest | None = None,
    _: str = Depends(require_operator),
):
    req = payload or LogSummarizeRequest()
    safe_limit = max(1, min(int(req.limit), 200))
    return await run_in_threadpool(summarize_error_logs, safe_limit, req.service_name)


@app.get("/incidents")
async def incidents(
    limit: int = Query(default=100, ge=1, le=500),
    _: str = Depends(require_operator),
):
    return await run_in_threadpool(get_recent_incidents, limit)


@app.get("/audit")
async def audit(
    limit: int = Query(default=100, ge=1, le=500),
    _: str = Depends(require_operator),
):
    incident_rows, investigation_rows = await asyncio.gather(
        run_in_threadpool(get_recent_incidents, limit),
        run_in_threadpool(get_recent_investigations, limit),
    )
    incident_service_by_id = {
        incident["id"]: incident.get("service_name")
        for incident in incident_rows
        if incident.get("id")
    }
    events = []
    for incident in incident_rows:
        events.append({
            "id": f"incident-{incident['id']}",
            "event_type": f"incident_{incident.get('status', 'opened')}",
            "occurred_at": incident.get("resolved_at") or incident.get("created_at"),
            "description": incident.get("description"),
            "service_name": incident.get("service_name"),
            "severity": incident.get("severity"),
            "incident_id": incident["id"],
        })
    for investigation in investigation_rows:
        service_name = incident_service_by_id.get(investigation.get("incident_id")) or SERVICE_NAME
        events.append({
            "id": f"investigation-{investigation['id']}",
            "event_type": "investigation_completed",
            "occurred_at": investigation.get("created_at"),
            "description": investigation.get("summary"),
            "service_name": service_name,
            "incident_id": investigation.get("incident_id"),
            "model_used": investigation.get("model_used"),
        })
        report = investigation.get("report") or {}
        execution = report.get("recovery_execution")
        if isinstance(execution, dict):
            ev_type = (
                "recovery_auto_healed"
                if execution.get("success") and execution.get("auto_executed")
                else ("recovery_executed" if execution.get("success") else "recovery_failed")
            )
            extra = f" (PR: {execution['pr_url']})" if execution.get("pr_url") else ""
            events.append({
                "id": f"recovery-{investigation['id']}",
                "event_type": ev_type,
                "occurred_at": execution.get("executed_at") or investigation.get("created_at"),
                "description": (
                    f"Action '{execution.get('action')}' "
                    f"{'succeeded' if execution.get('success') else 'failed'}{extra}"
                    + (f": {execution.get('error')}" if execution.get("error") else "")
                ),
                "service_name": service_name,
                "incident_id": investigation.get("incident_id"),
            })
    events.sort(key=lambda event: event.get("occurred_at") or "", reverse=True)
    return events[:limit]


class RecoveryApprovalRequest(BaseModel):
    approved: bool = False
    operator: str | None = None


def _build_recovery_item(investigation: dict) -> dict | None:
    report = investigation.get("report") or {}
    recommendation = report.get("recommended_action") or {}
    if not recommendation:
        return None
    decision = report.get("decision") or evaluate_recommendation(report)
    execution = report.get("recovery_execution")
    if isinstance(execution, dict):
        execution_status = "executed" if execution.get("success") else "failed"
    elif decision.get("allowed") and decision.get("requires_approval"):
        execution_status = "awaiting_approval"
    else:
        execution_status = "not_executed"
    return {
        "id": investigation["id"],
        "incident_id": investigation.get("incident_id"),
        "created_at": investigation.get("created_at"),
        "summary": investigation.get("summary"),
        "recommended_action": recommendation,
        "decision": decision,
        "execution_status": execution_status,
        "auto_executed": bool(execution.get("auto_executed")) if isinstance(execution, dict) else False,
        "recovery_execution": execution,
        "verification": report.get("recovery_verification"),
    }


@app.get("/recovery")
async def recovery(
    limit: int = Query(default=100, ge=1, le=500),
    _: str = Depends(require_operator),
):
    investigations = await run_in_threadpool(get_recent_investigations, limit)
    actions = []
    for investigation in investigations:
        item = _build_recovery_item(investigation)
        if item is not None:
            actions.append(item)
    return actions


@app.post("/recovery/{investigation_id}/approve")
async def approve_recovery(
    investigation_id: str,
    payload: RecoveryApprovalRequest,
    operator_user: str = Depends(require_operator),
):
    if not payload.approved:
        raise HTTPException(
            status_code=400,
            detail="Explicit human approval (approved=true) is required before executing recovery.",
        )

    investigation = await run_in_threadpool(get_investigation, investigation_id)
    if investigation is None:
        raise HTTPException(status_code=404, detail="Investigation not found")

    report = dict(investigation.get("report") or {})
    decision = evaluate_recommendation(report)
    action = decision.get("action", "none")

    if not decision.get("allowed") or action not in HEALING_ACTIONS or action in OBSERVE_ONLY_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Recommended action '{action}' is not eligible for recovery execution.",
        )

    existing_execution = report.get("recovery_execution")
    if isinstance(existing_execution, dict) and existing_execution.get("success"):
        raise HTTPException(
            status_code=409,
            detail="Recovery action has already been executed for this investigation.",
        )

    incident = await run_in_threadpool(get_incident, str(investigation["incident_id"]))
    service_name = (incident or {}).get("service_name")
    reason = (report.get("recommended_action") or {}).get("reason")
    execution_result = await execute_recovery(
        action,
        str(investigation["incident_id"]),
        reason=reason,
        service_name=service_name,
        report=report,
    )
    verification = (
        await verify_recovery(
            service_name=service_name,
            action=action,
            execution_result=execution_result,
        )
        if execution_result.get("success")
        else None
    )

    report["decision"] = decision
    report["recovery_execution"] = {
        **execution_result,
        "approved": True,
        "approved_by": payload.operator or operator_user or "operator",
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }
    report["recovery_verification"] = verification

    await run_in_threadpool(update_investigation, investigation_id, report)
    updated = {**investigation, "report": report}
    return _build_recovery_item(updated)


class ThresholdUpdateRequest(BaseModel):
    cpu_warning: float
    cpu_critical: float
    latency_warning_ms: float
    latency_critical_ms: float


class TargetUpsertRequest(BaseModel):
    url: str
    service_name: str | None = None
    target_type: str | None = None
    id: str | None = None


class HealingPolicyUpdateRequest(BaseModel):
    auto_heal_enabled: bool | None = None
    cooldown_seconds: int | None = None
    action_modes: dict[str, str] | None = None


class IntegrationsUpdateRequest(BaseModel):
    render_api_key: str | None = None
    render_service_id: str | None = None
    vercel_token: str | None = None
    vercel_project_id: str | None = None
    vercel_team_id: str | None = None
    github_token: str | None = None
    github_repo: str | None = None
    github_base_branch: str | None = None
    supabase_access_token: str | None = None
    recovery_token: str | None = None


class McpServerUpsertRequest(BaseModel):
    name: str
    transport: str = "http"
    url: str = ""
    command: str = ""
    args: list[str] = []
    auth_token: str | None = None
    enabled: bool = True
    auto_approve_tools: bool = False
    id: str | None = None


class UnifiedConnectionsRequest(BaseModel):
    render_url: str | None = None
    render_service_name: str | None = None
    vercel_url: str | None = None
    vercel_service_name: str | None = None
    render_api_key: str | None = None
    render_service_id: str | None = None
    vercel_token: str | None = None
    vercel_project_id: str | None = None
    vercel_team_id: str | None = None
    github_token: str | None = None
    github_repo: str | None = None
    github_base_branch: str | None = None
    supabase_access_token: str | None = None
    recovery_token: str | None = None


def _build_settings_response() -> dict:
    targets = get_targets()
    config_storage = get_config_storage_status()
    return {
        "setup_completed": is_setup_completed(),
        "service_name": _active_service_name(),
        "monitoring_interval_seconds": 5,
        "target_configured": bool(targets),
        "targets": targets,
        "llm_configured": bool(os.getenv("ADAPTION_API_KEY")),
        "storage_backend": "supabase" if database.supabase is not None else "sqlite",
        "storage_note": database.storage_fallback_reason,
        "config_storage_backend": config_storage["config_storage_backend"],
        "config_storage_note": config_storage["config_storage_note"],
        "primary_model": os.getenv("LLM_PRIMARY_MODEL", "glm-5.2"),
        "fallback_model": os.getenv("LLM_FALLBACK_MODEL", "deepseek-v4-flash"),
        "thresholds": get_thresholds(),
        "healing_policy": get_healing_policy(),
        "integrations": get_integrations_public(),
        "mcp_servers": get_mcp_servers(include_secrets=False),
    }


@app.get("/settings")
def settings(_: str = Depends(require_operator)):
    return _build_settings_response()


@app.put("/settings/connections")
async def update_unified_connections(
    payload: UnifiedConnectionsRequest,
    _: str = Depends(require_operator),
):
    integration_fields = {
        "render_api_key": payload.render_api_key,
        "render_service_id": payload.render_service_id,
        "vercel_token": payload.vercel_token,
        "vercel_project_id": payload.vercel_project_id,
        "vercel_team_id": payload.vercel_team_id,
        "github_token": payload.github_token,
        "github_repo": payload.github_repo,
        "github_base_branch": payload.github_base_branch,
        "supabase_access_token": payload.supabase_access_token,
        "recovery_token": payload.recovery_token,
    }
    try:
        saved_targets = save_unified_connections(
            render_url=payload.render_url,
            render_service_name=payload.render_service_name,
            vercel_url=payload.vercel_url,
            vercel_service_name=payload.vercel_service_name,
            integration_updates=integration_fields,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    for target in saved_targets:
        try:
            data = await _collect_and_persist_target(target)
            if target.get("id") == (get_primary_api_target() or {}).get("id"):
                global latest_metrics
                latest_metrics = {**data, "targets": list(latest_metrics_by_service.values())}
        except Exception:
            logger.exception("Initial probe failed for target %s", target["url"])
    return _build_settings_response()


@app.post("/settings/complete-setup")
def complete_setup(_: str = Depends(require_operator)):
    set_setup_completed(True)
    return _build_settings_response()


@app.put("/settings/healing-policy")
def update_settings_healing_policy(
    payload: HealingPolicyUpdateRequest,
    _: str = Depends(require_operator),
):
    try:
        update_healing_policy(
            auto_heal_enabled=payload.auto_heal_enabled,
            cooldown_seconds=payload.cooldown_seconds,
            action_modes=payload.action_modes,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _build_settings_response()


@app.put("/settings/integrations")
def update_settings_integrations(
    payload: IntegrationsUpdateRequest,
    _: str = Depends(require_operator),
):
    try:
        update_integrations(payload.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _build_settings_response()


@app.post("/settings/mcp-servers")
def upsert_settings_mcp_server(
    payload: McpServerUpsertRequest,
    _: str = Depends(require_operator),
):
    try:
        upsert_mcp_server(
            name=payload.name,
            transport=payload.transport,
            url=payload.url,
            command=payload.command,
            args=payload.args,
            auth_token=payload.auth_token,
            enabled=payload.enabled,
            auto_approve_tools=payload.auto_approve_tools,
            server_id=payload.id,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _build_settings_response()


@app.delete("/settings/mcp-servers/{server_id}")
def delete_settings_mcp_server(
    server_id: str,
    _: str = Depends(require_operator),
):
    if not remove_mcp_server(server_id):
        raise HTTPException(status_code=404, detail="MCP server not found")
    return _build_settings_response()


@app.post("/settings/mcp-servers/{server_id}/discover")
async def discover_settings_mcp_server(
    server_id: str,
    _: str = Depends(require_operator),
):
    result = await run_in_threadpool(discover_mcp_tools, server_id)
    if not result.get("success") and "not found" in str(result.get("error", "")).lower():
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@app.get("/integrations/env-audit")
async def env_audit(_: str = Depends(require_operator)):
    return await run_in_threadpool(audit_environment_variables)


@app.put("/settings/thresholds")
def update_settings_thresholds(
    payload: ThresholdUpdateRequest,
    _: str = Depends(require_operator),
):
    try:
        set_thresholds(
            cpu_warning=payload.cpu_warning,
            cpu_critical=payload.cpu_critical,
            latency_warning_ms=payload.latency_warning_ms,
            latency_critical_ms=payload.latency_critical_ms,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _build_settings_response()


@app.post("/settings/targets")
async def upsert_settings_target(
    payload: TargetUpsertRequest,
    _: str = Depends(require_operator),
):
    try:
        target = add_or_update_target(
            url=payload.url,
            service_name=payload.service_name,
            target_type=payload.target_type,
            target_id=payload.id,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    try:
        data = await _collect_and_persist_target(target)
        if target.get("id") == (get_primary_api_target() or {}).get("id"):
            global latest_metrics
            latest_metrics = {**data, "targets": list(latest_metrics_by_service.values())}
    except Exception:
        logger.exception("Initial probe failed for target %s", target["url"])
    return _build_settings_response()


@app.delete("/settings/targets/{target_id}")
def delete_settings_target(
    target_id: str,
    _: str = Depends(require_operator),
):
    existing = next(
        (t for t in get_targets() if t.get("id") == target_id or t.get("service_name") == target_id),
        None,
    )
    if existing is None:
        raise HTTPException(status_code=404, detail="Target not found")
    remove_target(target_id)
    latest_metrics_by_service.pop(existing["service_name"], None)
    active_incidents.pop(existing["service_name"], None)
    return _build_settings_response()


@app.post("/incidents/{incident_id}/investigate")
async def investigate(
    incident_id: str,
    _: str = Depends(require_operator),
):
    incident = await run_in_threadpool(get_incident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    autonomous_result = None
    try:
        try:
            if not os.getenv("ADAPTION_API_KEY"):
                raise RuntimeError("ADAPTION_API_KEY is missing")
            from agent.autonomous_orchestrator import run_autonomous_agent
        except (ImportError, RuntimeError) as error:
            if os.getenv("ADAPTION_API_KEY"):
                raise HTTPException(
                    status_code=503,
                    detail=f"AI investigation could not start: {error}",
                ) from error
            logger.info("Using local evidence summary because the AI key is not configured")
            health = await run_in_threadpool(check_target_health, incident.get("service_name"))
            metrics_rows = await run_in_threadpool(get_recent_metrics, 5, incident.get("service_name"))
            logs_data = await run_in_threadpool(get_recent_logs, 10, incident.get("service_name"))
            log_rows = logs_data.get("items", []) if isinstance(logs_data, dict) else []
            latest = metrics_rows[0] if metrics_rows else {}
            evidence = [
                {
                    "source": "incident",
                    "observation": incident["description"],
                    "relevance": "This is the condition detected from live target monitoring.",
                },
                {
                    "source": "health",
                    "observation": health.get("response", health.get("error", "Health check returned no details.")),
                    "relevance": "Current health response from the monitored target.",
                },
            ]
            if latest:
                evidence.append({
                    "source": "metrics",
                    "observation": (
                        f"CPU: {latest.get('cpu_percent')}%, "
                        f"memory: {latest.get('memory_mb')} MB, "
                        f"P95 latency: {latest.get('p95_latency_ms')} ms, "
                        f"sampled at: {latest.get('recorded_at', 'unknown')}."
                    ),
                    "relevance": "Most recent persisted sample collected from the live target.",
                })
            for entry in log_rows[:5]:
                evidence.append({
                    "source": "logs",
                    "observation": (
                        f"{entry.get('method', 'event')} {entry.get('endpoint', '')} "
                        f"returned {entry.get('status', entry.get('event_type', 'unknown'))}; "
                        f"latency: {entry.get('latency_ms', 'unknown')} ms."
                    ),
                    "relevance": "Recent event returned by the live target's logs endpoint.",
                })
            report = {
                "summary": f"{incident['severity']} incident: {incident['description']}",
                "root_cause": "A causal root cause cannot be established without a configured AI provider; this report summarizes live target observations.",
                "confidence": None,
                "severity": incident["severity"],
                "evidence": evidence,
                "hypotheses": [],
                "recommended_action": {
                    "action": "restart_service" if not health.get("is_healthy") else "investigate_logs",
                    "reason": "Review the observed health and request logs. Any restart remains subject to human approval.",
                    "risk": "high" if not health.get("is_healthy") else "low",
                    "requires_approval": not health.get("is_healthy"),
                },
                "healing_suggestions": normalize_healing_suggestions(
                    None,
                    recommended_action={
                        "action": "restart_service" if not health.get("is_healthy") else "investigate_logs",
                        "reason": "Review the observed health and request logs. Any restart remains subject to human approval.",
                        "risk": "high" if not health.get("is_healthy") else "low",
                    },
                    root_cause=incident["description"],
                ),
                "limitations": [
                    "This is a live evidence summary, not an AI-generated root-cause analysis.",
                    f"Observed {len(log_rows)} recent target log entries.",
                    f"Latest metric sample: {latest.get('recorded_at', 'not available')}.",
                ],
                "model_used": "live-evidence-summary",
                "tools_used": ["check_target_health", "get_recent_metrics", "get_recent_logs"],
            }
        else:
            autonomous_result = await run_autonomous_agent(incident)
            report = autonomous_result["investigation"]

        decision = (autonomous_result.get("decision") if autonomous_result else None) or evaluate_recommendation(report)
        report["decision"] = decision
        saved = await run_in_threadpool(
            save_investigation,
            incident_id,
            report,
        )
        return {
            "status": "completed",
            "incident_id": incident_id,
            "investigation": report,
            "decision": decision,
            "saved": bool(saved),
            "recovery": autonomous_result.get("recovery") if autonomous_result else None,
            "verification": autonomous_result.get("verification") if autonomous_result else None,
        }
    except HTTPException:
        raise
    except Exception as error:
        logger.exception("Investigation failed for incident %s", incident_id)
        raise HTTPException(
            status_code=500,
            detail=f"Investigation failed: {error}",
        ) from error


@app.get("/incidents/{incident_id}/investigations")
async def investigations(
    incident_id: str,
    _: str = Depends(require_operator),
):
    rows = await run_in_threadpool(get_incident_investigations, incident_id)
    incident = await run_in_threadpool(get_incident, incident_id)
    fallback_sev = (incident or {}).get("severity", "unknown")
    normalized = []
    for item in rows:
        report = normalize_investigation_report(item.get("report") or {}, fallback_severity=fallback_sev)
        if not report.get("decision") or report["decision"].get("action") == "none":
            if (report.get("recommended_action") or {}).get("action", "none") != "none":
                report["decision"] = evaluate_recommendation(report)
        normalized.append({
            **item,
            "summary": report.get("summary") or item.get("summary"),
            "root_cause": report.get("root_cause") or item.get("root_cause"),
            "confidence": report.get("confidence") if report.get("confidence") is not None else item.get("confidence"),
            "report": report,
        })
    return normalized


# ---------------------------------------------------------------------------
# Code Studio endpoints (GitHub source browser/editor + AI assistant/scanner)
# ---------------------------------------------------------------------------


class CodeCommitRequest(BaseModel):
    path: str
    content: str
    message: str = ""
    branch: str | None = None
    base_branch: str | None = None
    sha: str | None = None
    mode: str = "commit"
    pr_title: str | None = None
    pr_description: str | None = None


class CodeAnalyzeRequest(BaseModel):
    path: str
    content: str


class CodeAssistRequest(BaseModel):
    path: str
    content: str
    instruction: str


def _studio_ok(res: dict[str, Any]) -> bool:
    return bool(res.get("ok") or res.get("success"))


def _normalize_db_column(col: dict[str, Any]) -> dict[str, Any]:
    is_pk = bool(col.get("is_pk") or col.get("primary_key"))
    nullable = col["nullable"] if "nullable" in col else (not bool(col.get("required")))
    return {
        **col,
        "is_pk": is_pk,
        "primary_key": is_pk,
        "nullable": nullable,
    }


def _normalize_render_deploy(item: dict[str, Any]) -> dict[str, Any]:
    raw = item.get("deploy") if isinstance(item.get("deploy"), dict) else item
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    return {
        "id": raw.get("id", ""),
        "status": raw.get("status", ""),
        "commit_id": commit.get("id") or raw.get("commit_id"),
        "commit_message": commit.get("message") or raw.get("commit_message"),
        "trigger": raw.get("trigger"),
        "created_at": raw.get("createdAt") or raw.get("created_at"),
        "updated_at": raw.get("updatedAt") or raw.get("updated_at"),
        "finished_at": raw.get("finishedAt") or raw.get("finished_at"),
    }


def _normalize_vercel_deploy(dep: dict[str, Any]) -> dict[str, Any]:
    meta = dep.get("meta") if isinstance(dep.get("meta"), dict) else {}
    return {
        "uid": dep.get("uid") or dep.get("id", ""),
        "id": dep.get("id") or dep.get("uid", ""),
        "name": dep.get("name"),
        "url": dep.get("url"),
        "state": dep.get("state") or dep.get("readyState") or "",
        "target": dep.get("target"),
        "created_at": dep.get("created") or dep.get("created_at"),
        "commit_message": meta.get("githubCommitMessage") or dep.get("commit_message"),
        "commit_sha": meta.get("githubCommitSha") or dep.get("commit_sha"),
    }


@app.get("/code/branches")
async def code_branches(_: str = Depends(require_operator)):
    res = await run_in_threadpool(github_list_branches)
    branches_raw = res.get("branches") or []
    branches = [
        item if isinstance(item, dict) else {"name": str(item), "sha": ""}
        for item in branches_raw
    ]
    configured = bool(res.get("configured", False))
    ok = configured and not res.get("error")
    return {
        "ok": ok,
        "configured": configured,
        "repo": res.get("repo", ""),
        "default_branch": res.get("default_branch", ""),
        "branches": branches,
        "error": res.get("error"),
    }


@app.get("/code/tree")
async def code_tree(
    ref: str | None = None,
    _: str = Depends(require_operator),
):
    res = await run_in_threadpool(github_get_tree, ref=ref)
    configured = bool(res.get("configured", False))
    ok = configured and not res.get("error")
    return {
        "ok": ok,
        "configured": configured,
        "repo": res.get("repo", ""),
        "ref": res.get("ref") or res.get("branch") or ref or "",
        "truncated": bool(res.get("truncated", False)),
        "files": res.get("files") or [],
        "error": res.get("error"),
    }


@app.get("/code/file")
async def code_file(
    path: str,
    ref: str | None = None,
    _: str = Depends(require_operator),
):
    clean_path = path.strip()
    if not clean_path:
        raise HTTPException(status_code=400, detail="File path is required.")
    res = await run_in_threadpool(github_read_file, clean_path, ref=ref)
    configured = bool(res.get("configured", False))
    ok = configured and not res.get("error")
    return {
        "ok": ok,
        "configured": configured,
        "path": res.get("path") or clean_path,
        "ref": res.get("ref") or ref,
        "sha": res.get("sha") or "",
        "content": res.get("content") or "",
        "html_url": res.get("html_url") or res.get("commit_url"),
        "error": res.get("error"),
    }


@app.post("/code/commit")
async def code_commit(
    payload: CodeCommitRequest,
    _: str = Depends(require_operator),
):
    clean_path = payload.path.strip()
    if not clean_path:
        raise HTTPException(status_code=400, detail="File path is required.")

    mode = (payload.mode or "commit").strip().lower()
    if mode == "pr":
        title = (payload.pr_title or payload.message or f"Update {clean_path}").strip()
        description = (payload.pr_description or payload.message or f"Updated `{clean_path}` via SeeSaw Code Studio.").strip()
        res = await github_create_fix_pr(
            incident_id="studio",
            title=title,
            description=description,
            file_changes=[{"path": clean_path, "content": payload.content}],
            branch_name=(payload.branch or "").strip() or None,
            base_branch=(payload.base_branch or "").strip() or None,
        )
    elif mode == "commit":
        message = payload.message.strip() or f"Update {clean_path} via SeeSaw Code Studio"
        res = await github_commit_file(
            path=clean_path,
            content=payload.content,
            message=message,
            branch=(payload.branch or "").strip() or None,
            sha=(payload.sha or "").strip() or None,
        )
    else:
        raise HTTPException(status_code=400, detail="Mode must be 'commit' or 'pr'.")

    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "GitHub operation failed.")
    return {
        **res,
        "ok": True,
        "content_sha": res.get("content_sha") or res.get("sha"),
        "html_url": res.get("html_url") or res.get("pr_url") or res.get("commit_url"),
    }


@app.post("/code/analyze")
async def code_analyze(
    payload: CodeAnalyzeRequest,
    _: str = Depends(require_operator),
):
    clean_path = payload.path.strip() or "snippet.txt"
    res = await run_in_threadpool(analyze_code_file, clean_path, payload.content)
    return {
        **res,
        "ok": not bool(res.get("error")),
        "model": res.get("model") or res.get("model_used"),
    }


@app.post("/code/assist")
async def code_assist(
    payload: CodeAssistRequest,
    _: str = Depends(require_operator),
):
    clean_path = payload.path.strip() or "snippet.txt"
    instruction = payload.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="Instruction is required.")
    try:
        res = await run_in_threadpool(assist_code_edit, clean_path, payload.content, instruction)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        **res,
        "ok": True,
        "summary": res.get("summary") or res.get("explanation") or "",
        "model": res.get("model") or res.get("model_used"),
    }


# ---------------------------------------------------------------------------
# Database Studio endpoints (Supabase & SQLite table browser/editor)
# ---------------------------------------------------------------------------


class DatabaseInsertRequest(BaseModel):
    row: dict[str, Any]
    source: str = "primary"
    project_ref: str = ""


class DatabaseUpdateRequest(BaseModel):
    pk_column: str
    pk_value: Any
    changes: dict[str, Any]
    source: str = "primary"
    project_ref: str = ""


class TargetSupabaseConfigRequest(BaseModel):
    url: str | None = None
    service_key: str | None = None


@app.get("/database/tables")
async def database_tables(
    source: str = "primary",
    project_ref: str = "",
    _: str = Depends(require_operator),
):
    res = await run_in_threadpool(list_tables, source=source, project_ref=project_ref)
    tables = [
        {
            **tbl,
            "columns": [_normalize_db_column(col) for col in tbl.get("columns", [])],
        }
        for tbl in res.get("tables", [])
    ]
    configured = bool(res.get("configured", True))
    ok = configured and not res.get("error")
    return {
        **res,
        "ok": ok,
        "configured": configured,
        "source": res.get("source") or source,
        "tables": tables,
    }


@app.get("/database/tables/{table}/rows")
async def database_table_rows(
    table: str,
    limit: int = 50,
    offset: int = 0,
    source: str = "primary",
    project_ref: str = "",
    _: str = Depends(require_operator),
):
    safe_limit = max(1, min(limit, 200))
    safe_offset = max(0, offset)
    try:
        res = await run_in_threadpool(
            get_table_rows,
            table,
            limit=safe_limit,
            offset=safe_offset,
            source=source,
            project_ref=project_ref,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Unable to read table rows: {exc}") from exc
    if res.get("error"):
        return {
            "ok": False,
            "source": source,
            "table": table,
            "primary_key": None,
            "columns": [],
            "rows": [],
            "limit": safe_limit,
            "offset": safe_offset,
            **res,
        }
    return {
        **res,
        "ok": True,
        "source": res.get("source") or source,
        "limit": safe_limit,
        "offset": safe_offset,
        "columns": [_normalize_db_column(col) for col in res.get("columns", [])],
    }


@app.post("/database/tables/{table}/rows")
async def database_insert_row(
    table: str,
    payload: DatabaseInsertRequest,
    _: str = Depends(require_operator),
):
    try:
        res = await run_in_threadpool(
            insert_table_row,
            table,
            payload.row,
            source=payload.source,
            project_ref=payload.project_ref,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Row insert failed: {exc}") from exc
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Row insert failed.")
    return {**res, "ok": True, "row": res.get("row") or res.get("inserted")}


@app.put("/database/tables/{table}/rows")
async def database_update_row(
    table: str,
    payload: DatabaseUpdateRequest,
    _: str = Depends(require_operator),
):
    try:
        res = await run_in_threadpool(
            update_table_row,
            table,
            payload.pk_column,
            payload.pk_value,
            payload.changes,
            source=payload.source,
            project_ref=payload.project_ref,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Row update failed: {exc}") from exc
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Row update failed.")
    return {**res, "ok": True}


@app.delete("/database/tables/{table}/rows")
async def database_delete_row(
    table: str,
    pk_column: str,
    pk_value: str,
    source: str = "primary",
    project_ref: str = "",
    _: str = Depends(require_operator),
):
    try:
        res = await run_in_threadpool(
            delete_table_row,
            table,
            pk_column,
            pk_value,
            source=source,
            project_ref=project_ref,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Row delete failed: {exc}") from exc
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Row delete failed.")
    return {**res, "ok": True, "deleted": True}


@app.put("/database/target-config")
async def database_target_config(
    payload: TargetSupabaseConfigRequest,
    _: str = Depends(require_operator),
):
    updates: dict[str, Any] = {}
    if payload.url is not None:
        updates["target_supabase_url"] = payload.url.strip()
    if payload.service_key is not None:
        updates["target_supabase_service_key"] = payload.service_key.strip()
    updated = await run_in_threadpool(update_integrations, updates)
    return {"ok": True, "supabase": updated.get("supabase", {})}


# ---------------------------------------------------------------------------
# Hosting & Environment endpoints (Render & Vercel full control)
# ---------------------------------------------------------------------------


class RenderRedeployRequest(BaseModel):
    clear_cache: bool = False


class HostingRollbackRequest(BaseModel):
    deploy_id: str | None = None


class RenderEnvUpdateRequest(BaseModel):
    key: str
    value: str
    redeploy: bool = True


class VercelRedeployRequest(BaseModel):
    deployment_id: str | None = None


class VercelEnvUpdateRequest(BaseModel):
    key: str
    value: str
    target: list[str] | None = None
    env_type: str = "encrypted"
    redeploy: bool = True


@app.get("/hosting/overview")
async def hosting_overview(_: str = Depends(require_operator)):
    render_status, render_deploys, render_env, vercel_deploys, vercel_env = await asyncio.gather(
        run_in_threadpool(get_render_service_status),
        run_in_threadpool(get_render_deploys, limit=15),
        run_in_threadpool(get_render_env_vars),
        run_in_threadpool(get_vercel_deployments, limit=15),
        run_in_threadpool(get_vercel_env_vars),
    )

    svc = render_status.get("service") if isinstance(render_status.get("service"), dict) else {}
    svc_details = svc.get("serviceDetails") if isinstance(svc.get("serviceDetails"), dict) else {}
    render_configured = bool(render_status.get("configured", False))

    vercel_configured = bool(vercel_deploys.get("configured", False))

    return {
        "render": {
            "status": {
                "ok": render_configured and not render_status.get("error"),
                "configured": render_configured,
                "service_id": svc.get("id") or render_status.get("service_id"),
                "name": svc.get("name") or render_status.get("name"),
                "suspended": svc.get("suspended") or render_status.get("suspended"),
                "service_type": svc.get("type") or render_status.get("service_type"),
                "url": svc_details.get("url") or render_status.get("url"),
                "repo": svc.get("repo") or render_status.get("repo"),
                "branch": svc.get("branch") or render_status.get("branch"),
                "error": render_status.get("error"),
            },
            "deploys": {
                "ok": bool(render_deploys.get("configured", False)) and not render_deploys.get("error"),
                "configured": bool(render_deploys.get("configured", False)),
                "deploys": [_normalize_render_deploy(item) for item in (render_deploys.get("deploys") or [])],
                "error": render_deploys.get("error"),
            },
            "env_vars": {
                "ok": bool(render_env.get("configured", False)) and not render_env.get("error"),
                "configured": bool(render_env.get("configured", False)),
                "env_vars": render_env.get("env_vars") or [],
                "error": render_env.get("error"),
            },
        },
        "vercel": {
            "deployments": {
                "ok": vercel_configured and not vercel_deploys.get("error"),
                "configured": vercel_configured,
                "project_id": vercel_deploys.get("project_id"),
                "deployments": [_normalize_vercel_deploy(dep) for dep in (vercel_deploys.get("deployments") or [])],
                "error": vercel_deploys.get("error"),
            },
            "env_vars": {
                "ok": bool(vercel_env.get("configured", False)) and not vercel_env.get("error"),
                "configured": bool(vercel_env.get("configured", False)),
                "env_vars": vercel_env.get("env_vars") or [],
                "error": vercel_env.get("error"),
            },
        },
    }


@app.post("/hosting/render/restart")
async def hosting_render_restart(_: str = Depends(require_operator)):
    res = await restart_render_service()
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Render restart failed.")
    return {**res, "ok": True}


@app.post("/hosting/render/redeploy")
async def hosting_render_redeploy(
    payload: RenderRedeployRequest,
    _: str = Depends(require_operator),
):
    res = await redeploy_render_service(clear_cache=payload.clear_cache)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Render redeploy failed.")
    return {**res, "ok": True}


@app.post("/hosting/render/rollback")
async def hosting_render_rollback(
    payload: HostingRollbackRequest,
    _: str = Depends(require_operator),
):
    res = await rollback_render_service(deploy_id=(payload.deploy_id or "").strip() or None)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Render rollback failed.")
    return {**res, "ok": True}


@app.put("/hosting/render/env")
async def hosting_render_env_put(
    payload: RenderEnvUpdateRequest,
    _: str = Depends(require_operator),
):
    clean_key = payload.key.strip()
    if not clean_key:
        raise HTTPException(status_code=400, detail="Environment variable key is required.")
    res = await update_render_env_var(clean_key, payload.value, redeploy=payload.redeploy)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Render env var update failed.")
    return {**res, "ok": True}


@app.delete("/hosting/render/env/{key}")
async def hosting_render_env_delete(
    key: str,
    _: str = Depends(require_operator),
):
    res = await delete_render_env_var(key)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Render env var delete failed.")
    return {**res, "ok": True}


@app.post("/hosting/vercel/redeploy")
async def hosting_vercel_redeploy(
    payload: VercelRedeployRequest,
    _: str = Depends(require_operator),
):
    res = await redeploy_vercel_project(deployment_id=(payload.deployment_id or "").strip() or None)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Vercel redeploy failed.")
    return {**res, "ok": True}


@app.post("/hosting/vercel/rollback")
async def hosting_vercel_rollback(
    payload: HostingRollbackRequest,
    _: str = Depends(require_operator),
):
    res = await rollback_vercel_deployment(deployment_id=(payload.deploy_id or "").strip() or None)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Vercel rollback failed.")
    return {**res, "ok": True}


@app.put("/hosting/vercel/env")
async def hosting_vercel_env_put(
    payload: VercelEnvUpdateRequest,
    _: str = Depends(require_operator),
):
    clean_key = payload.key.strip()
    if not clean_key:
        raise HTTPException(status_code=400, detail="Environment variable key is required.")
    res = await update_vercel_env_var(
        clean_key,
        payload.value,
        target=payload.target,
        env_type=payload.env_type,
        redeploy=payload.redeploy,
    )
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Vercel env var update failed.")
    return {**res, "ok": True}


@app.delete("/hosting/vercel/env/{env_id}")
async def hosting_vercel_env_delete(
    env_id: str,
    _: str = Depends(require_operator),
):
    res = await delete_vercel_env_var(env_id)
    if not _studio_ok(res):
        raise HTTPException(status_code=400, detail=res.get("error") or "Vercel env var delete failed.")
    return {**res, "ok": True}
