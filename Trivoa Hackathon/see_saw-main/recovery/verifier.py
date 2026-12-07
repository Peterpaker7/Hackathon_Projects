import asyncio
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_primary_api_target, get_target_for_service

load_dotenv(ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")

TARGET_URL = os.getenv("TARGET_URL", "").rstrip(" /")
_INITIAL_TARGET_URL = TARGET_URL


def _resolve_target(service_name: str | None = None) -> tuple[str, str]:
    if TARGET_URL != _INITIAL_TARGET_URL:
        return TARGET_URL.rstrip(" /"), "api"
    target = get_target_for_service(service_name) if service_name else get_primary_api_target()
    if target and target.get("url"):
        return str(target["url"]).rstrip(" /"), str(target.get("target_type", "api"))
    return (TARGET_URL or os.getenv("TARGET_URL", "")).rstrip(" /"), "api"


async def verify_recovery(
    attempts: int = 5,
    delay: int = 3,
    service_name: str | None = None,
    action: str | None = None,
    execution_result: dict | None = None,
):
    if action == "github_create_pr":
        pr_url = (execution_result or {}).get("pr_url")
        return {
            "verified": bool(pr_url),
            "kind": "pr_opened",
            "pr_url": pr_url,
            "attempt": 1,
            "reason": (
                f"Fix Pull Request opened: {pr_url}"
                if pr_url
                else "Pull request URL missing after GitHub fix."
            ),
        }

    target_url, target_type = _resolve_target(service_name)
    if not target_url:
        return {
            "verified": False,
            "reason": "TARGET_URL is missing",
        }

    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        for attempt in range(attempts):
            try:
                if target_type == "web":
                    response = await client.get(target_url)
                    if response.is_success:
                        return {
                            "verified": True,
                            "attempt": attempt + 1,
                            "health": {"http_status": response.status_code, "url": target_url},
                        }
                else:
                    response = await client.get(f"{target_url}/health")
                    if response.status_code == 200:
                        data = response.json()
                        if isinstance(data, dict) and data.get("status") == "healthy":
                            return {
                                "verified": True,
                                "attempt": attempt + 1,
                                "health": data,
                            }

            except (httpx.HTTPError, ValueError):
                pass

            if attempt < attempts - 1:
                await asyncio.sleep(delay)

    return {
        "verified": False,
        "reason": "Application did not become healthy.",
    }
