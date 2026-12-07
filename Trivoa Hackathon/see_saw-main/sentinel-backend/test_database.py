import database


def test_sqlite_store_persists_metrics_incidents_and_investigations(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    database._initialize_sqlite()
    service_name = "live-target"

    database.save_metrics({
        "cpu_percent": 12.5,
        "memory_mb": 40,
        "p95_latency_ms": 100,
        "monitoring_latency_ms": 2,
        "is_healthy": True,
        "collected_at": "2026-01-01T00:00:00+00:00",
    }, service_name)
    incident = database.save_incident({
        "incident_type": "performance_degradation",
        "severity": "high",
        "description": "High CPU usage",
    }, service_name)
    database.save_investigation(incident["id"], {
        "summary": "CPU load increased",
        "recommended_action": {"action": "monitor"},
    })

    metrics = database.get_recent_metrics(5)
    assert len(metrics) == 1
    assert metrics[0]["service_name"] == service_name
    assert database.get_open_incident(service_name)["id"] == incident["id"]
    investigations = database.get_incident_investigations(incident["id"])
    assert investigations[0]["report"]["summary"] == "CPU load increased"

    database.resolve_incident(incident["id"])

    assert database.get_open_incident(service_name) is None
    assert database.get_incident(incident["id"])["status"] == "resolved"


def test_normalize_supabase_url_strips_rest_suffix():
    assert (
        database._normalize_supabase_url("https://example.supabase.co/rest/v1/")
        == "https://example.supabase.co"
    )
    assert (
        database._normalize_supabase_url("https://example.supabase.co")
        == "https://example.supabase.co"
    )


def test_update_investigation_persists_recovery_state(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    database._initialize_sqlite()

    saved = database.save_investigation("inc-1", {
        "summary": "CPU spike",
        "recommended_action": {"action": "restart_service"},
    })
    inv_id = saved[0]["id"]
    database.update_investigation(inv_id, {
        "summary": "CPU spike",
        "recommended_action": {"action": "restart_service"},
        "recovery_execution": {"success": True, "action": "restart_service"},
    })

    loaded = database.get_investigation(inv_id)
    assert loaded["report"]["recovery_execution"]["success"] is True


def test_app_config_persists_in_sqlite_after_ephemeral_json_loss(monkeypatch, tmp_path):
    import config_store

    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    database._initialize_sqlite()

    saved_targets = config_store.save_unified_connections(
        render_url="https://api.example.onrender.com",
        vercel_url="https://web.example.vercel.app",
        integration_updates={"github_repo": "acme/see-saw", "github_token": "ghp_test_token_1234"},
    )
    assert len(saved_targets) == 2

    # Simulate ephemeral container restart wiping local sentinel_config.json
    (tmp_path / "sentinel_config.json").unlink()
    config_store._cached_state = None

    targets = config_store.get_targets()
    assert len(targets) == 2
    assert {t["target_type"] for t in targets} == {"api", "web"}
    secrets = config_store.get_integration_secrets()
    assert secrets["github_repo"] == "acme/see-saw"
    assert secrets["github_token"] == "ghp_test_token_1234"
    assert config_store.is_setup_completed() is True


def test_legacy_json_config_auto_migrates_to_database(monkeypatch, tmp_path):
    import json
    import config_store

    monkeypatch.setattr(database, "supabase", None)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    cfg_path = tmp_path / "sentinel_config.json"
    monkeypatch.setattr(config_store, "CONFIG_PATH", cfg_path)
    database._initialize_sqlite()

    legacy_payload = {
        "setup_completed": True,
        "targets": [{"id": "api-1", "service_name": "api-1", "url": "https://api-1.onrender.com", "target_type": "api"}],
        "thresholds": {"cpu_warning": 75.0, "cpu_critical": 92.0, "latency_warning_ms": 800.0, "latency_critical_ms": 2200.0},
        "healing_policy": {"auto_heal_enabled": False, "cooldown_seconds": 90, "action_modes": {"restart_service": "approval"}},
        "integrations": {"render_service_id": "srv-legacy-1"},
        "mcp_servers": [],
    }
    cfg_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
    config_store._cached_state = None

    # Reading once should migrate into sentinel_config DB table
    loaded = config_store.get_targets()
    assert loaded[0]["service_name"] == "api-1"

    db_row = database.get_app_config("sentinel_config")
    assert db_row is not None
    assert db_row["integrations"]["render_service_id"] == "srv-legacy-1"


def test_supabase_query_retries_transient_transport_errors(monkeypatch):
    class FakeResult:
        def __init__(self, data):
            self.data = data

    class FlakyTable:
        def __init__(self):
            self.calls = 0

        def select(self, *_args):
            return self

        def eq(self, *_args):
            return self

        def limit(self, *_args):
            return self

        def execute(self):
            self.calls += 1
            if self.calls == 1:
                raise ConnectionResetError("Server disconnected")
            return FakeResult([{"config_json": {"ok": True}}])

    table_proxy = FlakyTable()

    class FakeSupabase:
        def table(self, _name):
            return table_proxy

    monkeypatch.setattr(database, "supabase", FakeSupabase())
    monkeypatch.setattr(database, "_real_supabase_client", None)

    loaded = database.get_app_config("sentinel_config")
    assert loaded == {"ok": True}
    assert table_proxy.calls == 2


def test_supabase_compat_mode_persists_config_and_hides_system_row(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "sentinel-test.db")
    stored_incidents: list[dict] = []

    class FakeResult:
        def __init__(self, data):
            self.data = data

    class CompatTable:
        def __init__(self, name):
            self.name = name
            self._filters: list[tuple[str, str, object]] = []
            self._upsert_row = None

        def select(self, *_args):
            return self

        def eq(self, col, val):
            self._filters.append(("eq", col, val))
            return self

        def neq(self, col, val):
            self._filters.append(("neq", col, val))
            return self

        def order(self, *_args, **_kwargs):
            return self

        def limit(self, *_args):
            return self

        def upsert(self, row, on_conflict=None):
            self._upsert_row = row
            return self

        def execute(self):
            if self.name == "sentinel_config":
                raise RuntimeError("Could not find the table 'public.sentinel_config' in the schema cache (PGRST205)")
            if self.name == "incidents":
                if self._upsert_row is not None:
                    row = dict(self._upsert_row)
                    stored_incidents[:] = [r for r in stored_incidents if r["id"] != row["id"]]
                    stored_incidents.append(row)
                    return FakeResult([row])
                rows = list(stored_incidents)
                for op, col, val in self._filters:
                    if op == "eq":
                        rows = [r for r in rows if r.get(col) == val]
                    elif op == "neq":
                        rows = [r for r in rows if r.get(col) != val]
                return FakeResult(rows)
            return FakeResult([])

    class FakeSupabase:
        def table(self, name):
            return CompatTable(name)

    monkeypatch.setattr(database, "supabase", FakeSupabase())
    monkeypatch.setattr(database, "_real_supabase_client", None)

    assert database.save_app_config({"setup_completed": True, "targets": [{"id": "api-1"}]}, "sentinel_config") is True
    loaded = database.get_app_config("sentinel_config")
    assert loaded == {"setup_completed": True, "targets": [{"id": "api-1"}]}
    assert database.get_config_storage_status()["config_storage_backend"] == "supabase"
    # System config row must stay hidden from regular incidents queries
    stored_incidents.append({"id": "real-inc", "service_name": "api-1", "status": "open"})
    recent = database.get_recent_incidents(50)
    assert [row["id"] for row in recent] == ["real-inc"]
