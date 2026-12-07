import json
import os
import re

from agent.orchestrator import _parse_report_json

_STATIC_RULES: list[tuple[re.Pattern[str], str, str, str, str, str]] = [
    (
        re.compile(r"\b(eval|exec)\s*\("),
        "critical",
        "security",
        "Dynamic code execution via eval/exec",
        "Executing arbitrary strings with eval/exec enables remote code injection.",
        "Replace eval/exec with ast.literal_eval() for literals, json.loads() for JSON, or explicit dispatch maps.",
    ),
    (
        re.compile(r"shell\s*=\s*True"),
        "critical",
        "security",
        "Command injection risk (shell=True)",
        "Passing shell=True invokes a system shell and exposes arguments to command injection.",
        "Pass an argument list with shell=False: subprocess.run(['cmd', arg], shell=False, check=True).",
    ),
    (
        re.compile(r"verify\s*=\s*False"),
        "high",
        "security",
        "TLS certificate verification disabled",
        "Setting verify=False allows man-in-the-middle interception of HTTPS traffic.",
        "Remove verify=False (keep default TLS verification enabled or pass a trusted CA bundle path).",
    ),
    (
        re.compile(r"""f["'][^"']*\b(SELECT|INSERT|UPDATE|DELETE)\b[^"']*\{""", re.IGNORECASE),
        "critical",
        "security",
        "Potential SQL injection via string interpolation",
        "Interpolating variables directly into SQL strings allows SQL injection.",
        "Use parameterized queries with placeholders (?, %s, or :param) and pass values separately.",
    ),
    (
        re.compile(r"""(password|secret|api_key|token)\s*=\s*["'][^"']{8,}["']""", re.IGNORECASE),
        "high",
        "security",
        "Hardcoded credential or secret literal",
        "Hardcoded secrets in source control can be leaked via repository history.",
        "Load credentials from environment variables via os.getenv('SECRET_NAME') or a secrets manager.",
    ),
    (
        re.compile(r"(dangerouslySetInnerHTML|\.innerHTML\s*=)"),
        "high",
        "security",
        "Potential Cross-Site Scripting (XSS) sink",
        "Injecting unsanitized HTML strings into the DOM allows script execution.",
        "Render text safely via JSX/textContent or sanitize HTML with DOMPurify before rendering.",
    ),
    (
        re.compile(r"^\s*except(?:\s+Exception)?\s*:\s*(pass|\.\.\.)\s*$"),
        "medium",
        "reliability",
        "Silent exception swallowing",
        "Catching and ignoring exceptions hides failures and complicates root-cause debugging.",
        "Log the error with logger.exception(...) or handle specific expected exception types.",
    ),
    (
        re.compile(r"""allow_origins\s*=\s*\[\s*["']\*["']\s*\]"""),
        "medium",
        "security",
        "Wildcard CORS origin policy",
        "Allowing '*' origin exposes API responses to any third-party site.",
        "Restrict allow_origins to explicit trusted frontend domains.",
    ),
]


def _static_scan_lines(content: str) -> list[dict]:
    issues = []
    lines = content.splitlines()
    for idx, line_text in enumerate(lines, start=1):
        for pattern, severity, category, title, explanation, alternative in _STATIC_RULES:
            if pattern.search(line_text):
                issues.append({
                    "line": idx,
                    "end_line": idx,
                    "severity": severity,
                    "category": category,
                    "title": title,
                    "explanation": explanation,
                    "vulnerable_snippet": line_text.strip(),
                    "stronger_alternative": alternative,
                    "source": "static",
                })
    return issues


def _score_from_issues(issues: list[dict]) -> int:
    penalties = {"critical": 22, "high": 12, "medium": 6, "low": 2}
    score = 100
    for issue in issues:
        score -= penalties.get(str(issue.get("severity", "low")).lower(), 2)
    return max(0, min(100, score))


def _call_chat_completion(
    messages: list[dict],
    *,
    reasoning_effort: str,
    max_completion_tokens: int,
    prefer_fast: bool,
):
    from agent.llm import chat_completion

    try:
        return chat_completion(
            messages,
            reasoning_effort=reasoning_effort,
            max_completion_tokens=max_completion_tokens,
            prefer_fast=prefer_fast,
        )
    except TypeError:
        return chat_completion(messages)


def analyze_code_file(path: str, content: str) -> dict:
    """Inspect a source file for security vulnerabilities, reliability issues, and stronger alternatives."""
    static_issues = _static_scan_lines(content)

    if not os.getenv("ADAPTION_API_KEY"):
        return {
            "path": path,
            "score": _score_from_issues(static_issues),
            "summary": (
                f"Static analysis completed ({len(static_issues)} finding(s)). "
                "Configure ADAPTION_API_KEY for deep AI semantic review and full-file auto-refactoring."
            ),
            "issues": static_issues,
            "patched_content": None,
            "model_used": "static-analyzer",
        }

    numbered = "\n".join(
        f"{idx}: {line}"
        for idx, line in enumerate(content.splitlines()[:300], start=1)
    )

    messages = [
        {
            "role": "system",
            "content": (
                "You are a fast application security & code quality reviewer in SeeSaw Code Studio.\n"
                "Identify real security vulnerabilities, reliability bugs, error handling gaps, and weak patterns (max 10 findings).\n"
                "Be concise. Do NOT rewrite the entire file; only give short line snippets and stronger_alternative replacements.\n"
                "Return ONLY valid JSON matching:\n"
                "{\n"
                '  "summary": "1-2 sentence assessment of code quality and security",\n'
                '  "score": 85,\n'
                '  "issues": [\n'
                "    {\n"
                '      "line": 12,\n'
                '      "end_line": 12,\n'
                '      "severity": "critical | high | medium | low",\n'
                '      "category": "security | reliability | performance | quality",\n'
                '      "title": "Short issue title",\n'
                '      "explanation": "Concise reason why this is risky or weak",\n'
                '      "vulnerable_snippet": "Exact problematic line(s)",\n'
                '      "stronger_alternative": "Concrete secure/clean replacement lines"\n'
                "    }\n"
                "  ]\n"
                "}"
            ),
        },
        {
            "role": "user",
            "content": f"File path: {path}\n\nNumbered source:\n{numbered}",
        },
    ]

    try:
        message, model_used = _call_chat_completion(
            messages,
            reasoning_effort="none",
            max_completion_tokens=1600,
            prefer_fast=True,
        )
        parsed = _parse_report_json(message.content or "")
        ai_issues = parsed.get("issues") if isinstance(parsed.get("issues"), list) else []

        seen_keys = {
            (int(item.get("line", 0)), str(item.get("title", "")).lower())
            for item in ai_issues
            if isinstance(item, dict)
        }
        merged_issues = [item for item in ai_issues if isinstance(item, dict)]
        for st in static_issues:
            key = (st["line"], st["title"].lower())
            if all(st["line"] != item.get("line") for item in merged_issues) and key not in seen_keys:
                merged_issues.append(st)

        merged_issues.sort(key=lambda item: int(item.get("line") or 0))
        score = parsed.get("score")
        if not isinstance(score, (int, float)):
            score = _score_from_issues(merged_issues)

        return {
            "path": path,
            "score": max(0, min(100, int(score))),
            "summary": str(parsed.get("summary") or "AI security & quality analysis completed."),
            "issues": merged_issues,
            "patched_content": parsed.get("patched_content"),
            "model_used": model_used,
        }
    except Exception as error:
        return {
            "path": path,
            "score": _score_from_issues(static_issues),
            "summary": f"AI analysis failed ({error}); returning static security & quality findings.",
            "issues": static_issues,
            "patched_content": None,
            "model_used": "static-analyzer",
        }


def assist_code_edit(path: str, content: str, instruction: str) -> dict:
    """Use AI assistant to refactor, harden, or fix the given file per developer instruction."""
    if not os.getenv("ADAPTION_API_KEY"):
        raise RuntimeError("ADAPTION_API_KEY is missing; configure it in .env to enable the AI Code Assistant.")

    messages = [
        {
            "role": "system",
            "content": (
                "You are SeeSaw AI Code Assistant inside a web IDE.\n"
                "Apply the developer's requested improvement cleanly, securely, and idiomatically without removing unrelated functionality.\n"
                "Keep explanation and bullets concise.\n"
                "Return ONLY valid JSON:\n"
                "{\n"
                '  "explanation": "Concise summary of changes made",\n'
                '  "changes_summary": ["Bullet 1", "Bullet 2"],\n'
                '  "updated_content": "Complete updated file source code"\n'
                "}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"File path: {path}\n"
                f"Developer request: {instruction}\n\n"
                f"Current file content:\n{content[:24000]}"
            ),
        },
    ]

    message, model_used = _call_chat_completion(
        messages,
        reasoning_effort="low",
        max_completion_tokens=4096,
        prefer_fast=True,
    )
    raw = message.content or ""
    try:
        parsed = _parse_report_json(raw)
    except json.JSONDecodeError:
        return {
            "path": path,
            "explanation": "AI assistant returned text instead of structured code JSON.",
            "changes_summary": [],
            "updated_content": content,
            "raw_response": raw,
            "model_used": model_used,
        }

    return {
        "path": path,
        "explanation": str(parsed.get("explanation") or "Code update generated."),
        "changes_summary": parsed.get("changes_summary") if isinstance(parsed.get("changes_summary"), list) else [],
        "updated_content": str(parsed.get("updated_content") or content),
        "model_used": model_used,
    }
