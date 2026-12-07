import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx

from agent import llm
from auth import create_access_token
import config_store
import database
from integrations import supabase_studio, vercel_client
import main


def _auth_headers() -> dict[str, str]:
    token, _ = create_access_token("admin")
    return {"Authorization": f"Bearer {token}"}


def _isolate_stores(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-studio-test.db")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    database._initialize_sqlite()


def test_studio_endpoints_require_operator_auth():
    client = TestClient(main.app)
    assert client.get("/code/branches").status_code == 401
    assert client.get("/database/tables").status_code == 401
    assert client.get("/hosting/overview").status_code == 401


def test_code_analyze_detects_vulnerabilities_and_returns_alternatives(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)
    monkeypatch.setattr(
        llm,
        "chat_completion",
        lambda *args, **kwargs: (
            SimpleNamespace(
                content=json.dumps({
                    "summary": "Found critical security vulnerabilities.",
                    "score": 45,
                    "issues": [
                        {
                            "line": 2,
                            "severity": "high",
                            "category": "security",
                            "title": "Hardcoded API secret",
                            "explanation": "Secret credentials should not be hardcoded in source code.",
                            "vulnerable_snippet": 'API_SECRET = "sk_live_verysecret123456"',
                            "stronger_alternative": 'API_SECRET = os.environ["API_SECRET"]',
                        }
                    ],
                })
            ),
            "mock-llm",
        ),
    )

    sample_code = "\n".join([
        "import subprocess",
        'API_SECRET = "sk_live_verysecret123456"',
        "def run(user_cmd: str):",
        "    return subprocess.run(user_cmd, shell=True)",
        "def calc(expr: str):",
        "    return eval(expr)",
    ])

    client = TestClient(main.app)
    res = client.post(
        "/code/analyze",
        headers=_auth_headers(),
        json={"path": "app/runner.py", "content": sample_code},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert len(body["issues"]) >= 3
    for issue in body["issues"]:
        assert issue.get("stronger_alternative")
        assert (issue.get("line") or issue.get("line_start")) >= 1


def test_code_assist_and_github_studio_commit_and_pr_routes(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)

    monkeypatch.setattr(
        main,
        "github_list_branches",
        lambda: {
            "configured": True,
            "repo": "acme/web",
            "default_branch": "main",
            "branches": ["main", "dev"],
        },
    )
    monkeypatch.setattr(
        main,
        "github_get_tree",
        lambda ref=None: {
            "configured": True,
            "repo": "acme/web",
            "branch": ref or "main",
            "truncated": False,
            "files": [{"path": "src/app.py", "size": 120, "sha": "sha1"}],
        },
    )
    monkeypatch.setattr(
        main,
        "github_read_file",
        lambda path, ref=None: {
            "configured": True,
            "repo": "acme/web",
            "path": path,
            "ref": ref or "main",
            "sha": "sha1",
            "content": "print('hello')\n",
        },
    )

    async def fake_commit(path, content, message, branch=None, sha=None):
        return {
            "success": True,
            "path": path,
            "branch": branch or "main",
            "commit_sha": "c999",
            "sha": "sha2",
            "commit_url": f"https://github.com/acme/web/blob/{branch or 'main'}/{path}",
        }

    async def fake_pr(incident_id, title, description, file_changes, branch_name=None, base_branch=None):
        return {
            "success": True,
            "pr_number": 42,
            "pr_url": "https://github.com/acme/web/pull/42",
            "branch": branch_name or "seesaw-studio-fix",
        }

    monkeypatch.setattr(main, "github_commit_file", fake_commit)
    monkeypatch.setattr(main, "github_create_fix_pr", fake_pr)
    monkeypatch.setattr(
        main,
        "assist_code_edit",
        lambda path, content, instruction: {
            "path": path,
            "explanation": "Added structured logging instead of print",
            "updated_content": "import logging\nlogging.info('hello')\n",
            "model_used": "test-ai",
        },
    )

    client = TestClient(main.app)
    br_body = client.get("/code/branches", headers=_auth_headers()).json()
    assert br_body["ok"] is True
    assert br_body["default_branch"] == "main"
    assert br_body["branches"][0]["name"] == "main"

    tree_body = client.get("/code/tree?ref=main", headers=_auth_headers()).json()
    assert tree_body["ok"] is True
    assert tree_body["files"][0]["path"] == "src/app.py"

    file_body = client.get("/code/file?path=src/app.py", headers=_auth_headers()).json()
    assert file_body["ok"] is True
    assert file_body["sha"] == "sha1"

    assist = client.post(
        "/code/assist",
        headers=_auth_headers(),
        json={"path": "src/app.py", "content": "print('hello')", "instruction": "Use logging"},
    )
    assert assist.status_code == 200
    assert assist.json()["ok"] is True
    assert "logging" in assist.json()["updated_content"]

    commit = client.post(
        "/code/commit",
        headers=_auth_headers(),
        json={
            "path": "src/app.py",
            "content": "import logging\n",
            "message": "Switch to logging",
            "branch": "main",
            "sha": "sha1",
            "mode": "commit",
        },
    )
    assert commit.status_code == 200
    assert commit.json()["ok"] is True
    assert commit.json()["commit_sha"] == "c999"
    assert commit.json()["content_sha"] == "sha2"

    pr = client.post(
        "/code/commit",
        headers=_auth_headers(),
        json={
            "path": "src/app.py",
            "content": "import logging\n",
            "message": "Switch to logging PR",
            "base_branch": "main",
            "mode": "pr",
        },
    )
    assert pr.status_code == 200
    assert pr.json()["pr_number"] == 42

    bad_mode = client.post(
        "/code/commit",
        headers=_auth_headers(),
        json={"path": "src/app.py", "content": "x=1", "mode": "invalid"},
    )
    assert bad_mode.status_code == 400


def test_database_studio_sqlite_crud_and_validation(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)

    client = TestClient(main.app)
    tables_res = client.get("/database/tables?source=primary", headers=_auth_headers())
    assert tables_res.status_code == 200
    tables_data = tables_res.json()
    assert tables_data["ok"] is True
    assert tables_data["backend"] == "sqlite"
    table_names = [t["name"] for t in tables_data["tables"]]
    assert "incidents" in table_names

    incidents_meta = [t for t in tables_data["tables"] if t["name"] == "incidents"][0]
    assert incidents_meta["columns"][0]["primary_key"] is True
    assert "nullable" in incidents_meta["columns"][0]

    insert_res = client.post(
        "/database/tables/incidents/rows",
        headers=_auth_headers(),
        json={
            "source": "primary",
            "row": {
                "id": "inc-studio-1",
                "service_name": "checkout-api",
                "incident_type": "availability_drop",
                "severity": "high",
                "status": "open",
                "description": "Studio insert test",
                "created_at": "2026-12-06T00:00:00+00:00",
            },
        },
    )
    assert insert_res.status_code == 200
    assert insert_res.json()["ok"] is True

    rows_res = client.get("/database/tables/incidents/rows?source=primary", headers=_auth_headers())
    assert rows_res.status_code == 200
    assert rows_res.json()["ok"] is True
    rows = rows_res.json()["rows"]
    assert any(r["id"] == "inc-studio-1" for r in rows)

    update_res = client.put(
        "/database/tables/incidents/rows",
        headers=_auth_headers(),
        json={
            "source": "primary",
            "pk_column": "id",
            "pk_value": "inc-studio-1",
            "changes": {"status": "resolved", "description": "Fixed via DB studio"},
        },
    )
    assert update_res.status_code == 200
    rows_after = client.get("/database/tables/incidents/rows?source=primary", headers=_auth_headers()).json()["rows"]
    matched = [r for r in rows_after if r["id"] == "inc-studio-1"][0]
    assert matched["status"] == "resolved"
    assert matched["description"] == "Fixed via DB studio"

    bad_table = client.post(
        "/database/tables/incidents;DROP TABLE metrics/rows",
        headers=_auth_headers(),
        json={"source": "primary", "row": {"id": "x"}},
    )
    assert bad_table.status_code == 400

    del_res = client.delete(
        "/database/tables/incidents/rows?pk_column=id&pk_value=inc-studio-1&source=primary",
        headers=_auth_headers(),
    )
    assert del_res.status_code == 200
    rows_final = client.get("/database/tables/incidents/rows?source=primary", headers=_auth_headers()).json()["rows"]
    assert not any(r["id"] == "inc-studio-1" for r in rows_final)


def test_database_target_supabase_config_masks_key(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)
    client = TestClient(main.app)

    res = client.put(
        "/database/target-config",
        headers=_auth_headers(),
        json={
            "url": "https://myapp.supabase.co",
            "service_key": "sb_secret_supersecret9876",
        },
    )
    assert res.status_code == 200
    sb = res.json()["supabase"]
    assert sb["target_configured"] is True
    assert sb["target_url"] == "https://myapp.supabase.co"
    assert "supersecret" not in str(sb)
    assert sb["target_key_hint"].endswith("9876")


def test_hosting_routes_overview_deploys_and_env_crud(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)

    monkeypatch.setattr(
        main,
        "get_render_service_status",
        lambda: {
            "configured": True,
            "service": {
                "id": "srv-1",
                "name": "api",
                "suspended": "not_suspended",
                "type": "web_service",
                "serviceDetails": {"url": "https://api.onrender.com"},
            },
        },
    )
    monkeypatch.setattr(
        main,
        "get_render_deploys",
        lambda limit=15: {
            "configured": True,
            "deploys": [{"deploy": {"id": "dep-1", "status": "live", "commit": {"id": "c1", "message": "init"}}}],
        },
    )
    monkeypatch.setattr(
        main,
        "get_render_env_vars",
        lambda: {"configured": True, "env_vars": [{"key": "PORT", "value": "8000"}]},
    )
    monkeypatch.setattr(
        main,
        "get_vercel_deployments",
        lambda limit=15: {
            "configured": True,
            "project_id": "prj-1",
            "deployments": [{"uid": "dpl-1", "state": "READY", "target": "production", "meta": {"githubCommitMessage": "ship"}}],
        },
    )
    monkeypatch.setattr(
        main,
        "get_vercel_env_vars",
        lambda: {
            "configured": True,
            "env_vars": [{"id": "env-1", "key": "VITE_API_URL", "value": "https://api.example.com", "type": "plain", "target": ["production"], "decrypted": True}],
        },
    )

    async def fake_ok(**kwargs):
        return {"success": True, **kwargs}

    async def fake_render_env(key, value, redeploy=True):
        return {"success": True, "key": key, "redeploy": {"ok": redeploy}}

    async def fake_render_del(key):
        return {"success": True, "deleted": key}

    async def fake_vercel_env(key, value, target=None, env_type="encrypted", redeploy=True):
        return {"success": True, "key": key, "target": target, "env_type": env_type}

    async def fake_vercel_del(env_id):
        return {"success": True, "deleted_id": env_id}

    monkeypatch.setattr(main, "restart_render_service", lambda: fake_ok(message="restarted"))
    monkeypatch.setattr(main, "redeploy_render_service", lambda clear_cache=False: fake_ok(clear_cache=clear_cache))
    monkeypatch.setattr(main, "rollback_render_service", lambda deploy_id=None: fake_ok(deploy_id=deploy_id))
    monkeypatch.setattr(main, "update_render_env_var", fake_render_env)
    monkeypatch.setattr(main, "delete_render_env_var", fake_render_del)
    monkeypatch.setattr(main, "redeploy_vercel_project", lambda deployment_id=None: fake_ok(deployment_id=deployment_id))
    monkeypatch.setattr(main, "rollback_vercel_deployment", lambda deployment_id=None: fake_ok(deployment_id=deployment_id))
    monkeypatch.setattr(main, "update_vercel_env_var", fake_vercel_env)
    monkeypatch.setattr(main, "delete_vercel_env_var", fake_vercel_del)

    client = TestClient(main.app)
    ov = client.get("/hosting/overview", headers=_auth_headers())
    assert ov.status_code == 200
    body = ov.json()
    assert body["render"]["status"]["ok"] is True
    assert body["render"]["status"]["service_id"] == "srv-1"
    assert body["render"]["status"]["name"] == "api"
    assert body["render"]["status"]["url"] == "https://api.onrender.com"
    assert body["render"]["deploys"]["deploys"][0]["id"] == "dep-1"
    assert body["render"]["deploys"]["deploys"][0]["commit_message"] == "init"
    assert body["vercel"]["deployments"]["deployments"][0]["uid"] == "dpl-1"
    assert body["vercel"]["deployments"]["deployments"][0]["commit_message"] == "ship"

    assert client.post("/hosting/render/restart", headers=_auth_headers()).status_code == 200
    assert client.post("/hosting/render/redeploy", headers=_auth_headers(), json={"clear_cache": True}).json()["clear_cache"] is True
    assert client.post("/hosting/render/rollback", headers=_auth_headers(), json={"deploy_id": "dep-1"}).json()["deploy_id"] == "dep-1"
    assert client.put("/hosting/render/env", headers=_auth_headers(), json={"key": "LOG_LEVEL", "value": "debug", "redeploy": False}).status_code == 200
    assert client.delete("/hosting/render/env/LOG_LEVEL", headers=_auth_headers()).status_code == 200

    assert client.post("/hosting/vercel/redeploy", headers=_auth_headers(), json={"deployment_id": "dpl-1"}).status_code == 200
    assert client.post("/hosting/vercel/rollback", headers=_auth_headers(), json={"deploy_id": "dpl-1"}).status_code == 200
    assert client.put(
        "/hosting/vercel/env",
        headers=_auth_headers(),
        json={"key": "NEXT_PUBLIC_APP", "value": "seesaw", "target": ["production"], "env_type": "plain", "redeploy": True},
    ).status_code == 200
    assert client.delete("/hosting/vercel/env/env-1", headers=_auth_headers()).status_code == 200


def test_target_supabase_auto_discovers_project_from_sbp_token(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)
    supabase_studio._MGMT_CACHE.clear()
    config_store.update_integrations({"supabase_access_token": "sbp_test_token_1234"})

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url == "https://api.supabase.com/v1/projects":
            return httpx.Response(200, json=[{"id": "projref123", "name": "dont_trust", "region": "ap-southeast-2"}])
        if url == "https://api.supabase.com/v1/projects/projref123/api-keys":
            return httpx.Response(200, json=[{"name": "anon", "api_key": "anon1"}, {"name": "service_role", "api_key": "srv_role_secret"}])
        if url == "https://projref123.supabase.co/rest/v1/":
            return httpx.Response(
                200,
                json={
                    "definitions": {
                        "movies": {
                            "properties": {
                                "id": {"type": "integer", "description": "Note:\nThis is a Primary Key.<pk/>"},
                                "title": {"type": "string"},
                            },
                            "required": ["id", "title"],
                        }
                    }
                },
            )
        return httpx.Response(404, json={})

    orig_get = httpx.get
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        supabase_studio.httpx,
        "get",
        lambda url, **kw: httpx.Client(transport=transport).get(url, **kw),
    )
    _ = orig_get

    client = TestClient(main.app)
    res = client.get("/database/tables?source=target", headers=_auth_headers())
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["project_ref"] == "projref123"
    assert body["project_name"] == "dont_trust"
    assert body["target_url"] == "https://projref123.supabase.co"
    assert body["tables"][0]["name"] == "movies"


def test_vercel_client_flags_misplaced_render_service_id(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)
    config_store.update_integrations({
        "vercel_token": "srv-dca4mr97lnhs73abib9g",
        "vercel_project_id": "prj_123",
    })
    res = vercel_client.get_vercel_deployments()
    assert res["configured"] is True
    assert "Render" in res["error"]
    assert "vercel.com/account/tokens" in res["error"]


def test_error_logs_summarization_and_short_long_classification(monkeypatch, tmp_path):
    from agent import log_summarizer, orchestrator

    _isolate_stores(monkeypatch, tmp_path)
    monkeypatch.setenv("ADAPTION_API_KEY", "")
    monkeypatch.setattr(
        log_summarizer,
        "get_recent_logs",
        lambda limit=100, service_name=None: {
            "count": 4,
            "items": [
                {"method": "POST", "endpoint": "/bookings", "status": 500, "latency_ms": 1450.2, "error": "DB deadlock", "ts": "2026-12-06T01:00:00Z"},
                {"method": "POST", "endpoint": "/bookings", "status": 500, "latency_ms": 1310.0, "error": "DB deadlock", "ts": "2026-12-06T01:01:00Z"},
                {"method": "GET", "endpoint": "/movies/999", "status": 404, "latency_ms": 95.0, "error": None, "ts": "2026-12-06T01:02:00Z"},
                {"method": "GET", "endpoint": "/health", "status": 200, "latency_ms": 360.0, "error": None, "ts": "2026-12-06T01:03:00Z"},
            ],
        },
    )

    client = TestClient(main.app)
    assert client.get("/health").json()["status"] == "ok"

    res = client.post("/logs/summarize", headers=_auth_headers(), json={"limit": 50})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["total_logs"] == 4
    assert body["error_count"] == 3
    assert body["slow_count"] == 2
    assert body["status_breakdown"]["5xx"] == 2
    assert body["status_breakdown"]["4xx"] == 1
    assert body["affected_endpoints"][0]["endpoint"] == "/bookings"
    assert len(body["healing_suggestions"]["short_term"]) >= 1
    assert len(body["healing_suggestions"]["long_term"]) >= 1

    # Also verify orchestrator normalizes legacy reports into short_term & long_term
    norm = orchestrator.normalize_investigation_report({
        "summary": "Latency spike",
        "root_cause": "Chaos drift active",
        "recommended_action": {"action": "render_restart", "reason": "Clear state", "risk": "low", "requires_approval": True},
    })
    assert len(norm["healing_suggestions"]["short_term"]) >= 1
    assert norm["healing_suggestions"]["short_term"][0]["action"] == "render_restart"
    assert len(norm["healing_suggestions"]["long_term"]) >= 1


def test_cors_allows_vercel_frontend_origin():
    client = TestClient(main.app)
    res = client.get("/health", headers={"Origin": "https://seesaw-ui.vercel.app"})
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == "https://seesaw-ui.vercel.app"


def test_target_supabase_rows_falls_back_to_management_sql_on_403(monkeypatch, tmp_path):
    _isolate_stores(monkeypatch, tmp_path)
    config_store.update_integrations({
        "supabase_access_token": "sbp_mgmt_token_1234",
        "target_supabase_url": "https://projref123.supabase.co",
        "target_supabase_service_key": "srv_role_key_1234",
    })

    def handler(request: httpx.Request):
        url = str(request.url)
        if url == "https://projref123.supabase.co/rest/v1/":
            return httpx.Response(
                200,
                json={
                    "definitions": {
                        "movies": {
                            "properties": {
                                "id": {"type": "integer", "description": "Note:\nThis is a Primary Key.<pk/>"},
                                "title": {"type": "string"},
                            },
                            "required": ["id", "title"],
                        }
                    }
                },
            )
        if url.startswith("https://projref123.supabase.co/rest/v1/movies"):
            return httpx.Response(
                403,
                json={"code": "42501", "message": "permission denied for table movies"},
            )
        if url == "https://api.supabase.com/v1/projects/projref123/database/query":
            return httpx.Response(
                201,
                json=[{"total": 2, "rows": [{"id": 1, "title": "Leo"}, {"id": 2, "title": "Vikram"}]}],
            )
        return httpx.Response(404, json={})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        supabase_studio.httpx,
        "get",
        lambda url, **kw: httpx.Client(transport=transport).get(url, **kw),
    )
    monkeypatch.setattr(
        supabase_studio.httpx,
        "post",
        lambda url, **kw: httpx.Client(transport=transport).post(url, **kw),
    )

    client = TestClient(main.app)
    res = client.get("/database/tables/movies/rows?source=target&project_ref=projref123", headers=_auth_headers())
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["total"] == 2
    assert body["primary_key"] == "id"
    assert [r["title"] for r in body["rows"]] == ["Leo", "Vikram"]
