import json
import subprocess
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_mcp_servers


def _parse_mcp_response(resp: httpx.Response) -> dict:
    content_type = resp.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    return json.loads(payload)
        raise ValueError("Empty SSE response from MCP server.")
    return resp.json()


def _http_jsonrpc(server: dict, method: str, params: dict | None = None) -> dict:
    url = server["url"]
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if server.get("auth_token"):
        headers["Authorization"] = f"Bearer {server['auth_token']}"

    with httpx.Client(timeout=20) as client:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "project-sentinel", "version": "1.0.0"},
            },
        }
        init_resp = client.post(url, json=init_payload, headers=headers)
        init_resp.raise_for_status()
        session_id = init_resp.headers.get("mcp-session-id")
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        req_payload = {"jsonrpc": "2.0", "id": 2, "method": method}
        if params is not None:
            req_payload["params"] = params
        resp = client.post(url, json=req_payload, headers=headers)
        resp.raise_for_status()
        parsed = _parse_mcp_response(resp)
        if "error" in parsed:
            raise RuntimeError(str(parsed["error"]))
        return parsed.get("result", {})


def _stdio_jsonrpc(server: dict, method: str, params: dict | None = None) -> dict:
    command = server.get("command", "")
    args = server.get("args", [])
    messages = [
        json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "project-sentinel", "version": "1.0.0"},
            },
        }),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": method, **({"params": params} if params is not None else {})}),
    ]
    proc = subprocess.run(
        [command, *args],
        input="\n".join(messages) + "\n",
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or f"MCP process exited with {proc.returncode}")

    last_result = {}
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("id") == 2:
            if "error" in msg:
                raise RuntimeError(str(msg["error"]))
            last_result = msg.get("result", {})
    return last_result


def _find_server(server_id_or_name: str) -> dict | None:
    for server in get_mcp_servers(include_secrets=True):
        if server["id"] == server_id_or_name or server["name"].lower() == server_id_or_name.lower():
            return server
    return None


def discover_mcp_tools(server_id_or_name: str) -> dict:
    server = _find_server(server_id_or_name)
    if server is None:
        return {"success": False, "error": f"MCP server '{server_id_or_name}' not found."}
    if not server.get("enabled", True):
        return {"success": False, "error": f"MCP server '{server['name']}' is disabled."}
    try:
        if server["transport"] == "http":
            result = _http_jsonrpc(server, "tools/list", {})
        else:
            result = _stdio_jsonrpc(server, "tools/list", {})
        tools = result.get("tools", []) if isinstance(result, dict) else []
        return {
            "success": True,
            "server": server["name"],
            "tools": [
                {
                    "name": t.get("name"),
                    "description": t.get("description", ""),
                    "inputSchema": t.get("inputSchema", {}),
                }
                for t in tools
                if isinstance(t, dict)
            ],
        }
    except Exception as error:
        return {"success": False, "server": server["name"], "error": str(error)}


def call_mcp_tool(server_id_or_name: str, tool_name: str, arguments: dict | None = None) -> dict:
    server = _find_server(server_id_or_name)
    if server is None:
        return {"success": False, "action": "mcp_tool", "error": f"MCP server '{server_id_or_name}' not found."}
    if not server.get("enabled", True):
        return {"success": False, "action": "mcp_tool", "error": f"MCP server '{server['name']}' is disabled."}
    try:
        params = {"name": tool_name, "arguments": arguments or {}}
        if server["transport"] == "http":
            result = _http_jsonrpc(server, "tools/call", params)
        else:
            result = _stdio_jsonrpc(server, "tools/call", params)
        return {
            "success": not bool(result.get("isError")) if isinstance(result, dict) else True,
            "action": "mcp_tool",
            "server": server["name"],
            "tool": tool_name,
            "result": result,
        }
    except Exception as error:
        return {"success": False, "action": "mcp_tool", "server": server["name"], "tool": tool_name, "error": str(error)}
