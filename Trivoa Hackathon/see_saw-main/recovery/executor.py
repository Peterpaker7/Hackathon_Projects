import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config_store import (
    HEALING_ACTIONS,
    get_integration_secrets,
    get_primary_api_target,
    get_target_for_service,
)
from integrations.github_client import github_create_fix_pr
from integrations.mcp_client import call_mcp_tool
from integrations.render_client import (
    redeploy_render_service,
    restart_render_service,
    rollback_render_service,
    update_render_env_var,
)
from integrations.supabase_client import reconcile_supabase
from integrations.vercel_client import (
    redeploy_vercel_project,
    rollback_vercel_deployment,
    update_vercel_env_var,
)

load_dotenv(ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")

TARGET_URL = os.getenv("TARGET_URL", "").rstrip("/")
_INITIAL_TARGET_URL = TARGET_URL
RECOVERY_TOKEN = os.getenv("RECOVERY_TOKEN")


def _resolve_target_url(service_name: str | None = None) -> str:
    if TARGET_URL != _INITIAL_TARGET_URL:
        return TARGET_URL.rstrip("/")
    target = get_target_for_service(service_name) if service_name else get_primary_api_target()
    if target and target.get("url"):
        return str(target["url"]).rstrip("/")
    return (TARGET_URL or os.getenv("TARGET_URL", "")).rstrip("/")


async def _execute_target_recovery(
    action: str,
    incident_id: str,
    reason: str | None = None,
    service_name: str | None = None,
) -> dict:
    target_url = _resolve_target_url(service_name)
    if not target_url:
        return {"success": False, "action": action, "error": "Target URL is missing."}

    target_action = "reconcile" if action == "target_reconcile" else action
    payload = {
        "action": target_action,
        "incident": incident_id,
        "incident_id": incident_id,
        "reconcile": action == "target_reconcile",
        "actor": "sentinel-agent",
    }
    if reason:
        payload["reason"] = reason

    token = RECOVERY_TOKEN or get_integration_secrets().get("recovery_token")
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{target_url}/recovery/execute",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            result = response.json()
            return {
                "success": bool(result.get("success", True)),
                "action": action,
                "result": result,
            }
    except Exception as error:
        return {"success": False, "action": action, "error": str(error)}


async def execute_recovery(
    action: str,
    incident_id: str,
    reason: str | None = None,
    service_name: str | None = None,
    report: dict | None = None,
):
    if action not in HEALING_ACTIONS:
        return {
            "success": False,
            "action": action,
            "error": f"Action not permitted: {action}",
        }

    if action in {"restart_service", "reduce_cpu_load", "target_reconcile"}:
        return await _execute_target_recovery(action, incident_id, reason=reason, service_name=service_name)

    if action == "render_restart":
        return await restart_render_service()
    if action == "render_redeploy":
        return await redeploy_render_service()
    if action == "render_rollback":
        return await rollback_render_service()
    if action == "render_update_env_var":
        rec = (report or {}).get("recommended_action") or {}
        env_patch = rec.get("env_patch") or (report or {}).get("env_patch") or {}
        key = str(env_patch.get("key") or "").strip()
        if not key or "value" not in env_patch:
            return {"success": False, "action": action, "error": "env_patch must include 'key' and 'value'."}
        return await update_render_env_var(
            key=key,
            value=str(env_patch["value"]),
            redeploy=bool(env_patch.get("redeploy", True)),
        )

    if action == "vercel_redeploy":
        return await redeploy_vercel_project()
    if action == "vercel_rollback":
        return await rollback_vercel_deployment()
    if action == "vercel_update_env_var":
        rec = (report or {}).get("recommended_action") or {}
        env_patch = rec.get("env_patch") or (report or {}).get("env_patch") or {}
        key = str(env_patch.get("key") or "").strip()
        if not key or "value" not in env_patch:
            return {"success": False, "action": action, "error": "env_patch must include 'key' and 'value'."}
        return await update_vercel_env_var(
            key=key,
            value=str(env_patch["value"]),
            target=env_patch.get("target") if isinstance(env_patch.get("target"), list) else None,
            env_type=str(env_patch.get("type") or "encrypted"),
            redeploy=bool(env_patch.get("redeploy", True)),
        )

    if action == "supabase_reconcile":
        return await reconcile_supabase(
            target_url=_resolve_target_url(service_name),
            incident_id=incident_id,
            reason=reason,
        )

    if action == "github_create_pr":
        rec = (report or {}).get("recommended_action") or {}
        fix_patch = rec.get("fix_patch") or (report or {}).get("fix_patch") or {}
        if not isinstance(fix_patch, dict):
            return {"success": False, "action": action, "error": "Invalid fix_patch format."}
        return await github_create_fix_pr(
            incident_id=incident_id,
            title=str(fix_patch.get("title") or f"Fix incident {incident_id[:8]}"),
            description=str(fix_patch.get("description") or reason or "Autonomous Sentinel code fix"),
            file_changes=fix_patch.get("file_changes") or [],
            branch_name=fix_patch.get("branch_name"),
            base_branch=fix_patch.get("base_branch"),
        )

    if action == "mcp_tool":
        rec = (report or {}).get("recommended_action") or {}
        params = rec.get("mcp_params") or {}
        server = str(params.get("server") or "").strip()
        tool = str(params.get("tool") or "").strip()
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not server or not tool:
            return {"success": False, "action": action, "error": "mcp_params must include 'server' and 'tool'."}
        return call_mcp_tool(server, tool, arguments)

    return {"success": False, "action": action, "error": f"Unhandled action: {action}", "executed_at": datetime.now(timezone.utc).isoformat()}
