import json
import re

from agent.llm import chat_completion
from agent.prompts import SYSTEM_PROMPT
from agent.tools import AVAILABLE_TOOLS, TOOL_DEFINITIONS, get_tool_definitions

MAX_TOOL_ROUNDS = 8

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*)", re.DOTALL | re.IGNORECASE)


def _strip_json_from_prose(text: str) -> str:
    """Remove trailing/embedded ```json blocks or raw JSON blobs from prose fallback."""
    cleaned = text.strip()
    fence_idx = cleaned.find("```")
    if fence_idx > 0:
        cleaned = cleaned[:fence_idx].strip()
    return cleaned or text.strip()


def _extract_json_candidate(content: str) -> str:
    text = (content or "").strip()
    match = _FENCED_JSON_RE.search(text)
    if match:
        candidate = match.group(1).strip()
        if "```" in candidate:
            candidate = candidate[: candidate.rfind("```")].strip()
        return candidate

    for key in ('"summary"', '"root_cause"'):
        key_idx = text.find(key)
        if key_idx != -1:
            brace_idx = text.rfind("{", 0, key_idx)
            if brace_idx != -1:
                return text[brace_idx:].strip()

    start = text.find("{")
    if start != -1:
        end = text.rfind("}")
        return text[start : end + 1].strip() if end > start else text[start:].strip()
    return text


def _close_truncated_json(candidate: str) -> dict | None:
    """Attempt to close truncated JSON cleanly while preserving already-completed fields."""
    text = candidate.rstrip()
    if not text.startswith("{"):
        return None

    in_string = False
    escape = False
    stack: list[str] = []
    last_colon_outside = -1
    last_string_start = -1

    for idx, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
                last_string_start = idx
            elif ch == ":":
                last_colon_outside = idx
            elif ch in "{[":
                stack.append("}" if ch == "{" else "]")
            elif ch in "}]":
                if stack:
                    stack.pop()

    if escape:
        text = text[:-1]

    if in_string:
        # Check if we were inside a string value (colon after last comma) vs an incomplete key
        if last_colon_outside > text.rfind(",", 0, last_string_start):
            text = text + '"'
        else:
            cut = max(text.rfind(",", 0, last_string_start), text.rfind("{", 0, last_string_start), text.rfind("[", 0, last_string_start))
            if cut != -1:
                text = text[: cut + 1]

    # Try stripping trailing incomplete tokens (",", "\"key\":", etc.) then closing brackets
    cur = text.rstrip()
    for _ in range(10):
        # Remove trailing dangling colon value placeholder like `"key":`
        dangling_key = re.search(r'(?:,\s*)?"[^"]*"\s*:\s*$', cur)
        if dangling_key and not cur.endswith('""'):
            cur_attempt = cur[: dangling_key.start()].rstrip().rstrip(",")
        else:
            cur_attempt = cur.rstrip().rstrip(",")

        # Recompute remaining unclosed brackets cleanly
        rem_stack: list[str] = []
        s_in = False
        s_esc = False
        for ch in cur_attempt:
            if s_in:
                if s_esc:
                    s_esc = False
                elif ch == "\\":
                    s_esc = True
                elif ch == '"':
                    s_in = False
            else:
                if ch == '"':
                    s_in = True
                elif ch in "{[":
                    rem_stack.append("}" if ch == "{" else "]")
                elif ch in "}]" and rem_stack:
                    rem_stack.pop()

        if not s_in:
            repaired = cur_attempt + "".join(reversed(rem_stack))
            try:
                parsed = json.loads(repaired)
                if isinstance(parsed, dict) and ("summary" in parsed or "root_cause" in parsed):
                    return parsed
            except json.JSONDecodeError:
                pass

        # Back off to the last top-level/nested separator
        cut = max(cur.rfind(","), cur.rfind("{"), cur.rfind("["))
        if cut <= 0:
            break
        cur = cur[:cut].rstrip()

    return None


def _parse_report_json(content: str) -> dict:
    """Parse structured JSON from an LLM completion, handling preambles, fences, or truncation."""
    candidate = _extract_json_candidate(content)
    try:
        parsed = json.loads(candidate)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    repaired = _close_truncated_json(candidate)
    if isinstance(repaired, dict):
        return repaired

    raise json.JSONDecodeError("No valid JSON object found", content, 0)


_SHORT_TERM_ACTIONS = {
    "restart_service",
    "reduce_cpu_load",
    "target_reconcile",
    "render_restart",
    "render_redeploy",
    "render_rollback",
    "render_update_env_var",
    "vercel_redeploy",
    "vercel_rollback",
    "vercel_update_env_var",
    "supabase_reconcile",
    "mcp_tool",
}


def _normalize_suggestion_list(items: object, default_horizon: str) -> list[dict]:
    normalized: list[dict] = []
    if not isinstance(items, list):
        return normalized
    for entry in items:
        if isinstance(entry, str) and entry.strip():
            normalized.append({
                "title": "Suggested action",
                "action": "monitor" if default_horizon == "short_term" else "code_fix",
                "description": entry.strip(),
                "impact": "Immediate mitigation" if default_horizon == "short_term" else "Prevents recurrence",
                "risk": "low",
            })
        elif isinstance(entry, dict):
            title = str(entry.get("title") or entry.get("action") or "Suggested action").strip()
            desc = str(entry.get("description") or entry.get("reason") or title).strip()
            if not desc:
                continue
            normalized.append({
                "title": title,
                "action": str(entry.get("action") or "monitor").strip(),
                "description": desc,
                "impact": str(
                    entry.get("impact")
                    or ("Immediate mitigation" if default_horizon == "short_term" else "Long-term prevention")
                ).strip(),
                "risk": str(entry.get("risk") or "low").strip().lower(),
            })
    return normalized


def normalize_healing_suggestions(
    raw_suggestions: object,
    recommended_action: dict | None = None,
    root_cause: str = "",
) -> dict:
    """Normalize and classify healing suggestions into short_term and long_term lists."""
    src = raw_suggestions if isinstance(raw_suggestions, dict) else {}
    short_term = _normalize_suggestion_list(src.get("short_term"), "short_term")
    long_term = _normalize_suggestion_list(src.get("long_term"), "long_term")

    rec = recommended_action if isinstance(recommended_action, dict) else {}
    rec_action = str(rec.get("action") or "none").strip()
    rec_reason = str(rec.get("reason") or "").strip()
    rec_risk = str(rec.get("risk") or "low").strip().lower()

    if rec_action and rec_action != "none":
        entry = {
            "title": rec_action.replace("_", " ").title(),
            "action": rec_action,
            "description": rec_reason or f"Execute {rec_action} to address the active issue.",
            "impact": "Immediate service stabilization" if rec_action in _SHORT_TERM_ACTIONS else "Permanent code or configuration fix",
            "risk": rec_risk,
        }
        if rec_action in _SHORT_TERM_ACTIONS and not short_term:
            short_term.append(entry)
        elif rec_action not in _SHORT_TERM_ACTIONS and not long_term:
            long_term.append(entry)

    if not short_term and rec_action not in {"none", ""}:
        short_term.append({
            "title": "Monitor & Stabilize Runtime",
            "action": "render_restart" if rec_action == "github_create_pr" else "monitor",
            "description": "Restart or verify runtime health and monitor latency/error rates while permanent code fixes deploy.",
            "impact": "Keeps production responsive during remediation",
            "risk": "low",
        })

    if not long_term and (root_cause or (rec_action and rec_action != "none")):
        long_term.append({
            "title": "Open Permanent Code & Config Fix PR",
            "action": "github_create_pr",
            "description": (
                f"Address underlying root cause via code/config hardening and regression tests: {root_cause[:220]}"
                if root_cause
                else "Eliminate recurring trigger at code, query, or environment configuration level."
            ),
            "impact": "Prevents repeat incidents after temporary mitigation",
            "risk": "low",
        })

    return {"short_term": short_term, "long_term": long_term}


def normalize_investigation_report(report: dict, fallback_severity: str = "unknown") -> dict:
    """Normalize saved or freshly parsed investigation reports into clean structured UI fields."""
    if not isinstance(report, dict):
        return {
            "summary": "AI investigation completed.",
            "root_cause": str(report or "No root cause was provided."),
            "confidence": None,
            "severity": fallback_severity,
            "evidence": [],
            "hypotheses": [],
            "recommended_action": {
                "action": "none",
                "reason": "Structured report data was missing.",
                "risk": "low",
                "requires_approval": True,
            },
            "healing_suggestions": {"short_term": [], "long_term": []},
            "limitations": [],
        }

    # Auto-salvage legacy unparsed reports where raw LLM prose + ```json``` landed inside root_cause
    limitations = report.get("limitations") or []
    raw_rc = str(report.get("root_cause") or "")
    was_unparsed = (
        isinstance(limitations, list)
        and any("Could not parse structured report" in str(item) for item in limitations)
        and "{" in raw_rc
    )
    if was_unparsed:
        try:
            salvaged = _parse_report_json(raw_rc)
            merged = {**report, **salvaged}
            # Remove stale unparseable warning once salvaged
            merged_lims = [
                item for item in (salvaged.get("limitations") or [])
                if "Could not parse structured report" not in str(item)
            ]
            merged["limitations"] = merged_lims
            report = merged
        except json.JSONDecodeError:
            report = {**report, "root_cause": _strip_json_from_prose(raw_rc)}

    rec = report.get("recommended_action")
    if not isinstance(rec, dict):
        rec = {}
    action_name = str(rec.get("action") or "none").strip() or "none"
    normalized_rec = {
        **rec,
        "action": action_name,
        "reason": str(rec.get("reason") or "Review collected evidence and select next steps.").strip(),
        "risk": str(rec.get("risk") or "low").strip(),
        "requires_approval": bool(rec.get("requires_approval", True)),
    }

    evidence_clean = []
    for item in (report.get("evidence") or []):
        if isinstance(item, dict):
            evidence_clean.append({
                "source": str(item.get("source") or "telemetry"),
                "observation": str(item.get("observation") or ""),
                "relevance": str(item.get("relevance") or ""),
            })

    hypotheses_clean = [str(h) for h in (report.get("hypotheses") or []) if str(h).strip()]
    limitations_clean = [str(l) for l in (report.get("limitations") or []) if str(l).strip()]

    confidence = report.get("confidence")
    if confidence is not None:
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = None

    clean_root_cause = str(report.get("root_cause") or "No root cause was provided.").strip()
    healing_suggestions = normalize_healing_suggestions(
        report.get("healing_suggestions"),
        recommended_action=normalized_rec,
        root_cause=clean_root_cause if "Could not parse" not in " ".join(limitations_clean) else "",
    )

    return {
        **report,
        "summary": str(report.get("summary") or "AI investigation completed.").strip(),
        "root_cause": clean_root_cause,
        "confidence": confidence,
        "severity": str(report.get("severity") or fallback_severity),
        "evidence": evidence_clean,
        "hypotheses": hypotheses_clean,
        "recommended_action": normalized_rec,
        "healing_suggestions": healing_suggestions,
        "limitations": limitations_clean,
    }


def investigate_incident(incident: dict):
    """
    Run an AI investigation for a specific incident.

    The LLM can request approved investigation tools.
    Python executes the tools and returns their results.
    """

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT
        },
        {
            "role": "user",
            "content": (
                "Investigate the following application incident.\n\n"
                + json.dumps(incident, default=str)
                + "\n\nCollect relevant evidence using your tools "
                  "before producing your investigation report. "
                  "Final output must be ONLY raw JSON starting with '{'."
            )
        }
    ]

    used_tools = []
    selected_model = None
    active_tools = get_tool_definitions() if get_tool_definitions else TOOL_DEFINITIONS
    retried_json = False

    for round_number in range(MAX_TOOL_ROUNDS):

        assistant_message, selected_model = chat_completion(
            messages,
            tools=active_tools
        )

        tool_calls = assistant_message.tool_calls

        if not tool_calls:
            content = assistant_message.content or ""

            try:
                parsed = _parse_report_json(content)
                report = normalize_investigation_report(parsed, fallback_severity=incident.get("severity", "unknown"))
            except json.JSONDecodeError:
                if not retried_json and round_number < MAX_TOOL_ROUNDS - 1:
                    retried_json = True
                    messages.append({"role": "assistant", "content": content})
                    messages.append({
                        "role": "user",
                        "content": (
                            "Convert your findings above into ONLY a single raw valid JSON object matching the exact schema. "
                            "Do NOT write markdown headings or commentary before or after the JSON. Keep field strings concise."
                        ),
                    })
                    active_tools = None
                    continue

                report = normalize_investigation_report(
                    {
                        "summary": "AI investigation completed (narrative fallback).",
                        "root_cause": _strip_json_from_prose(content),
                        "confidence": None,
                        "severity": incident.get("severity", "unknown"),
                        "evidence": [],
                        "hypotheses": [],
                        "recommended_action": {
                            "action": "none",
                            "reason": "The response could not be parsed as valid JSON.",
                            "risk": "low",
                            "requires_approval": True,
                        },
                        "limitations": ["Could not parse structured report."],
                    },
                    fallback_severity=incident.get("severity", "unknown"),
                )

            report["model_used"] = selected_model
            report["tools_used"] = used_tools

            return report

        messages.append({
            "role": "assistant",
            "content": assistant_message.content,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.function.name,
                        "arguments": call.function.arguments
                    }
                }
                for call in tool_calls
            ]
        })

        for call in tool_calls:

            tool_name = call.function.name

            if tool_name not in AVAILABLE_TOOLS:
                result = {"error": "Tool is not permitted"}
            else:
                try:
                    arguments = json.loads(
                        call.function.arguments or "{}"
                    )

                    result = AVAILABLE_TOOLS[tool_name](
                        **arguments
                    )

                    used_tools.append(tool_name)

                except Exception as error:
                    result = {"error": str(error)}

            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, default=str)
            })

    raise RuntimeError(
        "Agent reached its maximum investigation tool-call rounds."
    )
