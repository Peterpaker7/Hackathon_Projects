import config_store
import detection
from detection import detect_incident


def test_normal_metrics_return_no_incident():
    result = detect_incident({
        "cpu_percent": 30,
        "memory_mb": 250,
        "p95_latency_ms": 200,
        "is_healthy": True,
    })
    assert result is None


def test_high_and_critical_cpu_detection():
    high = detect_incident({
        "cpu_percent": 90,
        "memory_mb": 400,
        "p95_latency_ms": 300,
        "is_healthy": True,
    })
    assert high["incident_type"] == "performance_degradation"
    assert high["severity"] == "high"

    critical = detect_incident({
        "cpu_percent": 97,
        "memory_mb": 400,
        "p95_latency_ms": 300,
        "is_healthy": True,
    })
    assert critical["incident_type"] == "performance_degradation"
    assert critical["severity"] == "critical"


def test_critical_latency_detection():
    result = detect_incident({
        "cpu_percent": 40,
        "memory_mb": 300,
        "p95_latency_ms": 3500,
        "is_healthy": True,
    })
    assert result["incident_type"] == "performance_degradation"
    assert result["severity"] == "critical"


def test_unhealthy_target_triggers_critical_unreachable_incident():
    result = detect_incident({
        "cpu_percent": None,
        "memory_mb": None,
        "p95_latency_ms": None,
        "is_healthy": False,
    })
    assert result["incident_type"] == "application_unreachable"
    assert result["severity"] == "critical"


def test_web_target_uses_monitoring_latency_for_thresholds():
    result = detect_incident({
        "cpu_percent": None,
        "memory_mb": None,
        "p95_latency_ms": None,
        "monitoring_latency_ms": 1500,
        "target_type": "web",
        "is_healthy": True,
    })
    assert result["incident_type"] == "performance_degradation"
    assert result["severity"] == "high"


def test_set_thresholds_updates_detection_dynamically(monkeypatch, tmp_path):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "sentinel_config.json")
    monkeypatch.setattr(detection, "CPU_WARNING", detection.CPU_WARNING)
    monkeypatch.setattr(detection, "CPU_CRITICAL", detection.CPU_CRITICAL)
    monkeypatch.setattr(detection, "LATENCY_WARNING", detection.LATENCY_WARNING)
    monkeypatch.setattr(detection, "LATENCY_CRITICAL", detection.LATENCY_CRITICAL)

    detection.set_thresholds(
        cpu_warning=60,
        cpu_critical=80,
        latency_warning_ms=500,
        latency_critical_ms=1200,
    )

    result = detect_incident({
        "cpu_percent": 65,
        "memory_mb": 100,
        "p95_latency_ms": 200,
        "is_healthy": True,
    })
    assert result["severity"] == "high"
