import agent.tools as tools


def test_target_health_respects_unhealthy_application_status(monkeypatch):
    class UnhealthyResponse:
        status_code = 200
        is_success = True
        text = '{"status":"unhealthy"}'

        @staticmethod
        def json():
            return {"status": "unhealthy"}

    monkeypatch.setattr(tools, "TARGET_URL", "http://demo-target")
    monkeypatch.setattr(tools.httpx, "get", lambda *args, **kwargs: UnhealthyResponse())

    result = tools.check_target_health()

    assert result["http_status"] == 200
    assert result["is_healthy"] is False
