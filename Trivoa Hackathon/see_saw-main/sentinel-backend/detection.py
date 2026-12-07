from config_store import (
    get_thresholds as load_thresholds,
    update_thresholds as save_thresholds,
)

_initial = load_thresholds()
CPU_WARNING = _initial["cpu_warning"]
CPU_CRITICAL = _initial["cpu_critical"]
LATENCY_WARNING = _initial["latency_warning_ms"]
LATENCY_CRITICAL = _initial["latency_critical_ms"]


def get_thresholds() -> dict[str, float]:
    return {
        "cpu_warning": CPU_WARNING,
        "cpu_critical": CPU_CRITICAL,
        "latency_warning_ms": LATENCY_WARNING,
        "latency_critical_ms": LATENCY_CRITICAL,
    }


def set_thresholds(
    cpu_warning: float,
    cpu_critical: float,
    latency_warning_ms: float,
    latency_critical_ms: float,
) -> dict[str, float]:
    global CPU_WARNING, CPU_CRITICAL, LATENCY_WARNING, LATENCY_CRITICAL
    updated = save_thresholds(
        cpu_warning=cpu_warning,
        cpu_critical=cpu_critical,
        latency_warning_ms=latency_warning_ms,
        latency_critical_ms=latency_critical_ms,
    )
    CPU_WARNING = updated["cpu_warning"]
    CPU_CRITICAL = updated["cpu_critical"]
    LATENCY_WARNING = updated["latency_warning_ms"]
    LATENCY_CRITICAL = updated["latency_critical_ms"]
    return updated


def detect_incident(metrics: dict) -> dict | None:
    """
    Analyse application metrics.

    Returns an incident description if abnormal behaviour
    is detected. Otherwise, returns None.
    """

    problems = []
    severity = "low"

    # 1. Application health check
    if not metrics.get("is_healthy", False):
        return {
            "incident_type": "application_unreachable",
            "severity": "critical",
            "description": metrics.get("monitoring_error")
            or "Target application is unreachable or unhealthy.",
        }

    # 2. CPU analysis
    cpu = metrics.get("cpu_percent")

    if cpu is not None:
        if cpu >= CPU_CRITICAL:
            problems.append(f"Critical CPU usage: {cpu}%")
            severity = "critical"

        elif cpu >= CPU_WARNING:
            problems.append(f"High CPU usage: {cpu}%")
            severity = "high"

    # 3. Latency analysis (API P95 or Web probe latency)
    latency = metrics.get("p95_latency_ms")
    latency_label = "P95 latency"
    if latency is None and metrics.get("target_type") == "web":
        latency = metrics.get("monitoring_latency_ms")
        latency_label = "response latency"

    if latency is not None:
        if latency >= LATENCY_CRITICAL:
            problems.append(f"Critical {latency_label}: {latency} ms")
            severity = "critical"

        elif latency >= LATENCY_WARNING:
            problems.append(f"High {latency_label}: {latency} ms")

            if severity != "critical":
                severity = "high"

    # 4. Return incident if problems exist
    if not problems:
        return None

    return {
        "incident_type": "performance_degradation",
        "severity": severity,
        "description": "; ".join(problems),
    }
