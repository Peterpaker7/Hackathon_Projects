import asyncio

from fastapi.testclient import TestClient

from auth import create_access_token
import config_store
import database
import detection
import main


def _auth_headers() -> dict[str, str]:
    token, _ = create_access_token("admin")
    return {"Authorization": f"Bearer {token}"}


def test_detection_opens_deduplicates_and_resolves_incident(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    monkeypatch.setattr(main, "active_incident", None)
    database._initialize_sqlite()

    high_cpu = {
        "is_healthy": True,
        "cpu_percent": 91,
        "memory_mb": 40,
        "p95_latency_ms": 100,
    }
    healthy = {
        "is_healthy": True,
        "cpu_percent": 20,
        "memory_mb": 40,
        "p95_latency_ms": 100,
    }

    asyncio.run(main.sync_incident(high_cpu))
    incident_id = main.active_incident["id"]
    asyncio.run(main.sync_incident(high_cpu))

    assert len(database.get_recent_incidents(10)) == 1

    asyncio.run(main.sync_incident(healthy))

    assert database.get_incident(incident_id)["status"] == "resolved"


def test_human_approved_recovery_executes_verifies_and_audits(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    database._initialize_sqlite()

    incident = database.save_incident({
        "incident_type": "performance_degradation",
        "severity": "critical",
        "description": "Critical CPU usage: 97%",
    }, "orders-api")
    investigation = database.save_investigation(incident["id"], {
        "summary": "Runaway CPU loop",
        "recommended_action": {
            "action": "reduce_cpu_load",
            "reason": "Throttle worker pool",
            "risk": "medium",
            "requires_approval": True,
        },
        "model_used": "glm-5.2",
    })[0]

    async def fake_execute(action, incident_id, reason=None, service_name=None, report=None):
        assert action == "reduce_cpu_load"
        assert incident_id == incident["id"]
        assert service_name == "orders-api"
        return {"success": True, "action": action, "result": {"ok": True}}

    async def fake_verify(service_name=None, action=None, execution_result=None):
        assert service_name == "orders-api"
        return {"verified": True, "attempt": 1, "health": {"status": "healthy"}}

    async def fake_loop():
        await asyncio.sleep(60)

    monkeypatch.setattr(main, "monitoring_loop", fake_loop)
    monkeypatch.setattr(main, "execute_recovery", fake_execute)
    monkeypatch.setattr(main, "verify_recovery", fake_verify)

    with TestClient(main.app) as client:
        headers = _auth_headers()
        unapproved = client.post(f"/recovery/{investigation['id']}/approve", json={"approved": False}, headers=headers)
        assert unapproved.status_code == 400

        approved = client.post(f"/recovery/{investigation['id']}/approve", json={"approved": True}, headers=headers)
        assert approved.status_code == 200
        body = approved.json()
        assert body["execution_status"] == "executed"
        assert body["verification"]["verified"] is True

        duplicate = client.post(f"/recovery/{investigation['id']}/approve", json={"approved": True}, headers=headers)
        assert duplicate.status_code == 409

        recovery_list = client.get("/recovery", headers=headers).json()
        assert recovery_list[0]["execution_status"] == "executed"

        audit_events = client.get("/audit", headers=headers).json()
        inv_events = [e for e in audit_events if e["event_type"] == "investigation_completed"]
        rec_events = [e for e in audit_events if e["event_type"] == "recovery_executed"]
        assert inv_events[0]["service_name"] == "orders-api"
        assert len(rec_events) == 1


def test_settings_allows_editing_thresholds_and_render_vercel_targets(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    monkeypatch.setattr(detection, "CPU_WARNING", detection.CPU_WARNING)
    monkeypatch.setattr(detection, "CPU_CRITICAL", detection.CPU_CRITICAL)
    monkeypatch.setattr(detection, "LATENCY_WARNING", detection.LATENCY_WARNING)
    monkeypatch.setattr(detection, "LATENCY_CRITICAL", detection.LATENCY_CRITICAL)
    database._initialize_sqlite()

    async def fake_loop():
        await asyncio.sleep(60)

    async def fake_collect(target_url=None, target_type="api"):
        return {
            "cpu_percent": 15.0 if target_type == "api" else None,
            "memory_mb": 120.0 if target_type == "api" else None,
            "p95_latency_ms": 95.0 if target_type == "api" else None,
            "monitoring_latency_ms": 42.0,
            "is_healthy": True,
            "http_status": 200,
            "target_type": target_type,
        }

    async def fake_probe(target_url, target_type="api"):
        return {"http_status": 200, "is_healthy": True, "response": "ok"}

    monkeypatch.setattr(main, "monitoring_loop", fake_loop)
    monkeypatch.setattr(main, "collect_metrics", fake_collect)
    monkeypatch.setattr(main, "probe_target_health", fake_probe)

    with TestClient(main.app) as client:
        headers = _auth_headers()
        bad = client.put("/settings/thresholds", json={
            "cpu_warning": 95,
            "cpu_critical": 85,
            "latency_warning_ms": 1000,
            "latency_critical_ms": 3000,
        }, headers=headers)
        assert bad.status_code == 400

        ok = client.put("/settings/thresholds", json={
            "cpu_warning": 70,
            "cpu_critical": 90,
            "latency_warning_ms": 600,
            "latency_critical_ms": 1500,
        }, headers=headers)
        assert ok.status_code == 200
        assert ok.json()["thresholds"] == {
            "cpu_warning": 70.0,
            "cpu_critical": 90.0,
            "latency_warning_ms": 600.0,
            "latency_critical_ms": 1500.0,
        }

        bad_url = client.post("/settings/targets", json={"url": "not-a-url"}, headers=headers)
        assert bad_url.status_code == 400

        add_render = client.post("/settings/targets", json={
            "url": "https://dont-trust-api.onrender.com",
            "service_name": "dont-trust-render",
            "target_type": "api",
        }, headers=headers)
        assert add_render.status_code == 200

        add_vercel = client.post("/settings/targets", json={
            "url": "https://dont-trust.vercel.app",
        }, headers=headers)
        assert add_vercel.status_code == 200
        targets = add_vercel.json()["targets"]
        vercel = next(item for item in targets if item["url"] == "https://dont-trust.vercel.app")
        assert vercel["target_type"] == "web"

        services = client.get("/services", headers=headers).json()
        assert any(item["url"] == "https://dont-trust.vercel.app" and item["target_type"] == "web" for item in services)

        deleted = client.delete(f"/settings/targets/{vercel['id']}", headers=headers)
        assert deleted.status_code == 200
        assert all(item["id"] != vercel["id"] for item in deleted.json()["targets"])
