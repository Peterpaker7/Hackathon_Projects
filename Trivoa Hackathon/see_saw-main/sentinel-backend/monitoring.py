import os
import re
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

# Load root and backend .env files
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(Path(__file__).resolve().parent / ".env")

TARGET_URL = os.getenv("TARGET_URL", "").rstrip("/")

# Previous CPU and histogram readings per target key, used to calculate live interval deltas
_cpu_state: dict[str, tuple[float, float]] = {}
_bucket_state: dict[str, dict[float, float]] = {}


def parse_prometheus_metrics(metrics_text: str, target_key: str = "default"):
    """Extract required values from Prometheus text exposition."""

    memory_bytes = None
    cpu_seconds = None
    buckets = {}

    for line in metrics_text.splitlines():
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        parts = line.split()

        if len(parts) < 2:
            continue

        metric_name = parts[0]
        metric_base = metric_name.split("{", 1)[0]

        try:
            value = float(parts[1])
        except ValueError:
            continue

        if metric_base == "process_resident_memory_bytes":
            memory_bytes = (memory_bytes or 0.0) + value

        elif metric_base == "process_cpu_seconds_total":
            cpu_seconds = (cpu_seconds or 0.0) + value

        elif metric_base == "http_request_duration_seconds_bucket":
            match = re.search(r'le="([^"]+)"', metric_name)

            if match:
                le = match.group(1)

                if le == "+Inf":
                    bucket_key = float("inf")
                else:
                    bucket_key = float(le)

                buckets[bucket_key] = buckets.get(bucket_key, 0) + value

    memory_mb = (
        round(memory_bytes / (1024 * 1024), 2)
        if memory_bytes is not None else None
    )

    now = time.monotonic()
    cpu_percent = None

    if cpu_seconds is not None:
        previous = _cpu_state.get(target_key)
        if previous is not None:
            prev_cpu, prev_time = previous
            elapsed = now - prev_time
            cpu_delta = cpu_seconds - prev_cpu

            if elapsed > 0 and cpu_delta >= 0:
                cpu_percent = round((cpu_delta / elapsed) * 100, 2)

        _cpu_state[target_key] = (cpu_seconds, now)

    p95_latency_ms = None
    if float("inf") in buckets:
        previous_buckets = _bucket_state.get(target_key)
        if (
            previous_buckets is not None
            and buckets[float("inf")] > previous_buckets.get(float("inf"), 0.0)
        ):
            delta_buckets = {
                bound: max(0.0, count - previous_buckets.get(bound, 0.0))
                for bound, count in buckets.items()
            }
            p95_latency_ms = calculate_histogram_quantile(delta_buckets, 0.95)
        _bucket_state[target_key] = dict(buckets)

    if p95_latency_ms is None:
        p95_latency_ms = calculate_histogram_quantile(buckets, 0.95)

    return {
        "cpu_percent": cpu_percent,
        "memory_mb": memory_mb,
        "p95_latency_ms": p95_latency_ms,
    }


def calculate_histogram_quantile(buckets, quantile=0.95):
    """Approximate a percentile using cumulative histogram buckets."""

    if float("inf") not in buckets:
        return None

    ordered = sorted(buckets.items(), key=lambda item: item[0])
    total_count = buckets[float("inf")]

    if total_count <= 0:
        return None

    target_count = quantile * total_count
    previous_bound = 0.0
    previous_count = 0.0

    for upper_bound, cumulative_count in ordered:
        if cumulative_count >= target_count:
            if upper_bound == float("inf"):
                return round(previous_bound * 1000, 2)

            bucket_count = cumulative_count - previous_count

            if bucket_count <= 0:
                return round(upper_bound * 1000, 2)

            fraction = (target_count - previous_count) / bucket_count
            estimate = previous_bound + ((upper_bound - previous_bound) * fraction)
            return round(estimate * 1000, 2)

        previous_bound = upper_bound
        previous_count = cumulative_count

    return None


async def collect_metrics(target_url: str | None = None, target_type: str = "api"):
    """Collect health and metrics from a configured target application."""

    start = time.perf_counter()
    resolved_url = (TARGET_URL if target_url is None else target_url).strip().rstrip("/")
    if not resolved_url:
        return {
            "cpu_percent": None,
            "memory_mb": None,
            "p95_latency_ms": None,
            "monitoring_latency_ms": round((time.perf_counter() - start) * 1000, 2),
            "is_healthy": False,
            "target_type": target_type,
            "monitoring_error": "TARGET_URL is missing from environment",
        }

    try:
        if target_type == "web":
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                response = await client.get(resolved_url)
            monitoring_latency = round((time.perf_counter() - start) * 1000, 2)
            is_healthy = response.is_success
            result = {
                "cpu_percent": None,
                "memory_mb": None,
                "p95_latency_ms": None,
                "monitoring_latency_ms": monitoring_latency,
                "is_healthy": is_healthy,
                "http_status": response.status_code,
                "target_type": "web",
            }
            if not is_healthy:
                result["monitoring_error"] = f"Target returned HTTP {response.status_code}"
            return result

        async with httpx.AsyncClient(timeout=15) as client:
            health_response = await client.get(f"{resolved_url}/health")
            health_response.raise_for_status()

            health_data = health_response.json()
            if not isinstance(health_data, dict):
                raise ValueError("Target health response must be a JSON object.")

            is_healthy = health_data.get("status") == "healthy"

            metrics_response = await client.get(f"{resolved_url}/metrics")
            metrics_response.raise_for_status()

            parsed = parse_prometheus_metrics(
                metrics_response.text,
                target_key=resolved_url,
            )

            monitoring_latency = round((time.perf_counter() - start) * 1000, 2)

            result = {
                "cpu_percent": parsed["cpu_percent"],
                "memory_mb": parsed["memory_mb"],
                "p95_latency_ms": parsed["p95_latency_ms"],
                "monitoring_latency_ms": monitoring_latency,
                "is_healthy": is_healthy,
                "http_status": health_response.status_code,
                "target_type": "api",
            }
            if not is_healthy:
                result["monitoring_error"] = (
                    health_data.get("detail")
                    or f"Health check status was '{health_data.get('status')}'"
                )
            return result

    except (httpx.HTTPError, ValueError) as error:
        return {
            "cpu_percent": None,
            "memory_mb": None,
            "p95_latency_ms": None,
            "monitoring_latency_ms": round((time.perf_counter() - start) * 1000, 2),
            "is_healthy": False,
            "target_type": target_type,
            "monitoring_error": str(error),
        }


async def probe_target_health(target_url: str, target_type: str = "api") -> dict:
    """Check the current health of a single target URL asynchronously."""
    resolved_url = target_url.strip().rstrip("/")
    if not resolved_url:
        return {"is_healthy": False, "error": "Target URL is not configured"}

    try:
        if target_type == "web":
            async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
                response = await client.get(resolved_url)
            return {
                "http_status": response.status_code,
                "is_healthy": response.is_success,
                "response": f"HTTP {response.status_code} ({resolved_url})",
            }

        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{resolved_url}/health")
        try:
            health_data = response.json()
        except ValueError:
            health_data = {}
        app_healthy = (
            health_data.get("status") == "healthy"
            if isinstance(health_data, dict) and "status" in health_data
            else response.is_success
        )
        return {
            "http_status": response.status_code,
            "is_healthy": response.is_success and app_healthy,
            "response": response.text[:2000],
        }
    except httpx.HTTPError as error:
        return {"is_healthy": False, "error": str(error)}
