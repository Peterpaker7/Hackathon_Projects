import os
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_integration_secrets, get_primary_api_target
import database


def _project_ref_from_url(url: str) -> str | None:
    match = re.match(r"^https?://([a-z0-9-]+)\.supabase\.co", url.strip())
    return match.group(1) if match else None


def check_supabase_health() -> dict:
    secrets = get_integration_secrets()
    supabase_url = os.getenv("SUPABASE_URL", "").strip()
    result = {
        "configured": bool(supabase_url and os.getenv("SUPABASE_SERVICE_KEY")),
        "active_storage": "supabase" if database.supabase is not None else "sqlite",
        "fallback_reason": database.storage_fallback_reason,
        "tables": {},
    }

    if database.supabase is not None:
        for table in ("metrics", "incidents", "investigations"):
            try:
                database.supabase.table(table).select("*").limit(1).execute()
                result["tables"][table] = "ok"
            except Exception as error:
                result["tables"][table] = f"error: {error}"

    access_token = secrets["supabase_access_token"]
    project_ref = _project_ref_from_url(supabase_url)
    if access_token and project_ref:
        try:
            resp = httpx.get(
                f"https://api.supabase.com/v1/projects/{project_ref}/health",
                params={"services": ["db", "rest", "auth"]},
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=15,
            )
            resp.raise_for_status()
            result["management_health"] = resp.json()
        except httpx.HTTPError as error:
            result["management_health_error"] = str(error)

    return result


async def reconcile_supabase(
    target_url: str | None = None,
    incident_id: str = "manual",
    reason: str | None = None,
) -> dict:
    resolved_url = (target_url or (get_primary_api_target() or {}).get("url") or "").rstrip("/")
    health = check_supabase_health()

    if not resolved_url:
        return {
            "success": database.supabase is not None,
            "action": "supabase_reconcile",
            "supabase_health": health,
            "error": None if database.supabase is not None else "No target URL configured for reconciliation.",
        }

    secrets = get_integration_secrets()
    token = secrets["recovery_token"]
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{resolved_url}/recovery/execute",
                json={
                    "action": "reconcile",
                    "incident": incident_id,
                    "reconcile": True,
                    "reason": reason or "Supabase consistency reconciliation",
                    "actor": "sentinel-agent",
                },
                headers=headers,
            )
            resp.raise_for_status()
            body = resp.json()
        return {
            "success": bool(body.get("success", True)),
            "action": "supabase_reconcile",
            "result": body,
            "supabase_health": health,
        }
    except httpx.HTTPError as error:
        return {
            "success": False,
            "action": "supabase_reconcile",
            "error": str(error),
            "supabase_health": health,
        }
