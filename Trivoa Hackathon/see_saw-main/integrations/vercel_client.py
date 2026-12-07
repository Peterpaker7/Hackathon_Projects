import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_integration_secrets

VERCEL_API_BASE = "https://api.vercel.com"


def _vercel_creds(project_id: str | None = None, team_id: str | None = None) -> tuple[str, str, str]:
    secrets = get_integration_secrets()
    token = secrets["vercel_token"]
    pid = (project_id or secrets["vercel_project_id"]).strip()
    tid = (team_id or secrets["vercel_team_id"]).strip()
    return token, pid, tid


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _team_params(team_id: str, extra: dict | None = None) -> dict:
    params = dict(extra or {})
    if team_id:
        params["teamId"] = team_id
    return params


def _validate_vercel_token_shape(token: str) -> str | None:
    stripped = token.strip()
    if stripped.startswith(("srv-", "rnd_", "sbp_", "ghp_", "github_pat_")):
        return (
            "The saved Vercel API Token looks like a Render, Supabase, or GitHub credential "
            f"('{stripped[:4]}...'). Create a real Vercel API Token at vercel.com/account/tokens "
            "and update it on Connections & Keys."
        )
    return None


def get_vercel_deployments(project_id: str | None = None, limit: int = 5) -> dict:
    token, pid, tid = _vercel_creds(project_id)
    if not token or not pid:
        return {"configured": False, "error": "VERCEL_TOKEN or VERCEL_PROJECT_ID is not configured."}
    token_err = _validate_vercel_token_shape(token)
    if token_err:
        return {"configured": True, "project_id": pid, "error": token_err}
    limit = max(1, min(int(limit), 20))
    try:
        resp = httpx.get(
            f"{VERCEL_API_BASE}/v6/deployments",
            params=_team_params(tid, {"projectId": pid, "limit": limit}),
            headers=_headers(token),
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        return {"configured": True, "project_id": pid, "deployments": data.get("deployments", [])}
    except httpx.HTTPError as error:
        return {"configured": True, "project_id": pid, "error": str(error)}


async def redeploy_vercel_project(
    deployment_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    token, pid, tid = _vercel_creds(project_id)
    if not token or not pid:
        return {"success": False, "action": "vercel_redeploy", "error": "VERCEL_TOKEN or VERCEL_PROJECT_ID is missing."}
    token_err = _validate_vercel_token_shape(token)
    if token_err:
        return {"success": False, "action": "vercel_redeploy", "error": token_err}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            source_id = deployment_id
            project_name = pid
            if not source_id:
                list_resp = await client.get(
                    f"{VERCEL_API_BASE}/v6/deployments",
                    params=_team_params(tid, {"projectId": pid, "limit": 5}),
                    headers=_headers(token),
                )
                list_resp.raise_for_status()
                deployments = list_resp.json().get("deployments", [])
                if not deployments:
                    return {"success": False, "action": "vercel_redeploy", "error": "No existing Vercel deployment found to redeploy."}
                source_id = deployments[0].get("uid") or deployments[0].get("id")
                project_name = deployments[0].get("name") or pid
            elif project_name.startswith("prj_"):
                proj_resp = await client.get(
                    f"{VERCEL_API_BASE}/v9/projects/{pid}",
                    params=_team_params(tid),
                    headers=_headers(token),
                )
                if proj_resp.is_success:
                    project_name = proj_resp.json().get("name") or pid

            resp = await client.post(
                f"{VERCEL_API_BASE}/v13/deployments",
                params=_team_params(tid),
                json={"name": project_name, "deploymentId": source_id, "target": "production"},
                headers=_headers(token),
            )
            resp.raise_for_status()
            body = resp.json()
        return {
            "success": True,
            "action": "vercel_redeploy",
            "project_id": pid,
            "deployment_url": body.get("url"),
            "deployment_id": body.get("id"),
            "result": body,
        }
    except httpx.HTTPError as error:
        return {"success": False, "action": "vercel_redeploy", "error": str(error)}


async def rollback_vercel_deployment(
    deployment_id: str | None = None,
    project_id: str | None = None,
) -> dict:
    token, pid, tid = _vercel_creds(project_id)
    if not token or not pid:
        return {"success": False, "action": "vercel_rollback", "error": "VERCEL_TOKEN or VERCEL_PROJECT_ID is missing."}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            target_id = deployment_id
            if not target_id:
                list_resp = await client.get(
                    f"{VERCEL_API_BASE}/v6/deployments",
                    params=_team_params(tid, {"projectId": pid, "state": "READY", "target": "production", "limit": 10}),
                    headers=_headers(token),
                )
                list_resp.raise_for_status()
                deployments = list_resp.json().get("deployments", [])
                if len(deployments) >= 2:
                    target_id = deployments[1].get("uid") or deployments[1].get("id")
                elif deployments:
                    target_id = deployments[0].get("uid") or deployments[0].get("id")

            if not target_id:
                return {"success": False, "action": "vercel_rollback", "error": "No READY Vercel deployment found for rollback."}

            resp = await client.post(
                f"{VERCEL_API_BASE}/v9/projects/{pid}/rollback/{target_id}",
                params=_team_params(tid),
                headers=_headers(token),
            )
            resp.raise_for_status()
            body = resp.json() if resp.text else {"deploymentId": target_id}
        return {
            "success": True,
            "action": "vercel_rollback",
            "project_id": pid,
            "deployment_id": target_id,
            "result": body,
        }
    except httpx.HTTPError as error:
        return {"success": False, "action": "vercel_rollback", "error": str(error)}


def get_vercel_env_vars(project_id: str | None = None) -> dict:
    token, pid, tid = _vercel_creds(project_id)
    if not token or not pid:
        return {"configured": False, "error": "VERCEL_TOKEN or VERCEL_PROJECT_ID is not configured."}
    token_err = _validate_vercel_token_shape(token)
    if token_err:
        return {"configured": True, "project_id": pid, "error": token_err}
    try:
        resp = httpx.get(
            f"{VERCEL_API_BASE}/v10/projects/{pid}/env",
            params=_team_params(tid, {"decrypt": "true"}),
            headers=_headers(token),
            timeout=15,
        )
        if resp.status_code in {400, 403}:
            # Retry without decrypt=true if token lacks decrypt permission
            resp = httpx.get(
                f"{VERCEL_API_BASE}/v10/projects/{pid}/env",
                params=_team_params(tid),
                headers=_headers(token),
                timeout=15,
            )
        resp.raise_for_status()
        data = resp.json()
        envs = data.get("envs", []) if isinstance(data, dict) else []
        items = [
            {
                "id": item.get("id"),
                "key": str(item.get("key", "")),
                "value": "" if item.get("value") is None else str(item.get("value")),
                "type": item.get("type", "encrypted"),
                "target": item.get("target", []),
                "decrypted": (
                    False
                    if item.get("type") == "sensitive"
                    else (
                        item.get("type") != "encrypted"
                        or (bool(item.get("value")) and not str(item.get("value")).startswith("encrypted_"))
                    )
                ),
            }
            for item in envs
            if isinstance(item, dict) and item.get("key")
        ]
        return {"configured": True, "project_id": pid, "env_vars": items}
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


async def update_vercel_env_var(
    key: str,
    value: str,
    target: list[str] | None = None,
    env_type: str = "encrypted",
    project_id: str | None = None,
    redeploy: bool = True,
) -> dict:
    token, pid, tid = _vercel_creds(project_id)
    if not token or not pid:
        return {"success": False, "action": "vercel_update_env_var", "error": "VERCEL_TOKEN or VERCEL_PROJECT_ID is missing."}
    cleaned_key = key.strip()
    if not cleaned_key:
        return {"success": False, "action": "vercel_update_env_var", "error": "Environment variable key is required."}

    resolved_targets = [t for t in (target or ["production", "preview"]) if t in {"production", "preview", "development"}]
    if not resolved_targets:
        resolved_targets = ["production", "preview"]
    resolved_type = env_type if env_type in {"plain", "encrypted", "sensitive", "secret"} else "encrypted"

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{VERCEL_API_BASE}/v10/projects/{pid}/env",
                params=_team_params(tid, {"upsert": "true"}),
                json={
                    "key": cleaned_key,
                    "value": str(value),
                    "type": resolved_type,
                    "target": resolved_targets,
                },
                headers=_headers(token),
            )
            resp.raise_for_status()
            updated = resp.json() if resp.text else {"key": cleaned_key}

        deploy_result = None
        if redeploy:
            deploy_result = await redeploy_vercel_project(project_id=pid)
        return {
            "success": True,
            "action": "vercel_update_env_var",
            "project_id": pid,
            "key": cleaned_key,
            "redeployed": bool(deploy_result and deploy_result.get("success")),
            "result": updated,
        }
    except httpx.HTTPError as error:
        return {"success": False, "action": "vercel_update_env_var", "error": str(error)}


async def delete_vercel_env_var(env_id: str, project_id: str | None = None) -> dict:
    token, pid, tid = _vercel_creds(project_id)
    if not token or not pid:
        return {"success": False, "error": "VERCEL_TOKEN or VERCEL_PROJECT_ID is missing."}
    cleaned_id = env_id.strip()
    if not cleaned_id:
        return {"success": False, "error": "Vercel environment variable id is required."}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.delete(
                f"{VERCEL_API_BASE}/v9/projects/{pid}/env/{cleaned_id}",
                params=_team_params(tid),
                headers=_headers(token),
            )
            resp.raise_for_status()
        return {"success": True, "project_id": pid, "id": cleaned_id}
    except httpx.HTTPError as error:
        return {"success": False, "error": str(error)}
