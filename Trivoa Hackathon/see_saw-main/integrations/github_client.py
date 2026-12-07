import base64
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_integration_secrets

GITHUB_API_BASE = "https://api.github.com"


def _github_creds() -> tuple[str, str, str]:
    secrets = get_integration_secrets()
    return (
        secrets["github_token"],
        secrets["github_repo"],
        secrets["github_base_branch"],
    )


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_list_files(path: str = "", ref: str | None = None) -> dict:
    token, repo, base = _github_creds()
    if not token or not repo:
        return {"configured": False, "error": "GITHUB_TOKEN or GITHUB_REPO is not configured."}
    cleaned_path = path.strip("/")
    url = f"{GITHUB_API_BASE}/repos/{repo}/contents/{cleaned_path}" if cleaned_path else f"{GITHUB_API_BASE}/repos/{repo}/contents"
    params = {"ref": ref or base} if (ref or base) else {}
    try:
        resp = httpx.get(url, params=params, headers=_headers(token), timeout=15)
        resp.raise_for_status()
        data = resp.json()
        items = data if isinstance(data, list) else [data]
        return {
            "configured": True,
            "repo": repo,
            "items": [
                {"name": item.get("name"), "path": item.get("path"), "type": item.get("type"), "size": item.get("size")}
                for item in items[:100]
            ],
        }
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


def github_read_file(path: str, ref: str | None = None) -> dict:
    token, repo, base = _github_creds()
    if not token or not repo:
        return {"configured": False, "error": "GITHUB_TOKEN or GITHUB_REPO is not configured."}
    cleaned_path = path.strip("/")
    if not cleaned_path:
        return {"configured": True, "error": "File path is required."}
    params = {"ref": ref or base} if (ref or base) else {}
    try:
        resp = httpx.get(f"{GITHUB_API_BASE}/repos/{repo}/contents/{cleaned_path}", params=params, headers=_headers(token), timeout=15)
        resp.raise_for_status()
        data = resp.json()
        raw_content = data.get("content", "")
        encoding = data.get("encoding", "")
        if encoding == "base64" and raw_content:
            decoded = base64.b64decode(raw_content).decode("utf-8", errors="replace")
        else:
            decoded = str(raw_content)
        return {
            "configured": True,
            "repo": repo,
            "path": data.get("path", cleaned_path),
            "sha": data.get("sha"),
            "content": decoded[:16000],
            "truncated": len(decoded) > 16000,
        }
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


def github_recent_commits(limit: int = 10) -> dict:
    token, repo, base = _github_creds()
    if not token or not repo:
        return {"configured": False, "error": "GITHUB_TOKEN or GITHUB_REPO is not configured."}
    limit = max(1, min(int(limit), 30))
    params = {"per_page": limit}
    if base:
        params["sha"] = base
    try:
        resp = httpx.get(f"{GITHUB_API_BASE}/repos/{repo}/commits", params=params, headers=_headers(token), timeout=15)
        resp.raise_for_status()
        commits = resp.json()
        return {
            "configured": True,
            "repo": repo,
            "commits": [
                {
                    "sha": item.get("sha", "")[:8],
                    "message": (item.get("commit") or {}).get("message", "").splitlines()[0],
                    "author": ((item.get("commit") or {}).get("author") or {}).get("name"),
                    "date": ((item.get("commit") or {}).get("author") or {}).get("date"),
                }
                for item in commits
            ],
        }
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


async def github_create_fix_pr(
    incident_id: str,
    title: str,
    description: str,
    file_changes: list[dict],
    branch_name: str | None = None,
    base_branch: str | None = None,
) -> dict:
    token, repo, configured_base = _github_creds()
    if not token or not repo:
        return {"success": False, "action": "github_create_pr", "error": "GITHUB_TOKEN or GITHUB_REPO is missing."}

    if not file_changes or not isinstance(file_changes, list):
        return {"success": False, "action": "github_create_pr", "error": "file_changes must contain at least one {path, content} change."}

    for change in file_changes:
        if not isinstance(change, dict) or not change.get("path") or "content" not in change:
            return {"success": False, "action": "github_create_pr", "error": "Each item in file_changes must include 'path' and 'content'."}

    hdrs = _headers(token)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            target_base = (base_branch or configured_base).strip()
            if not target_base:
                repo_resp = await client.get(f"{GITHUB_API_BASE}/repos/{repo}", headers=hdrs)
                repo_resp.raise_for_status()
                target_base = repo_resp.json().get("default_branch") or "main"

            ref_resp = await client.get(f"{GITHUB_API_BASE}/repos/{repo}/git/ref/heads/{target_base}", headers=hdrs)
            ref_resp.raise_for_status()
            base_sha = ref_resp.json()["object"]["sha"]

            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            short_inc = re.sub(r"[^a-z0-9]", "", incident_id.lower())[:8] or "incident"
            branch = (branch_name or f"sentinel/fix-{short_inc}-{timestamp}").strip()

            create_ref = await client.post(
                f"{GITHUB_API_BASE}/repos/{repo}/git/refs",
                json={"ref": f"refs/heads/{branch}", "sha": base_sha},
                headers=hdrs,
            )
            create_ref.raise_for_status()

            updated_files = []
            for change in file_changes:
                file_path = str(change["path"]).strip("/")
                content_str = str(change["content"])
                encoded = base64.b64encode(content_str.encode("utf-8")).decode("ascii")

                existing_sha = None
                existing_resp = await client.get(
                    f"{GITHUB_API_BASE}/repos/{repo}/contents/{file_path}",
                    params={"ref": branch},
                    headers=hdrs,
                )
                if existing_resp.status_code == 200:
                    existing_sha = existing_resp.json().get("sha")

                commit_payload = {
                    "message": change.get("message") or f"fix(sentinel): {title}",
                    "content": encoded,
                    "branch": branch,
                }
                if existing_sha:
                    commit_payload["sha"] = existing_sha

                put_resp = await client.put(
                    f"{GITHUB_API_BASE}/repos/{repo}/contents/{file_path}",
                    json=commit_payload,
                    headers=hdrs,
                )
                put_resp.raise_for_status()
                updated_files.append(file_path)

            pr_resp = await client.post(
                f"{GITHUB_API_BASE}/repos/{repo}/pulls",
                json={
                    "title": title,
                    "body": f"{description}\n\n---\n*Opened autonomously by Project Sentinel for incident `{incident_id}`.*",
                    "head": branch,
                    "base": target_base,
                },
                headers=hdrs,
            )
            pr_resp.raise_for_status()
            pr_data = pr_resp.json()

        return {
            "success": True,
            "action": "github_create_pr",
            "repo": repo,
            "branch": branch,
            "base_branch": target_base,
            "pr_number": pr_data.get("number"),
            "pr_url": pr_data.get("html_url"),
            "files_updated": updated_files,
        }
    except httpx.HTTPError as error:
        return {"success": False, "action": "github_create_pr", "error": str(error)}


def github_list_branches() -> dict:
    token, repo, configured_base = _github_creds()
    if not token or not repo:
        return {"configured": False, "error": "GITHUB_TOKEN or GITHUB_REPO is not configured."}
    hdrs = _headers(token)
    try:
        repo_resp = httpx.get(f"{GITHUB_API_BASE}/repos/{repo}", headers=hdrs, timeout=15)
        repo_resp.raise_for_status()
        default_branch = repo_resp.json().get("default_branch") or configured_base or "main"

        branches_resp = httpx.get(
            f"{GITHUB_API_BASE}/repos/{repo}/branches",
            params={"per_page": 50},
            headers=hdrs,
            timeout=15,
        )
        branches_resp.raise_for_status()
        branches = [item.get("name") for item in branches_resp.json() if item.get("name")]
        return {
            "configured": True,
            "repo": repo,
            "default_branch": default_branch,
            "branches": branches,
        }
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


def github_get_tree(ref: str | None = None) -> dict:
    token, repo, configured_base = _github_creds()
    if not token or not repo:
        return {"configured": False, "error": "GITHUB_TOKEN or GITHUB_REPO is not configured."}
    hdrs = _headers(token)
    try:
        branch = (ref or configured_base).strip()
        if not branch:
            repo_resp = httpx.get(f"{GITHUB_API_BASE}/repos/{repo}", headers=hdrs, timeout=15)
            repo_resp.raise_for_status()
            branch = repo_resp.json().get("default_branch") or "main"

        tree_resp = httpx.get(
            f"{GITHUB_API_BASE}/repos/{repo}/git/trees/{branch}",
            params={"recursive": "1"},
            headers=hdrs,
            timeout=20,
        )
        tree_resp.raise_for_status()
        data = tree_resp.json()
        raw_tree = data.get("tree", []) if isinstance(data, dict) else []
        skip_prefixes = ("node_modules/", ".git/", "__pycache__/", ".venv/", "venv/", "dist/", "build/")
        files = [
            {
                "path": item.get("path"),
                "type": item.get("type"),
                "size": item.get("size", 0),
                "sha": item.get("sha"),
            }
            for item in raw_tree
            if item.get("type") == "blob"
            and item.get("path")
            and not any(seg in item["path"] for seg in skip_prefixes)
        ]
        files.sort(key=lambda item: item["path"])
        return {
            "configured": True,
            "repo": repo,
            "branch": branch,
            "truncated": bool(data.get("truncated")) or len(files) > 500,
            "files": files[:500],
        }
    except httpx.HTTPError as error:
        return {"configured": True, "error": str(error)}


async def github_commit_file(
    path: str,
    content: str,
    message: str,
    branch: str | None = None,
    sha: str | None = None,
) -> dict:
    token, repo, configured_base = _github_creds()
    if not token or not repo:
        return {"success": False, "error": "GITHUB_TOKEN or GITHUB_REPO is missing."}
    cleaned_path = path.strip("/")
    if not cleaned_path:
        return {"success": False, "error": "File path is required."}
    hdrs = _headers(token)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            target_branch = (branch or configured_base).strip()
            if not target_branch:
                repo_resp = await client.get(f"{GITHUB_API_BASE}/repos/{repo}", headers=hdrs)
                repo_resp.raise_for_status()
                target_branch = repo_resp.json().get("default_branch") or "main"

            file_sha = sha
            if not file_sha:
                existing = await client.get(
                    f"{GITHUB_API_BASE}/repos/{repo}/contents/{cleaned_path}",
                    params={"ref": target_branch},
                    headers=hdrs,
                )
                if existing.status_code == 200:
                    file_sha = existing.json().get("sha")

            encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
            payload = {
                "message": message.strip() or f"Update {cleaned_path} via SeeSaw Code Studio",
                "content": encoded,
                "branch": target_branch,
            }
            if file_sha:
                payload["sha"] = file_sha

            put_resp = await client.put(
                f"{GITHUB_API_BASE}/repos/{repo}/contents/{cleaned_path}",
                json=payload,
                headers=hdrs,
            )
            put_resp.raise_for_status()
            data = put_resp.json()
            commit = data.get("commit") or {}
            content_meta = data.get("content") or {}
        return {
            "success": True,
            "repo": repo,
            "branch": target_branch,
            "path": cleaned_path,
            "sha": content_meta.get("sha"),
            "commit_sha": commit.get("sha"),
            "commit_url": commit.get("html_url"),
        }
    except httpx.HTTPError as error:
        return {"success": False, "error": str(error)}
