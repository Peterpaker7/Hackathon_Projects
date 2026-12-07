import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config_store import (
    get_integration_secrets,
    get_mcp_servers,
    get_primary_api_target,
    get_target_for_service,
)
from database import get_recent_metrics as read_recent_metrics
from integrations.env_auditor import audit_environment_variables
from integrations.github_client import (
    github_list_files,
    github_read_file,
    github_recent_commits,
)
from integrations.mcp_client import call_mcp_tool, discover_mcp_tools
from integrations.render_client import get_render_deploys, get_render_service_status
from integrations.supabase_client import check_supabase_health
from integrations.vercel_client import get_vercel_deployments

load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BACKEND_DIR / ".env")

TARGET_URL = os.getenv("TARGET_URL", "").rstrip("/")
_INITIAL_TARGET_URL = TARGET_URL


def _resolve_target_url(service_name: str | None = None) -> str:
    if TARGET_URL != _INITIAL_TARGET_URL:
        return TARGET_URL.rstrip("/")
    target = get_target_for_service(service_name) if service_name else get_primary_api_target()
    if target and target.get("url"):
        return str(target["url"]).rstrip("/")
    return TARGET_URL.rstrip("/")


def get_recent_metrics(limit: int = 10, service_name: str | None = None):
    """Retrieve recent monitoring records from the configured store."""
    limit = max(1, min(int(limit), 50))
    return read_recent_metrics(limit, service_name=service_name)


def get_recent_logs(limit: int = 20, service_name: str | None = None):
    """Retrieve recent application logs from Target App."""
    resolved_url = _resolve_target_url(service_name)
    if not resolved_url:
        return {"error": "TARGET_URL is not configured"}

    limit = max(1, min(int(limit), 100))

    try:
        response = httpx.get(
            f"{resolved_url}/logs/recent",
            params={"limit": limit},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as error:
        return {"error": str(error)}


def check_target_health(service_name: str | None = None):
    """Check the health endpoint of Target App."""
    resolved_url = _resolve_target_url(service_name)
    if not resolved_url:
        return {"error": "TARGET_URL is not configured"}

    try:
        response = httpx.get(f"{resolved_url}/health", timeout=10)
        try:
            health_data = response.json()
        except ValueError:
            health_data = {}

        application_is_healthy = (
            health_data.get("status") == "healthy"
            if isinstance(health_data, dict) and "status" in health_data
            else response.is_success
        )

        return {
            "http_status": response.status_code,
            "is_healthy": response.is_success and application_is_healthy,
            "response": response.text[:2000],
        }
    except httpx.HTTPError as error:
        return {"is_healthy": False, "error": str(error)}


def list_mcp_tools() -> dict:
    """List enabled MCP servers and discover their tools."""
    servers = [s for s in get_mcp_servers() if s.get("enabled", True)]
    return {
        "servers": [discover_mcp_tools(s["id"]) for s in servers]
    }


def call_mcp_diagnostic_tool(server: str, tool: str, arguments: dict | None = None) -> dict:
    """Invoke a read-only diagnostic tool on a configured MCP server."""
    lowered = tool.lower()
    if not any(prefix in lowered for prefix in ("get", "list", "read", "check", "describe", "inspect", "status", "search", "query", "log")):
        return {
            "error": (
                f"Tool '{tool}' looks mutating and cannot run directly during investigation. "
                "Recommend action='mcp_tool' with mcp_params so policy & approval guardrails apply."
            )
        }
    return call_mcp_tool(server, tool, arguments or {})


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_recent_metrics",
            "description": "Get recent CPU, memory, latency and health monitoring records.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of recent metric records, maximum 50."},
                    "service_name": {"type": "string", "description": "Optional service name filter."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_logs",
            "description": "Retrieve recent logs from the monitored application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of log records, maximum 100."},
                    "service_name": {"type": "string", "description": "Optional target service name."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_target_health",
            "description": "Check whether the monitored application is healthy.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_name": {"type": "string", "description": "Optional target service name."},
                },
                "required": [],
            },
        },
    },
]

_INTEGRATION_TOOL_DEFS = {
    "check_supabase_health": {
        "type": "function",
        "function": {
            "name": "check_supabase_health",
            "description": "Check Supabase database table connectivity and management API health.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    "get_render_service_status": {
        "type": "function",
        "function": {
            "name": "get_render_service_status",
            "description": "Inspect Render service status and configuration.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    "get_render_deploys": {
        "type": "function",
        "function": {
            "name": "get_render_deploys",
            "description": "List recent deployments for the Render service.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "description": "Number of deploys (1-20)."}},
                "required": [],
            },
        },
    },
    "get_vercel_deployments": {
        "type": "function",
        "function": {
            "name": "get_vercel_deployments",
            "description": "List recent Vercel deployments for the frontend project.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "description": "Number of deployments (1-20)."}},
                "required": [],
            },
        },
    },
    "audit_environment_variables": {
        "type": "function",
        "function": {
            "name": "audit_environment_variables",
            "description": "Inspect Render & Vercel environment variables (masked safely) and detect missing, localhost, mismatched, or misconfigured env vars.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    "github_list_files": {
        "type": "function",
        "function": {
            "name": "github_list_files",
            "description": "List files/directories in the configured GitHub repository.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Directory path inside repo (empty for root)."}},
                "required": [],
            },
        },
    },
    "github_read_file": {
        "type": "function",
        "function": {
            "name": "github_read_file",
            "description": "Read a source file from the configured GitHub repository before proposing a fix PR.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "File path inside the repository."}},
                "required": ["path"],
            },
        },
    },
    "github_recent_commits": {
        "type": "function",
        "function": {
            "name": "github_recent_commits",
            "description": "List recent commits on the configured GitHub repository.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer", "description": "Number of commits (1-30)."}},
                "required": [],
            },
        },
    },
    "list_mcp_tools": {
        "type": "function",
        "function": {
            "name": "list_mcp_tools",
            "description": "List tools exposed by configured MCP servers.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    "call_mcp_diagnostic_tool": {
        "type": "function",
        "function": {
            "name": "call_mcp_diagnostic_tool",
            "description": "Call a read-only diagnostic tool on a configured MCP server.",
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "MCP server ID or name."},
                    "tool": {"type": "string", "description": "Tool name."},
                    "arguments": {"type": "object", "description": "Tool arguments JSON object."},
                },
                "required": ["server", "tool"],
            },
        },
    },
}


def get_tool_definitions() -> list[dict]:
    defs = list(TOOL_DEFINITIONS)
    secrets = get_integration_secrets()
    defs.append(_INTEGRATION_TOOL_DEFS["check_supabase_health"])
    if secrets["render_api_key"] and secrets["render_service_id"]:
        defs.append(_INTEGRATION_TOOL_DEFS["get_render_service_status"])
        defs.append(_INTEGRATION_TOOL_DEFS["get_render_deploys"])
    if secrets["vercel_token"] and secrets["vercel_project_id"]:
        defs.append(_INTEGRATION_TOOL_DEFS["get_vercel_deployments"])
    if (secrets["render_api_key"] and secrets["render_service_id"]) or (secrets["vercel_token"] and secrets["vercel_project_id"]):
        defs.append(_INTEGRATION_TOOL_DEFS["audit_environment_variables"])
    if secrets["github_token"] and secrets["github_repo"]:
        defs.append(_INTEGRATION_TOOL_DEFS["github_list_files"])
        defs.append(_INTEGRATION_TOOL_DEFS["github_read_file"])
        defs.append(_INTEGRATION_TOOL_DEFS["github_recent_commits"])
    if any(s.get("enabled", True) for s in get_mcp_servers()):
        defs.append(_INTEGRATION_TOOL_DEFS["list_mcp_tools"])
        defs.append(_INTEGRATION_TOOL_DEFS["call_mcp_diagnostic_tool"])
    return defs


AVAILABLE_TOOLS = {
    "get_recent_metrics": get_recent_metrics,
    "get_recent_logs": get_recent_logs,
    "check_target_health": check_target_health,
    "check_supabase_health": check_supabase_health,
    "get_render_service_status": get_render_service_status,
    "get_render_deploys": get_render_deploys,
    "get_vercel_deployments": get_vercel_deployments,
    "audit_environment_variables": audit_environment_variables,
    "github_list_files": github_list_files,
    "github_read_file": github_read_file,
    "github_recent_commits": github_recent_commits,
    "list_mcp_tools": list_mcp_tools,
    "call_mcp_diagnostic_tool": call_mcp_diagnostic_tool,
}
