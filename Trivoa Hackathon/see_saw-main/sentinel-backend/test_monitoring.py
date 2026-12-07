import asyncio
import monitoring
from monitoring import collect_metrics, parse_prometheus_metrics


def test_missing_target_is_reported_without_raising(monkeypatch):
    monkeypatch.setattr(monitoring, "TARGET_URL", "")

    metrics = asyncio.run(collect_metrics())

    assert metrics["is_healthy"] is False
    assert metrics["monitoring_error"] == "TARGET_URL is missing from environment"
    assert metrics["cpu_percent"] is None


def test_parse_prometheus_metrics_supports_labeled_series():
    sample = """
# HELP process_resident_memory_bytes Resident memory size in bytes.
process_resident_memory_bytes{service="api"} 104857600
process_cpu_seconds_total{service="api"} 10.0
http_request_duration_seconds_bucket{endpoint="/health",le="0.1"} 9
http_request_duration_seconds_bucket{endpoint="/health",le="0.5"} 10
http_request_duration_seconds_bucket{endpoint="/health",le="+Inf"} 10
"""
    parsed = parse_prometheus_metrics(sample)

    assert parsed["memory_mb"] == 100.0
    assert parsed["p95_latency_ms"] == 300.0


def test_parse_prometheus_metrics_uses_window_delta_for_p95():
    first = """
http_request_duration_seconds_bucket{endpoint="/health",le="0.1"} 1000
http_request_duration_seconds_bucket{endpoint="/health",le="0.5"} 1000
http_request_duration_seconds_bucket{endpoint="/health",le="1.0"} 1000
http_request_duration_seconds_bucket{endpoint="/health",le="+Inf"} 1000
"""
    second = """
http_request_duration_seconds_bucket{endpoint="/health",le="0.1"} 1000
http_request_duration_seconds_bucket{endpoint="/health",le="0.5"} 1000
http_request_duration_seconds_bucket{endpoint="/health",le="1.0"} 1010
http_request_duration_seconds_bucket{endpoint="/health",le="+Inf"} 1010
"""
    parse_prometheus_metrics(first, target_key="window-delta-test")
    parsed_second = parse_prometheus_metrics(second, target_key="window-delta-test")
    assert parsed_second["p95_latency_ms"] == 975.0


def test_collect_web_metrics_handles_html_frontend(monkeypatch):
    class FakeResponse:
        status_code = 200
        is_success = True

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return FakeResponse()

    monkeypatch.setattr(monitoring.httpx, "AsyncClient", FakeAsyncClient)

    metrics = asyncio.run(collect_metrics("https://dont-trust.vercel.app", target_type="web"))

    assert metrics["is_healthy"] is True
    assert metrics["target_type"] == "web"
    assert metrics["http_status"] == 200
    assert metrics["monitoring_latency_ms"] is not None


async def main():
    print("Connecting to Target App...")

    for i in range(3):
        metrics = await collect_metrics()

        print(f"\nSample {i + 1}")
        for key, value in metrics.items():
            print(f"{key}: {value}")

        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
