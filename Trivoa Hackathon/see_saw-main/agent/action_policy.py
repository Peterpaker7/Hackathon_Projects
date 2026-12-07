import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import HEALING_ACTIONS, get_healing_policy, get_mcp_servers

ALLOWED_ACTIONS = set(HEALING_ACTIONS) | {
    "investigate_logs",
    "monitor",
    "none",
}

OBSERVE_ONLY_ACTIONS = {"investigate_logs", "monitor", "none"}


def validate_action(report: dict):
    recommendation = report.get("recommended_action") or {}
    action = recommendation.get("action", "none") or "none"

    if action not in ALLOWED_ACTIONS:
        return {
            "allowed": False,
            "action": "none",
            "requires_approval": True,
            "status": "blocked",
            "reason": "Action is not in the backend allowlist.",
        }

    if action in OBSERVE_ONLY_ACTIONS:
        return {
            "allowed": True,
            "action": action,
            "requires_approval": False,
            "status": "recommendation_only",
            "reason": "This action does not execute a destructive operation.",
        }

    policy = get_healing_policy()
    mode = policy.get("action_modes", {}).get(action, "approval")

    if mode == "disabled":
        return {
            "allowed": False,
            "action": action,
            "requires_approval": True,
            "status": "blocked",
            "reason": f"Action '{action}' is disabled by healing policy.",
        }

    if action == "github_create_pr":
        fix_patch = recommendation.get("fix_patch") or report.get("fix_patch") or {}
        file_changes = fix_patch.get("file_changes") if isinstance(fix_patch, dict) else None
        if not file_changes:
            return {
                "allowed": True,
                "action": action,
                "requires_approval": True,
                "status": "awaiting_approval",
                "reason": "PR creation requires file_changes patch or human review.",
            }

    if action == "mcp_tool":
        mcp_params = recommendation.get("mcp_params") or {}
        server_ref = str(mcp_params.get("server") or "").lower()
        for srv in get_mcp_servers():
            if srv["id"].lower() == server_ref or srv["name"].lower() == server_ref:
                if srv.get("auto_approve_tools") and mode != "approval":
                    mode = "auto"
                break

    if mode == "auto":
        return {
            "allowed": True,
            "action": action,
            "requires_approval": False,
            "status": "auto_approved",
            "reason": f"Action '{action}' is permitted for automatic self-healing by policy.",
        }

    return {
        "allowed": True,
        "action": action,
        "requires_approval": True,
        "status": "awaiting_approval",
        "reason": f"Action '{action}' requires human approval before execution.",
    }
