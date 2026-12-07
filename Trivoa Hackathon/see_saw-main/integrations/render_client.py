import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_integration_secrets

RENDER_API_BASE = "https://api.render.com/v1"


def _render_creds(service_id: str | None = None) -> tuple[str, str]:
    secrets = get_integration_secrets()
    api_key = secrets["render_api_key"]
    sid = (service_id or secrets["render_service_id"]).strip()
    return api_key, sid


def _headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def get_render_service_status(service_id: str | None = None) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"configured": False, "error": "RENDER_API_KEY or RENDER_SERVICE_ID is not configured."}
    try:
        resp = httpx.get(f"{RENDER_API_BASE}/services/{sid}", headers=_headers(api_key), timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return {"configured": True, "service": data}
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


def get_render_deploys(service_id: str | None = None, limit: int = 5) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"configured": False, "error": "RENDER_API_KEY or RENDER_SERVICE_ID is not configured."}
    limit = max(1, min(int(limit), 20))
    try:
        resp = httpx.get(
            f"{RENDER_API_BASE}/services/{sid}/deploys",
            params={"limit": limit},
            headers=_headers(api_key),
            timeout=15,
        )
        resp.raise_for_status()
        return {"configured": True, "deploys": resp.json()}
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


async def restart_render_service(service_id: str | None = None) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"success": False, "action": "render_restart", "error": "RENDER_API_KEY or RENDER_SERVICE_ID is missing."}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{RENDER_API_BASE}/services/{sid}/restart",
                headers=_headers(api_key),
            )
            resp.raise_for_status()
            body = resp.json() if resp.text else {"status": "restarting"}
        return {"success": True, "action": "render_restart", "service_id": sid, "result": body}
    except httpx.HTTPError as error:
        return {"success": False, "action": "render_restart", "error": str(error)}


async def redeploy_render_service(service_id: str | None = None, clear_cache: bool = False) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"success": False, "action": "render_redeploy", "error": "RENDER_API_KEY or RENDER_SERVICE_ID is missing."}
    payload = {"clearCache": "clear" if clear_cache else "do_not_clear"}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{RENDER_API_BASE}/services/{sid}/deploys",
                json=payload,
                headers=_headers(api_key),
            )
            resp.raise_for_status()
            body = resp.json()
        return {"success": True, "action": "render_redeploy", "service_id": sid, "deploy": body}
    except httpx.HTTPError as error:
        return {"success": False, "action": "render_redeploy", "error": str(error)}


async def rollback_render_service(service_id: str | None = None, deploy_id: str | None = None) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"success": False, "action": "render_rollback", "error": "RENDER_API_KEY or RENDER_SERVICE_ID is missing."}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            target_deploy_id = deploy_id
            if not target_deploy_id:
                deploys_resp = await client.get(
                    f"{RENDER_API_BASE}/services/{sid}/deploys",
                    params={"limit": 10},
                    headers=_headers(api_key),
                )
                deploys_resp.raise_for_status()
                items = deploys_resp.json()
                candidates = []
                for item in items if isinstance(items, list) else []:
                    deploy = item.get("deploy", item) if isinstance(item, dict) else {}
                    if deploy.get("status") in {"deactivated", "live"} and deploy.get("id"):
                        candidates.append(deploy["id"])
                if len(candidates) >= 2:
                    target_deploy_id = candidates[1]
                elif candidates:
                    target_deploy_id = candidates[0]

            if not target_deploy_id:
                return {"success": False, "action": "render_rollback", "error": "No previous Render deploy found to roll back to."}

            resp = await client.post(
                f"{RENDER_API_BASE}/services/{sid}/rollback",
                json={"deployId": target_deploy_id},
                headers=_headers(api_key),
            )
            resp.raise_for_status()
            body = resp.json() if resp.text else {"deployId": target_deploy_id}
        return {
            "success": True,
            "action": "render_rollback",
            "service_id": sid,
            "deploy_id": target_deploy_id,
            "result": body,
        }
    except httpx.HTTPError as error:
        return {"success": False, "action": "render_rollback", "error": str(error)}


def get_render_env_vars(service_id: str | None = None) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"configured": False, "error": "RENDER_API_KEY or RENDER_SERVICE_ID is not configured."}
    try:
        resp = httpx.get(
            f"{RENDER_API_BASE}/services/{sid}/env-vars",
            params={"limit": 100},
            headers=_headers(api_key),
            timeout=15,
        )
        resp.raise_for_status()
        raw = resp.json()
        items = []
        for entry in raw if isinstance(raw, list) else []:
            env_obj = entry.get("envVar", entry) if isinstance(entry, dict) else {}
            if isinstance(env_obj, dict) and env_obj.get("key") is not None:
                items.append({
                    "key": str(env_obj.get("key")),
                    "value": "" if env_obj.get("value") is None else str(env_obj.get("value")),
                })
        return {"configured": True, "service_id": sid, "env_vars": items}
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


async def update_render_env_var(
    key: str,
    value: str,
    service_id: str | None = None,
    redeploy: bool = True,
) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"success": False, "action": "render_update_env_var", "error": "RENDER_API_KEY or RENDER_SERVICE_ID is missing."}
    cleaned_key = key.strip()
    if not cleaned_key:
        return {"success": False, "action": "render_update_env_var", "error": "Environment variable key is required."}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.put(
                f"{RENDER_API_BASE}/services/{sid}/env-vars/{cleaned_key}",
                json={"value": str(value)},
                headers=_headers(api_key),
            )
            resp.raise_for_status()
            updated = resp.json() if resp.text else {"key": cleaned_key}
        deploy_result = None
        if redeploy:
            deploy_result = await redeploy_render_service(service_id=sid)
        return {
            "success": True,
            "action": "render_update_env_var",
            "service_id": sid,
            "key": cleaned_key,
            "redeployed": bool(deploy_result and deploy_result.get("success")),
            "result": updated,
        }
    except httpx.HTTPError as error:
        return {"success": False, "action": "render_update_env_var", "error": str(error)}


async def delete_render_env_var(key: str, service_id: str | None = None) -> dict:
    api_key, sid = _render_creds(service_id)
    if not api_key or not sid:
        return {"success": False, "error": "RENDER_API_KEY or RENDER_SERVICE_ID is missing."}
    cleaned_key = key.strip()
    if not cleaned_key:
        return {"success": False, "error": "Environment variable key is required."}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.delete(
                f"{RENDER_API_BASE}/services/{sid}/env-vars/{cleaned_key}",
                headers=_headers(api_key),
            )
            resp.raise_for_status()
        return {"success": True, "service_id": sid, "key": cleaned_key}
    except httpx.HTTPError as error:
        return {"success": False, "error": str(error)}
