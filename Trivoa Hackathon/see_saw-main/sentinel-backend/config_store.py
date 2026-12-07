import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

import database

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")

_DEFAULT_CONFIG_PATH = Path(os.getenv("SENTINEL_CONFIG_PATH", "").strip() or (BACKEND_DIR / "sentinel_config.json"))
CONFIG_PATH = _DEFAULT_CONFIG_PATH
CONFIG_DB_KEY = "sentinel_config"
_STATE_CACHE_TTL_SECONDS = 15.0
_lock = threading.Lock()
_cached_state: dict | None = None
_cached_state_at: float = 0.0
_cached_state_scope: tuple[str, str, int] | None = None

HEALING_ACTIONS = (
    "restart_service",
    "reduce_cpu_load",
    "target_reconcile",
    "render_restart",
    "render_redeploy",
    "render_rollback",
    "render_update_env_var",
    "vercel_redeploy",
    "vercel_rollback",
    "vercel_update_env_var",
    "github_create_pr",
    "supabase_reconcile",
    "mcp_tool",
)

DEFAULT_ACTION_MODES: dict[str, str] = {
    "restart_service": "approval",
    "reduce_cpu_load": "auto",
    "target_reconcile": "auto",
    "render_restart": "auto",
    "render_redeploy": "approval",
    "render_rollback": "approval",
    "render_update_env_var": "approval",
    "vercel_redeploy": "approval",
    "vercel_rollback": "approval",
    "vercel_update_env_var": "approval",
    "github_create_pr": "auto",
    "supabase_reconcile": "approval",
    "mcp_tool": "approval",
}

VALID_ACTION_MODES = {"auto", "approval", "disabled"}


def _default_thresholds() -> dict[str, float]:
    return {
        "cpu_warning": float(os.getenv("CPU_WARNING", "85")),
        "cpu_critical": float(os.getenv("CPU_CRITICAL", "95")),
        "latency_warning_ms": float(os.getenv("LATENCY_WARNING", "1000")),
        "latency_critical_ms": float(os.getenv("LATENCY_CRITICAL", "3000")),
    }


def _default_healing_policy() -> dict:
    return {
        "auto_heal_enabled": True,
        "cooldown_seconds": 120,
        "action_modes": dict(DEFAULT_ACTION_MODES),
    }


def _default_integrations() -> dict:
    return {
        "render_api_key": "",
        "render_service_id": "",
        "vercel_token": "",
        "vercel_project_id": "",
        "vercel_team_id": "",
        "github_token": "",
        "github_repo": "",
        "github_base_branch": "",
        "supabase_access_token": "",
        "target_supabase_url": "",
        "target_supabase_service_key": "",
        "recovery_token": "",
    }


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "target"


def normalize_target_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL must start with http:// or https:// and include a valid host.")
    return cleaned


def infer_target_type(url: str, target_type: str | None = None) -> str:
    if target_type in {"api", "web"}:
        return target_type
    host = (urlparse(url).hostname or "").lower()
    if "vercel.app" in host:
        return "web"
    return "api"


def _default_targets() -> list[dict]:
    targets = []
    target_url = os.getenv("TARGET_URL", "").strip().rstrip("/")
    if target_url:
        parsed = urlparse(target_url)
        service_name = os.getenv("TARGET_SERVICE_NAME", "").strip() or parsed.hostname or "target-app"
        targets.append({
            "id": _slugify(service_name),
            "service_name": service_name,
            "url": target_url,
            "target_type": infer_target_type(target_url),
        })

    for env_key in ("VERCEL_URL", "FRONTEND_URL"):
        extra = os.getenv(env_key, "").strip().rstrip("/")
        if extra and all(t["url"] != extra for t in targets):
            if not extra.startswith(("http://", "https://")):
                extra = f"https://{extra}"
            host = urlparse(extra).hostname or "frontend-app"
            targets.append({
                "id": _slugify(host),
                "service_name": host,
                "url": extra,
                "target_type": "web",
            })

    return targets


def _should_use_database() -> bool:
    config_isolated = CONFIG_PATH != _DEFAULT_CONFIG_PATH
    db_isolated = getattr(database, "DATABASE_PATH", None) != getattr(database, "_DEFAULT_DATABASE_PATH", None)
    return (not config_isolated) or db_isolated


def _read_file_config() -> dict | None:
    if not CONFIG_PATH.exists():
        return None
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _write_file_config(data: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _cache_scope() -> tuple[str, str, int]:
    return (
        str(CONFIG_PATH),
        str(getattr(database, "DATABASE_PATH", "")),
        id(getattr(database, "supabase", None)),
    )


def _maybe_bootstrap_supabase_config(data: dict) -> bool:
    if getattr(database, "supabase", None) is None:
        return False
    if getattr(database, "config_storage_backend", "sqlite") == "supabase":
        return True
    integrations = data.get("integrations") if isinstance(data.get("integrations"), dict) else {}
    token = str(integrations.get("supabase_access_token") or os.getenv("SUPABASE_ACCESS_TOKEN") or "").strip()
    if not token:
        return False
    created, _ = database.ensure_supabase_config_table(token)
    if created:
        database.save_app_config(data, config_key=CONFIG_DB_KEY)
        auth_cfg = database.get_app_config(config_key="sentinel_auth")
        if auth_cfg:
            database.save_app_config(auth_cfg, config_key="sentinel_auth")
    return created


def _persist_state(data: dict) -> None:
    global _cached_state, _cached_state_at, _cached_state_scope
    if _should_use_database():
        _maybe_bootstrap_supabase_config(data)
        database.save_app_config(data, config_key=CONFIG_DB_KEY)
        _cached_state = json.loads(json.dumps(data, default=str))
        _cached_state_at = time.monotonic()
        _cached_state_scope = _cache_scope()
        try:
            _write_file_config(data)
        except OSError:
            pass
        return
    _cached_state = None
    _write_file_config(data)


def _load_state() -> dict:
    global _cached_state, _cached_state_at, _cached_state_scope
    saved = None
    if _should_use_database():
        scope = _cache_scope()
        now = time.monotonic()
        if (
            CONFIG_PATH == _DEFAULT_CONFIG_PATH
            and _cached_state is not None
            and _cached_state_scope == scope
            and (now - _cached_state_at) < _STATE_CACHE_TTL_SECONDS
        ):
            saved = json.loads(json.dumps(_cached_state))
        else:
            saved = database.get_app_config(config_key=CONFIG_DB_KEY)
            migrated_from_file = False
            if saved is None:
                file_saved = _read_file_config()
                if file_saved is not None:
                    saved = file_saved
                    migrated_from_file = True
            if saved is not None:
                bootstrapped = _maybe_bootstrap_supabase_config(saved)
                if migrated_from_file and not bootstrapped:
                    database.save_app_config(saved, config_key=CONFIG_DB_KEY)
            if saved is not None and CONFIG_PATH == _DEFAULT_CONFIG_PATH:
                _cached_state = json.loads(json.dumps(saved, default=str))
                _cached_state_at = now
                _cached_state_scope = scope
    else:
        saved = _read_file_config()

    if saved is None:
        default_targets = _default_targets()
        return {
            "setup_completed": bool(default_targets and (
                os.getenv("RENDER_API_KEY") or os.getenv("VERCEL_TOKEN") or os.getenv("GITHUB_TOKEN")
            )),
            "targets": default_targets,
            "thresholds": _default_thresholds(),
            "healing_policy": _default_healing_policy(),
            "integrations": _default_integrations(),
            "mcp_servers": [],
        }

    saved_policy = saved.get("healing_policy") if isinstance(saved.get("healing_policy"), dict) else {}
    action_modes = dict(DEFAULT_ACTION_MODES)
    if isinstance(saved_policy.get("action_modes"), dict):
        for action, mode in saved_policy["action_modes"].items():
            if action in HEALING_ACTIONS and mode in VALID_ACTION_MODES:
                action_modes[action] = mode

    saved_integrations = saved.get("integrations") if isinstance(saved.get("integrations"), dict) else {}
    return {
        "setup_completed": bool(saved.get("setup_completed", True)),
        "targets": saved.get("targets") if isinstance(saved.get("targets"), list) else _default_targets(),
        "thresholds": {
            **_default_thresholds(),
            **(saved.get("thresholds") if isinstance(saved.get("thresholds"), dict) else {}),
        },
        "healing_policy": {
            "auto_heal_enabled": bool(saved_policy.get("auto_heal_enabled", True)),
            "cooldown_seconds": max(0, int(saved_policy.get("cooldown_seconds", 120))),
            "action_modes": action_modes,
        },
        "integrations": {
            **_default_integrations(),
            **{k: str(v or "") for k, v in saved_integrations.items() if k in _default_integrations()},
        },
        "mcp_servers": saved.get("mcp_servers") if isinstance(saved.get("mcp_servers"), list) else [],
    }


def is_setup_completed() -> bool:
    with _lock:
        return bool(_load_state()["setup_completed"])


def set_setup_completed(completed: bool = True) -> bool:
    with _lock:
        state = _load_state()
        state["setup_completed"] = bool(completed)
        _persist_state(state)
        return state["setup_completed"]


def get_targets() -> list[dict]:
    with _lock:
        return [dict(item) for item in _load_state()["targets"]]


def get_primary_api_target() -> dict | None:
    targets = get_targets()
    for target in targets:
        if target.get("target_type") == "api":
            return target
    return targets[0] if targets else None


def get_target_for_service(service_name: str | None = None) -> dict | None:
    targets = get_targets()
    if service_name:
        for target in targets:
            if target.get("service_name") == service_name or target.get("id") == service_name:
                return target
    return get_primary_api_target()


def add_or_update_target(
    url: str,
    service_name: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
) -> dict:
    normalized_url = normalize_target_url(url)
    resolved_type = infer_target_type(normalized_url, target_type)
    host = urlparse(normalized_url).hostname or "target-app"
    resolved_name = (service_name or "").strip() or host

    with _lock:
        state = _load_state()
        targets = list(state["targets"])

        existing_index = None
        for idx, item in enumerate(targets):
            if target_id and item.get("id") == target_id:
                existing_index = idx
                break
            if item.get("url") == normalized_url or item.get("service_name") == resolved_name:
                existing_index = idx
                break

        base_id = target_id or _slugify(resolved_name)
        candidate_id = base_id
        if existing_index is None:
            existing_ids = {item.get("id") for item in targets}
            suffix = 2
            while candidate_id in existing_ids:
                candidate_id = f"{base_id}-{suffix}"
                suffix += 1

        record = {
            "id": candidate_id if existing_index is None else targets[existing_index]["id"],
            "service_name": resolved_name,
            "url": normalized_url,
            "target_type": resolved_type,
        }

        if existing_index is not None:
            targets[existing_index] = record
        else:
            targets.append(record)

        state["targets"] = targets
        _persist_state(state)
        return dict(record)


def remove_target(target_id: str) -> bool:
    with _lock:
        state = _load_state()
        targets = list(state["targets"])
        filtered = [item for item in targets if item.get("id") != target_id and item.get("service_name") != target_id]
        if len(filtered) == len(targets):
            return False
        state["targets"] = filtered
        _persist_state(state)
        return True


def get_thresholds() -> dict[str, float]:
    with _lock:
        return dict(_load_state()["thresholds"])


def validate_thresholds(
    cpu_warning: float,
    cpu_critical: float,
    latency_warning_ms: float,
    latency_critical_ms: float,
) -> dict[str, float]:
    cpu_w = float(cpu_warning)
    cpu_c = float(cpu_critical)
    lat_w = float(latency_warning_ms)
    lat_c = float(latency_critical_ms)

    if cpu_w <= 0 or cpu_c <= 0:
        raise ValueError("CPU thresholds must be greater than 0.")
    if cpu_c > 100 or cpu_w > 100:
        raise ValueError("CPU thresholds cannot exceed 100%.")
    if cpu_w >= cpu_c:
        raise ValueError("CPU warning threshold must be lower than CPU critical threshold.")
    if lat_w <= 0 or lat_c <= 0:
        raise ValueError("Latency thresholds must be greater than 0 ms.")
    if lat_w >= lat_c:
        raise ValueError("Latency warning threshold must be lower than latency critical threshold.")

    return {
        "cpu_warning": cpu_w,
        "cpu_critical": cpu_c,
        "latency_warning_ms": lat_w,
        "latency_critical_ms": lat_c,
    }


def update_thresholds(
    cpu_warning: float,
    cpu_critical: float,
    latency_warning_ms: float,
    latency_critical_ms: float,
) -> dict[str, float]:
    validated = validate_thresholds(
        cpu_warning,
        cpu_critical,
        latency_warning_ms,
        latency_critical_ms,
    )
    with _lock:
        state = _load_state()
        state["thresholds"] = validated
        _persist_state(state)
        return dict(validated)


def get_healing_policy() -> dict:
    with _lock:
        policy = _load_state()["healing_policy"]
        return {
            "auto_heal_enabled": policy["auto_heal_enabled"],
            "cooldown_seconds": policy["cooldown_seconds"],
            "action_modes": dict(policy["action_modes"]),
        }


def update_healing_policy(
    auto_heal_enabled: bool | None = None,
    cooldown_seconds: int | None = None,
    action_modes: dict[str, str] | None = None,
) -> dict:
    with _lock:
        state = _load_state()
        policy = dict(state["healing_policy"])
        modes = dict(policy["action_modes"])

        if auto_heal_enabled is not None:
            policy["auto_heal_enabled"] = bool(auto_heal_enabled)
        if cooldown_seconds is not None:
            cd = int(cooldown_seconds)
            if cd < 0 or cd > 86400:
                raise ValueError("Cooldown must be between 0 and 86400 seconds.")
            policy["cooldown_seconds"] = cd
        if action_modes is not None:
            for action, mode in action_modes.items():
                if action not in HEALING_ACTIONS:
                    raise ValueError(f"Unsupported healing action: {action}")
                if mode not in VALID_ACTION_MODES:
                    raise ValueError(f"Invalid mode '{mode}' for action '{action}'.")
                modes[action] = mode

        policy["action_modes"] = modes
        state["healing_policy"] = policy
        _persist_state(state)
        return {
            "auto_heal_enabled": policy["auto_heal_enabled"],
            "cooldown_seconds": policy["cooldown_seconds"],
            "action_modes": dict(modes),
        }


def _resolve_integration_value(saved: dict, key: str, *env_keys: str) -> str:
    val = (saved.get(key) or "").strip()
    if val:
        return val
    for env_key in env_keys:
        env_val = (os.getenv(env_key) or "").strip()
        if env_val:
            return env_val
    return ""


def get_integration_secrets() -> dict[str, str]:
    with _lock:
        saved = _load_state()["integrations"]
    return {
        "render_api_key": _resolve_integration_value(saved, "render_api_key", "RENDER_API_KEY"),
        "render_service_id": _resolve_integration_value(saved, "render_service_id", "RENDER_SERVICE_ID"),
        "vercel_token": _resolve_integration_value(saved, "vercel_token", "VERCEL_TOKEN", "VERCEL_API_TOKEN"),
        "vercel_project_id": _resolve_integration_value(saved, "vercel_project_id", "VERCEL_PROJECT_ID"),
        "vercel_team_id": _resolve_integration_value(saved, "vercel_team_id", "VERCEL_TEAM_ID"),
        "github_token": _resolve_integration_value(saved, "github_token", "GITHUB_TOKEN"),
        "github_repo": _resolve_integration_value(saved, "github_repo", "GITHUB_REPO"),
        "github_base_branch": _resolve_integration_value(saved, "github_base_branch", "GITHUB_BASE_BRANCH"),
        "supabase_access_token": _resolve_integration_value(saved, "supabase_access_token", "SUPABASE_ACCESS_TOKEN"),
        "target_supabase_url": _resolve_integration_value(saved, "target_supabase_url", "TARGET_SUPABASE_URL"),
        "target_supabase_service_key": _resolve_integration_value(saved, "target_supabase_service_key", "TARGET_SUPABASE_SERVICE_KEY"),
        "recovery_token": _resolve_integration_value(saved, "recovery_token", "RECOVERY_TOKEN"),
    }


def _mask_secret(value: str) -> str | None:
    if not value:
        return None
    if len(value) <= 6:
        return "••••"
    return f"{value[:4]}••••{value[-4:]}"


def get_integrations_public() -> dict:
    secrets = get_integration_secrets()
    return {
        "render": {
            "configured": bool(secrets["render_api_key"] and secrets["render_service_id"]),
            "api_key_configured": bool(secrets["render_api_key"]),
            "api_key_hint": _mask_secret(secrets["render_api_key"]),
            "service_id": secrets["render_service_id"],
        },
        "vercel": {
            "configured": bool(secrets["vercel_token"] and secrets["vercel_project_id"]),
            "token_configured": bool(secrets["vercel_token"]),
            "token_hint": _mask_secret(secrets["vercel_token"]),
            "project_id": secrets["vercel_project_id"],
            "team_id": secrets["vercel_team_id"],
        },
        "github": {
            "configured": bool(secrets["github_token"] and secrets["github_repo"]),
            "token_configured": bool(secrets["github_token"]),
            "token_hint": _mask_secret(secrets["github_token"]),
            "repo": secrets["github_repo"],
            "base_branch": secrets["github_base_branch"] or "main",
        },
        "supabase": {
            "configured": bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SERVICE_KEY")),
            "access_token_configured": bool(secrets["supabase_access_token"]),
            "access_token_hint": _mask_secret(secrets["supabase_access_token"]),
            "target_configured": bool(secrets["target_supabase_url"] and secrets["target_supabase_service_key"]),
            "target_url": secrets["target_supabase_url"],
            "target_key_hint": _mask_secret(secrets["target_supabase_service_key"]),
        },
        "recovery_token_configured": bool(secrets["recovery_token"]),
    }


def update_integrations(updates: dict[str, str | None]) -> dict:
    with _lock:
        state = _load_state()
        integrations = dict(state["integrations"])
        for key, value in updates.items():
            if key not in integrations or value is None:
                continue
            cleaned = str(value).strip()
            if key == "github_repo" and cleaned:
                # Accept either owner/repo or https://github.com/owner/repo
                cleaned = re.sub(r"^https?://github\.com/", "", cleaned).rstrip("/")
                cleaned = re.sub(r"\.git$", "", cleaned)
                if "/" not in cleaned or len(cleaned.split("/")) != 2:
                    raise ValueError("GitHub repository must be in 'owner/repo' format.")
            integrations[key] = cleaned
        state["integrations"] = integrations
        state["setup_completed"] = True
        _persist_state(state)
    return get_integrations_public()


def save_unified_connections(
    render_url: str | None = None,
    render_service_name: str | None = None,
    vercel_url: str | None = None,
    vercel_service_name: str | None = None,
    integration_updates: dict[str, str | None] | None = None,
) -> list[dict]:
    """Update Render/Vercel target URLs and platform API credentials in one atomic operation."""
    saved_targets: list[dict] = []

    if render_url is not None and render_url.strip():
        existing_api = next((t for t in get_targets() if t.get("target_type") == "api"), None)
        saved_targets.append(
            add_or_update_target(
                url=render_url.strip(),
                service_name=render_service_name,
                target_type="api",
                target_id=existing_api.get("id") if existing_api else None,
            )
        )

    if vercel_url is not None and vercel_url.strip():
        existing_web = next((t for t in get_targets() if t.get("target_type") == "web"), None)
        saved_targets.append(
            add_or_update_target(
                url=vercel_url.strip(),
                service_name=vercel_service_name,
                target_type="web",
                target_id=existing_web.get("id") if existing_web else None,
            )
        )

    if integration_updates:
        update_integrations(integration_updates)
    else:
        set_setup_completed(True)

    return saved_targets


def get_mcp_servers(include_secrets: bool = False) -> list[dict]:
    with _lock:
        servers = list(_load_state()["mcp_servers"])
    result = []
    for item in servers:
        if not isinstance(item, dict):
            continue
        entry = {
            "id": item.get("id", ""),
            "name": item.get("name", ""),
            "transport": item.get("transport", "http"),
            "url": item.get("url", ""),
            "command": item.get("command", ""),
            "args": item.get("args", []),
            "enabled": bool(item.get("enabled", True)),
            "auto_approve_tools": bool(item.get("auto_approve_tools", False)),
            "auth_token_configured": bool(item.get("auth_token")),
            "auth_token_hint": _mask_secret(item.get("auth_token", "")),
        }
        if include_secrets:
            entry["auth_token"] = item.get("auth_token", "")
        result.append(entry)
    return result


def upsert_mcp_server(
    name: str,
    transport: str = "http",
    url: str = "",
    command: str = "",
    args: list[str] | None = None,
    auth_token: str | None = None,
    enabled: bool = True,
    auto_approve_tools: bool = False,
    server_id: str | None = None,
) -> dict:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise ValueError("MCP server name is required.")
    if transport not in {"http", "stdio"}:
        raise ValueError("MCP transport must be 'http' or 'stdio'.")
    cleaned_url = ""
    cleaned_cmd = ""
    if transport == "http":
        cleaned_url = normalize_target_url(url)
    else:
        cleaned_cmd = command.strip()
        if not cleaned_cmd:
            raise ValueError("Command is required for stdio MCP servers.")

    with _lock:
        state = _load_state()
        servers = list(state["mcp_servers"])
        existing_index = None
        for idx, item in enumerate(servers):
            if server_id and item.get("id") == server_id:
                existing_index = idx
                break
            if item.get("name", "").lower() == cleaned_name.lower():
                existing_index = idx
                break

        base_id = server_id or _slugify(cleaned_name)
        candidate_id = base_id
        if existing_index is None:
            existing_ids = {item.get("id") for item in servers}
            suffix = 2
            while candidate_id in existing_ids:
                candidate_id = f"{base_id}-{suffix}"
                suffix += 1
        else:
            candidate_id = servers[existing_index]["id"]

        prev_token = servers[existing_index].get("auth_token", "") if existing_index is not None else ""
        resolved_token = prev_token if auth_token is None else auth_token.strip()

        record = {
            "id": candidate_id,
            "name": cleaned_name,
            "transport": transport,
            "url": cleaned_url,
            "command": cleaned_cmd,
            "args": list(args or []),
            "auth_token": resolved_token,
            "enabled": bool(enabled),
            "auto_approve_tools": bool(auto_approve_tools),
        }

        if existing_index is not None:
            servers[existing_index] = record
        else:
            servers.append(record)

        state["mcp_servers"] = servers
        _persist_state(state)

    return next(s for s in get_mcp_servers(include_secrets=False) if s["id"] == candidate_id)


def remove_mcp_server(server_id: str) -> bool:
    with _lock:
        state = _load_state()
        servers = list(state["mcp_servers"])
        filtered = [item for item in servers if item.get("id") != server_id and item.get("name") != server_id]
        if len(filtered) == len(servers):
            return False
        state["mcp_servers"] = filtered
        _persist_state(state)
        return True
