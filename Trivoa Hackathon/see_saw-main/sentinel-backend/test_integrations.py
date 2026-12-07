import asyncio
import json

from fastapi.testclient import TestClient

from auth import create_access_token
import config_store
import database
import integrations.env_auditor as env_auditor
import integrations.github_client as github_client
import integrations.mcp_client as mcp_client
import integrations.render_client as render_client
import integrations.vercel_client as vercel_client
import main
from recovery.executor import execute_recovery


def test_render_restart_and_rollback(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    config_store.update_integrations({
        "render_api_key": "rnd_secret_1234",
        "render_service_id": "srv-test-1",
    })

    calls = []

    class FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code
            self.text = json.dumps(payload)

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            calls.append(("GET", url))
            return FakeResp([
                {"deploy": {"id": "dep-current", "status": "live"}},
                {"deploy": {"id": "dep-prev", "status": "deactivated"}},
            ])

        async def post(self, url, **kwargs):
            calls.append(("POST", url, kwargs.get("json")))
            return FakeResp({"status": "ok"})

    monkeypatch.setattr(render_client.httpx, "AsyncClient", FakeAsyncClient)

    restarted = asyncio.run(render_client.restart_render_service())
    assert restarted["success"] is True

    rolled = asyncio.run(render_client.rollback_render_service())
    assert rolled["success"] is True
    assert rolled["deploy_id"] == "dep-prev"


def test_vercel_redeploy_and_rollback(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    config_store.update_integrations({
        "vercel_token": "vrc_secret_1234",
        "vercel_project_id": "prj_test_1",
    })

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload
            self.text = json.dumps(payload)

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            return FakeResp({
                "deployments": [
                    {"uid": "dpl_new", "name": "dont-trust-web"},
                    {"uid": "dpl_prev", "name": "dont-trust-web"},
                ]
            })

        async def post(self, url, **kwargs):
            if "/v13/deployments" in url:
                return FakeResp({"id": "dpl_redeploy", "url": "dont-trust-web.vercel.app"})
            return FakeResp({"status": "rolled_back"})

    monkeypatch.setattr(vercel_client.httpx, "AsyncClient", FakeAsyncClient)

    redeployed = asyncio.run(vercel_client.redeploy_vercel_project())
    assert redeployed["success"] is True
    assert redeployed["deployment_id"] == "dpl_redeploy"

    rolled = asyncio.run(vercel_client.rollback_vercel_deployment())
    assert rolled["success"] is True
    assert rolled["deployment_id"] == "dpl_prev"


def test_github_create_fix_pr_creates_branch_commits_and_opens_pr(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    config_store.update_integrations({
        "github_token": "ghp_secret_1234",
        "github_repo": "owner/dont-trust",
        "github_base_branch": "main",
    })

    requests = []

    class FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            requests.append(("GET", url))
            if "/git/ref/heads/" in url:
                return FakeResp({"object": {"sha": "abc123"}})
            if "/contents/" in url:
                return FakeResp({"sha": "file-sha-1"})
            return FakeResp({})

        async def post(self, url, **kwargs):
            requests.append(("POST", url, kwargs.get("json")))
            if url.endswith("/pulls"):
                return FakeResp({"number": 42, "html_url": "https://github.com/owner/dont-trust/pull/42"})
            return FakeResp({"ref": "refs/heads/sentinel/fix"})

        async def put(self, url, **kwargs):
            requests.append(("PUT", url, kwargs.get("json")))
            return FakeResp({"commit": {"sha": "def456"}})

    monkeypatch.setattr(github_client.httpx, "AsyncClient", FakeAsyncClient)

    res = asyncio.run(github_client.github_create_fix_pr(
        incident_id="inc-99",
        title="Fix null pointer in handler",
        description="Guard missing booking payload",
        file_changes=[{"path": "app/routes.py", "content": "def ok():\n    return True\n"}],
    ))

    assert res["success"] is True
    assert res["pr_number"] == 42
    assert res["pr_url"] == "https://github.com/owner/dont-trust/pull/42"
    assert res["files_updated"] == ["app/routes.py"]


def test_settings_policy_integrations_and_mcp_endpoints(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    database._initialize_sqlite()

    async def fake_loop():
        await asyncio.sleep(60)

    monkeypatch.setattr(main, "monitoring_loop", fake_loop)

    class FakeHttpResp:
        def __init__(self, payload, headers=None):
            self._payload = payload
            self.headers = headers or {"content-type": "application/json"}
            self.text = json.dumps(payload)

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeSyncClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None, headers=None):
            if json["method"] == "initialize":
                return FakeHttpResp({"jsonrpc": "2.0", "id": 1, "result": {}})
            return FakeHttpResp({
                "jsonrpc": "2.0",
                "id": 2,
                "result": {"tools": [{"name": "get_service_logs", "description": "Read logs"}]},
            })

    monkeypatch.setattr(mcp_client.httpx, "Client", FakeSyncClient)

    with TestClient(main.app) as client:
        token, _ = create_access_token("admin")
        headers = {"Authorization": f"Bearer {token}"}
        pol = client.put("/settings/healing-policy", json={
            "auto_heal_enabled": True,
            "cooldown_seconds": 60,
            "action_modes": {"restart_service": "auto", "render_rollback": "approval"},
        }, headers=headers)
        assert pol.status_code == 200
        assert pol.json()["healing_policy"]["action_modes"]["restart_service"] == "auto"

        integ = client.put("/settings/integrations", json={
            "github_token": "ghp_super_secret_token_9999",
            "github_repo": "https://github.com/acme/dont-trust.git",
            "render_api_key": "rnd_secret_key_8888",
            "render_service_id": "srv-123",
        }, headers=headers)
        assert integ.status_code == 200
        data = integ.json()["integrations"]
        assert data["github"]["configured"] is True
        assert data["github"]["repo"] == "acme/dont-trust"
        assert "9999" in data["github"]["token_hint"]
        assert "ghp_super_secret" not in json.dumps(data)

        mcp_add = client.post("/settings/mcp-servers", json={
            "name": "render-mcp",
            "transport": "http",
            "url": "https://mcp.render.com/mcp",
            "auth_token": "tok_secret_1234",
            "auto_approve_tools": True,
        }, headers=headers)
        assert mcp_add.status_code == 200
        srv_id = mcp_add.json()["mcp_servers"][0]["id"]

        disc = client.post(f"/settings/mcp-servers/{srv_id}/discover", headers=headers)
        assert disc.status_code == 200
        assert disc.json()["tools"][0]["name"] == "get_service_logs"

        deleted = client.delete(f"/settings/mcp-servers/{srv_id}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json()["mcp_servers"] == []


def test_env_auditor_detects_render_vercel_mistakes_and_masks_secrets(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    config_store.add_or_update_target("https://dont-trust-api.onrender.com", target_type="api")
    config_store.update_integrations({
        "render_api_key": "rnd_secret_1234",
        "render_service_id": "srv-1",
        "vercel_token": "vcp_secret_1234",
        "vercel_project_id": "prj-1",
        "github_token": "ghp_secret_1234",
        "github_repo": "owner/repo",
    })

    monkeypatch.setattr(env_auditor, "get_render_env_vars", lambda: {
        "configured": True,
        "service_id": "srv-1",
        "env_vars": [
            {"key": "SUPABASE_URL", "value": "https://abc.supabase.co/rest/v1/"},
            {"key": "ADAPTION_API_KEY", "value": "pt_live_supersecret1234"},
            {"key": "EMPTY_KEY", "value": ""},
        ],
    })
    monkeypatch.setattr(env_auditor, "get_vercel_env_vars", lambda: {
        "configured": True,
        "project_id": "prj-1",
        "env_vars": [
            {
                "key": "VITE_API_BASE_URL",
                "value": "http://127.0.0.1:8000",
                "type": "plain",
                "target": ["preview"],
                "decrypted": True,
            },
            {
                "key": "VITE_SECRET_KEY",
                "value": "super_secret_token",
                "type": "plain",
                "target": ["production"],
                "decrypted": True,
            },
            {
                "key": "VITE_SENSITIVE_WRITE_ONLY",
                "value": "",
                "type": "sensitive",
                "target": ["production"],
                "decrypted": False,
            },
        ],
    })
    monkeypatch.setattr(
        env_auditor,
        "github_read_file",
        lambda path: (
            {"content": "TARGET_URL=https://example.com\nPORT=8000\n"}
            if path == ".env.example"
            else {"error": "404"}
        ),
    )

    result = env_auditor.audit_environment_variables()
    issues = [f["issue"] for f in result["findings"]]

    assert any("SUPABASE_URL includes '/rest/v1'" in msg for msg in issues)
    assert any("EMPTY_KEY" in msg and "empty value" in msg for msg in issues)
    assert any("VITE_API_BASE_URL" in msg and "localhost/127.0.0.1" in msg for msg in issues)
    assert any("VITE_API_BASE_URL" in msg and "not enabled for 'production'" in msg for msg in issues)
    assert any("VITE_SECRET_KEY" in msg and "exposes a secret-named value" in msg for msg in issues)
    assert any("TARGET_URL" in msg and "missing in Render" in msg for msg in issues)
    assert not any("PORT" in msg and "missing in Render" in msg for msg in issues)
    assert not any("VITE_SENSITIVE_WRITE_ONLY" in msg and "empty value" in msg for msg in issues)

    render_secret_preview = next(v for v in result["render"]["env_vars"] if v["key"] == "ADAPTION_API_KEY")
    assert "supersecret" not in render_secret_preview["value_preview"]
    assert "••••" in render_secret_preview["value_preview"]


def test_render_and_vercel_env_update_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    config_store.update_integrations({
        "render_api_key": "rnd_secret_1234",
        "render_service_id": "srv-1",
        "vercel_token": "vcp_secret_1234",
        "vercel_project_id": "prj-1",
    })

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload
            self.text = json.dumps(payload)

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def put(self, url, **kwargs):
            assert "/env-vars/SUPABASE_URL" in url
            return FakeResp({"key": "SUPABASE_URL"})

        async def post(self, url, **kwargs):
            assert "/v10/projects/prj-1/env" in url
            return FakeResp({"created": {"key": "VITE_API_BASE_URL"}})

    monkeypatch.setattr(render_client.httpx, "AsyncClient", FakeAsyncClient)
    monkeypatch.setattr(vercel_client.httpx, "AsyncClient", FakeAsyncClient)

    r_res = asyncio.run(execute_recovery(
        "render_update_env_var",
        "inc-1",
        report={"recommended_action": {"env_patch": {"key": "SUPABASE_URL", "value": "https://abc.supabase.co", "redeploy": False}}},
    ))
    assert r_res["success"] is True

    v_res = asyncio.run(execute_recovery(
        "vercel_update_env_var",
        "inc-2",
        report={"recommended_action": {"env_patch": {"key": "VITE_API_BASE_URL", "value": "https://dont-trust-api.onrender.com", "redeploy": False}}},
    ))
    assert v_res["success"] is True


def test_operator_login_and_unified_connections_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    monkeypatch.setenv("SENTINEL_ADMIN_USER", "opsadmin")
    monkeypatch.setenv("SENTINEL_ADMIN_PASSWORD", "topsecret123")
    database._initialize_sqlite()

    async def fake_loop():
        await asyncio.sleep(60)

    async def fake_collect(target_url=None, target_type="api"):
        return {
            "cpu_percent": 10.0 if target_type == "api" else None,
            "memory_mb": 90.0 if target_type == "api" else None,
            "p95_latency_ms": 50.0 if target_type == "api" else None,
            "monitoring_latency_ms": 25.0,
            "is_healthy": True,
            "http_status": 200,
            "target_type": target_type,
        }

    monkeypatch.setattr(main, "monitoring_loop", fake_loop)
    monkeypatch.setattr(main, "collect_metrics", fake_collect)

    with TestClient(main.app) as client:
        assert client.get("/settings").status_code == 401
        assert client.get("/status").status_code == 401

        info = client.get("/auth/info").json()
        assert info["using_default_credentials"] is False

        bad_login = client.post("/auth/login", json={"username": "opsadmin", "password": "wrong"})
        assert bad_login.status_code == 401

        login = client.post("/auth/login", json={"username": "opsadmin", "password": "topsecret123"})
        assert login.status_code == 200
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        me = client.get("/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["username"] == "opsadmin"

        saved = client.put("/settings/connections", json={
            "render_url": "https://dont-trust-api.onrender.com",
            "render_api_key": "rnd_secret_1234",
            "render_service_id": "srv-123",
            "vercel_url": "https://dont-trust.vercel.app",
            "vercel_token": "vcp_secret_5678",
            "vercel_project_id": "prj_123",
            "github_repo": "vasikaran46/Dont-Trust",
            "github_token": "ghp_secret_9999",
        }, headers=headers)
        assert saved.status_code == 200
        body = saved.json()
        assert body["setup_completed"] is True
        urls = {t["url"] for t in body["targets"]}
        assert urls == {"https://dont-trust-api.onrender.com", "https://dont-trust.vercel.app"}
        assert body["integrations"]["render"]["configured"] is True
        assert body["integrations"]["vercel"]["configured"] is True
        assert body["integrations"]["github"]["configured"] is True
