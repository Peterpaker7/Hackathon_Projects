import json
import os
from collections import defaultdict

from agent.llm import chat_completion
from agent.orchestrator import _parse_report_json, normalize_healing_suggestions
from agent.tools import get_recent_logs
from config_store import get_primary_api_target

SLOW_THRESHOLD_MS = 1000.0


def _extract_log_entries(raw: dict) -> list[dict]:
    if not isinstance(raw, dict):
        return []
    for key in ("items", "requests", "events"):
        val = raw.get(key)
        if isinstance(val, list):
            return [item for item in val if isinstance(item, dict)]
    return []


def _is_error_entry(entry: dict) -> bool:
    if entry.get("error"):
        return True
    status = entry.get("status")
    if isinstance(status, (int, float)) and status >= 400:
        return True
    kind = str(entry.get("kind") or entry.get("event_type") or "").lower()
    return any(tok in kind for tok in ("error", "fail", "exception"))


def _aggregate_logs(entries: list[dict]) -> dict:
    status_breakdown = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0, "other": 0}
    endpoints: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"total": 0, "errors": 0, "slow": 0, "latencies": [], "sample_error": None}
    )
    error_entries: list[dict] = []
    slow_entries: list[dict] = []

    for entry in entries:
        status = entry.get("status")
        if isinstance(status, (int, float)):
            if 200 <= status < 300:
                status_breakdown["2xx"] += 1
            elif 300 <= status < 400:
                status_breakdown["3xx"] += 1
            elif 400 <= status < 500:
                status_breakdown["4xx"] += 1
            elif status >= 500:
                status_breakdown["5xx"] += 1
            else:
                status_breakdown["other"] += 1
        else:
            status_breakdown["other"] += 1

        method = str(entry.get("method") or "EVENT").upper()
        ep = str(entry.get("endpoint") or entry.get("kind") or entry.get("event_type") or "/unknown")
        bucket = endpoints[(method, ep)]
        bucket["total"] += 1

        latency = entry.get("latency_ms")
        is_slow = isinstance(latency, (int, float)) and latency >= SLOW_THRESHOLD_MS
        if isinstance(latency, (int, float)):
            bucket["latencies"].append(float(latency))

        is_err = _is_error_entry(entry)
        if is_err:
            bucket["errors"] += 1
            if not bucket["sample_error"]:
                bucket["sample_error"] = str(entry.get("error") or f"HTTP {status}" if status else "Request error")
            error_entries.append(entry)
        if is_slow:
            bucket["slow"] += 1
            slow_entries.append(entry)

    affected_endpoints = []
    for (method, ep), stats in endpoints.items():
        lats = stats["latencies"]
        avg_lat = round(sum(lats) / len(lats), 1) if lats else None
        max_lat = round(max(lats), 1) if lats else None
        affected_endpoints.append({
            "method": method,
            "endpoint": ep,
            "total_count": stats["total"],
            "error_count": stats["errors"],
            "slow_count": stats["slow"],
            "avg_latency_ms": avg_lat,
            "max_latency_ms": max_lat,
            "sample_error": stats["sample_error"],
        })

    affected_endpoints.sort(
        key=lambda x: (x["error_count"], x["slow_count"], x["max_latency_ms"] or 0.0),
        reverse=True,
    )

    return {
        "total_logs": len(entries),
        "error_count": len(error_entries),
        "slow_count": len(slow_entries),
        "status_breakdown": status_breakdown,
        "affected_endpoints": affected_endpoints[:12],
        "recent_errors": error_entries[:12],
        "slow_samples": slow_entries[:8],
    }


def _fallback_summary(agg: dict, service_name: str, note: str = "") -> dict:
    total = agg["total_logs"]
    errs = agg["error_count"]
    slow = agg["slow_count"]
    top_err_eps = [e for e in agg["affected_endpoints"] if e["error_count"] > 0]
    top_slow_eps = [e for e in agg["affected_endpoints"] if e["slow_count"] > 0]

    patterns = []
    if top_err_eps:
        for ep in top_err_eps[:4]:
            patterns.append({
                "pattern": ep["sample_error"] or f"Failing {ep['method']} {ep['endpoint']}",
                "count": ep["error_count"],
                "severity": "high" if agg["status_breakdown"]["5xx"] > 0 else "medium",
                "endpoints": [f"{ep['method']} {ep['endpoint']}"],
                "likely_cause": f"Repeated error responses on {ep['endpoint']} ({ep['error_count']} occurrences).",
            })
    if top_slow_eps:
        for ep in top_slow_eps[:3]:
            patterns.append({
                "pattern": f"High latency (>= {int(SLOW_THRESHOLD_MS)} ms) on {ep['endpoint']}",
                "count": ep["slow_count"],
                "severity": "medium",
                "endpoints": [f"{ep['method']} {ep['endpoint']}"],
                "likely_cause": f"Peak latency reached {ep['max_latency_ms']} ms (avg {ep['avg_latency_ms']} ms).",
            })

    if errs > 0:
        headline = f"{errs} error log event{'s' if errs != 1 else ''} detected across {total} recent logs"
        summary = (
            f"Inspected {total} logs from {service_name or 'target service'}. "
            f"Found {errs} failing requests ({agg['status_breakdown']['5xx']} 5xx, {agg['status_breakdown']['4xx']} 4xx) "
            f"and {slow} slow requests (>= {int(SLOW_THRESHOLD_MS)} ms)."
        )
        short_term = [
            {
                "title": "Stabilize Failing Endpoints",
                "action": "render_restart" if agg["status_breakdown"]["5xx"] > 0 else "target_reconcile",
                "description": f"Restart or reconcile the service and verify downstream dependencies after {errs} errors.",
                "impact": "Clears stuck worker state or transient connection errors immediately",
                "risk": "low",
            },
            {
                "title": "Verify Production Environment Variables",
                "action": "render_update_env_var",
                "description": "Run Env Audit and confirm database, webhook, and chaos/debug flags match production requirements.",
                "impact": "Fixes misconfiguration-driven HTTP errors without code changes",
                "risk": "low",
            },
        ]
        long_term = [
            {
                "title": "Add Defensive Error Handling & Retries via PR",
                "action": "github_create_pr",
                "description": "Fix unhandled exceptions on affected routes and add structured retry/circuit-breaker guards.",
                "impact": "Prevents recurring 4xx/5xx failures on production traffic",
                "risk": "low",
            },
        ]
    elif slow > 0:
        headline = f"0 errors, {slow} high-latency log event{'s' if slow != 1 else ''} across {total} logs"
        summary = (
            f"No HTTP 4xx/5xx errors in the latest {total} logs from {service_name or 'target service'}, "
            f"but {slow} request(s) exceeded {int(SLOW_THRESHOLD_MS)} ms."
        )
        short_term = [
            {
                "title": "Check Active Latency Flags or Restart Service",
                "action": "monitor",
                "description": "Inspect active env flags (e.g., latency/chaos toggles) and health dependency latencies.",
                "impact": "Quickly identifies external DB or synthetic latency contributors",
                "risk": "low",
            },
        ]
        long_term = [
            {
                "title": "Optimize Slow Route Queries & Pooling",
                "action": "github_create_pr",
                "description": "Scope expensive queries, reduce synchronous blocking, and tune connection pooling on slow endpoints.",
                "impact": "Lowers P95 baseline latency permanently",
                "risk": "low",
            },
        ]
    else:
        headline = f"Healthy stream: 0 errors across {total} recent logs"
        summary = f"All {total} recent log entries from {service_name or 'target service'} succeeded cleanly without errors or >=1s slow spikes."
        short_term = [
            {
                "title": "Continue Automated Monitoring",
                "action": "monitor",
                "description": "No immediate mitigation required; keep polling target endpoints and health checks.",
                "impact": "Maintains live visibility without unnecessary restarts",
                "risk": "low",
            },
        ]
        long_term = [
            {
                "title": "Maintain Error Budgets & Structured Telemetry",
                "action": "github_create_pr",
                "description": "Preserve alerting thresholds and structured error logging as application traffic scales.",
                "impact": "Ensures early warning on future regressions",
                "risk": "low",
            },
        ]

    if note:
        summary = f"{summary} ({note})"

    return {
        "headline": headline,
        "summary": summary,
        "error_patterns": patterns,
        "healing_suggestions": {"short_term": short_term, "long_term": long_term},
        "model_used": "log-aggregator",
    }


def summarize_error_logs(limit: int = 100, service_name: str | None = None) -> dict:
    """Fetch real recent target logs, aggregate error statistics, and generate classified AI summary."""
    target = get_primary_api_target()
    resolved_service = service_name or (target or {}).get("service_name") or "target-api"

    logs_raw = get_recent_logs(limit=limit, service_name=service_name)
    if isinstance(logs_raw, dict) and logs_raw.get("error"):
        return {
            "ok": False,
            "service_name": resolved_service,
            "error": str(logs_raw["error"]),
            "total_logs": 0,
            "error_count": 0,
            "slow_count": 0,
            "status_breakdown": {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0, "other": 0},
            "affected_endpoints": [],
            "recent_errors": [],
            "error_patterns": [],
            "healing_suggestions": {"short_term": [], "long_term": []},
        }

    entries = _extract_log_entries(logs_raw)
    agg = _aggregate_logs(entries)

    if not entries:
        return {
            "ok": True,
            "service_name": resolved_service,
            **agg,
            "headline": "No target logs available yet",
            "summary": "The target application returned 0 log entries to summarize.",
            "error_patterns": [],
            "healing_suggestions": {"short_term": [], "long_term": []},
            "model_used": "log-aggregator",
        }

    if not os.getenv("ADAPTION_API_KEY"):
        fb = _fallback_summary(agg, resolved_service)
        return {"ok": True, "service_name": resolved_service, **agg, **fb}

    prompt_payload = {
        "service_name": resolved_service,
        "total_logs": agg["total_logs"],
        "error_count": agg["error_count"],
        "slow_count": agg["slow_count"],
        "status_breakdown": agg["status_breakdown"],
        "affected_endpoints": agg["affected_endpoints"],
        "recent_errors": agg["recent_errors"][:8],
        "slow_samples": agg["slow_samples"][:5],
    }

    messages = [
        {
            "role": "system",
            "content": (
                "You are SeeSaw Log Intelligence, an SRE AI assistant analyzing real production HTTP and error logs.\n"
                "Rules:\n"
                "- Base every claim strictly on the supplied aggregated log evidence. Never invent errors if error_count is 0.\n"
                "- Classify healing suggestions strictly into TWO categories:\n"
                "  1) 'short_term': fast mitigations to stabilize production now (restart, rollback, env flag check, reconcile, monitor).\n"
                "  2) 'long_term': permanent code, database query, caching, or architecture fixes (PRs, indexing, circuit breakers).\n"
                "- Return ONLY a valid raw JSON object starting with '{' and ending with '}':\n"
                "{\n"
                '  "headline": "Concise 1-line status headline",\n'
                '  "summary": "2-3 sentence summary of real error & latency patterns observed",\n'
                '  "error_patterns": [\n'
                '    {"pattern": "...", "count": 0, "severity": "high|medium|low", "endpoints": ["..."], "likely_cause": "..."}\n'
                "  ],\n"
                '  "healing_suggestions": {\n'
                '    "short_term": [{"title": "...", "action": "...", "description": "...", "impact": "...", "risk": "low|medium|high"}],\n'
                '    "long_term": [{"title": "...", "action": "...", "description": "...", "impact": "...", "risk": "low|medium|high"}]\n'
                "  }\n"
                "}"
            ),
        },
        {
            "role": "user",
            "content": f"Summarize these live target application logs:\n{json.dumps(prompt_payload, default=str)}",
        },
    ]

    try:
        try:
            msg, model_used = chat_completion(
                messages,
                tools=None,
                reasoning_effort="none",
                max_completion_tokens=1600,
                prefer_fast=True,
            )
        except TypeError:
            msg, model_used = chat_completion(messages, tools=None)
        parsed = _parse_report_json(msg.content or "")
        suggestions = normalize_healing_suggestions(
            parsed.get("healing_suggestions"),
            root_cause=str(parsed.get("summary") or ""),
        )
        patterns = parsed.get("error_patterns") if isinstance(parsed.get("error_patterns"), list) else []
        return {
            "ok": True,
            "service_name": resolved_service,
            **agg,
            "headline": str(parsed.get("headline") or f"Analyzed {agg['total_logs']} recent logs"),
            "summary": str(parsed.get("summary") or "Log analysis completed."),
            "error_patterns": patterns,
            "healing_suggestions": suggestions,
            "model_used": model_used,
        }
    except Exception as exc:
        fb = _fallback_summary(agg, resolved_service, note=f"AI unavailable: {exc}")
        return {"ok": True, "service_name": resolved_service, **agg, **fb}
