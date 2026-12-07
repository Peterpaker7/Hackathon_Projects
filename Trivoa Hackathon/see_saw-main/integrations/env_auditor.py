import re
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "sentinel-backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config_store import get_integration_secrets, get_targets
from integrations.github_client import github_read_file
from integrations.render_client import get_render_env_vars
from integrations.vercel_client import get_vercel_env_vars

SENSITIVE_KEY_RE = re.compile(
    r"(KEY|SECRET|TOKEN|PASSWORD|PASS|PRIVATE|AUTH|DATABASE_URL|DSN|CONNECTION_STRING|SIGNING|WEBHOOK|CREDENTIAL)",
    re.IGNORECASE,
)
CLIENT_PREFIX_RE = re.compile(r"^(VITE_|NEXT_PUBLIC_|REACT_APP_)", re.IGNORECASE)
LOCALHOST_RE = re.compile(r"https?://(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?", re.IGNORECASE)
PLACEHOLDER_RE = re.compile(r"^(changeme|replace[_-]?me|your[_-]|todo|xxx+|<.+>)$", re.IGNORECASE)
API_URL_KEY_RE = re.compile(r"(API_BASE_URL|API_URL|BACKEND_URL|SERVER_URL)$", re.IGNORECASE)
FRONTEND_URL_KEY_RE = re.compile(r"(FRONTEND_URL|VERCEL_URL|CLIENT_URL|CORS_ORIGINS|ALLOWED_ORIGINS)$", re.IGNORECASE)


def is_sensitive_key(key: str) -> bool:
    return bool(SENSITIVE_KEY_RE.search(key))


def redact_env_value(key: str, value: str) -> str:
    if not value:
        return ""
    if not is_sensitive_key(key):
        return value
    if len(value) <= 6:
        return "••••"
    return f"{value[:4]}••••{value[-4:]}"


def _parse_env_example_keys(content: str) -> list[str]:
    keys = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            keys.append(key)
    return keys


def _origin(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    return url.strip().rstrip("/").lower()


def _check_common_var_issues(platform: str, key: str, value: str, encrypted_placeholder: bool = False) -> list[dict]:
    findings = []
    if encrypted_placeholder:
        return findings

    if value == "":
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "high",
            "issue": f"{platform.title()} variable '{key}' has an empty value.",
            "suggestion": f"Set a valid non-empty value for '{key}' or remove it if unused.",
        })
        return findings

    if value != value.strip() or "\n" in value or "\r" in value:
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "medium",
            "issue": f"{platform.title()} variable '{key}' contains leading/trailing whitespace or newlines.",
            "suggestion": f"Trim whitespace from '{key}'.",
        })

    if PLACEHOLDER_RE.match(value.strip()):
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "high",
            "issue": f"{platform.title()} variable '{key}' appears to use a placeholder value.",
            "suggestion": f"Replace the placeholder in '{key}' with the real production value.",
        })

    if LOCALHOST_RE.search(value):
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "critical",
            "issue": f"{platform.title()} variable '{key}' points to localhost/127.0.0.1 in a hosted cloud environment.",
            "suggestion": f"Update '{key}' to the live Render/Vercel HTTPS URL instead of localhost.",
        })

    if value.lower().startswith("http://") and (".onrender.com" in value.lower() or ".vercel.app" in value.lower()):
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "medium",
            "issue": f"{platform.title()} variable '{key}' uses http:// instead of https:// for a hosted domain.",
            "suggestion": f"Change '{key}' scheme from http:// to https://.",
        })

    if key == "SUPABASE_URL" and re.search(r"/rest/v1/?$", value.strip(), re.IGNORECASE):
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "high",
            "issue": "SUPABASE_URL includes '/rest/v1', which causes Supabase SDK clients to double the path.",
            "suggestion": "Set SUPABASE_URL to the base URL (https://<project-ref>.supabase.co) without '/rest/v1'.",
        })

    if key == "SUPABASE_SERVICE_KEY" and value.strip().startswith("sb_publishable_"):
        findings.append({
            "platform": platform,
            "key": key,
            "severity": "high",
            "issue": "SUPABASE_SERVICE_KEY uses a publishable (anon) key instead of a secret/service_role key.",
            "suggestion": "Use the server-side secret / service_role key for backend services.",
        })

    return findings


def audit_environment_variables() -> dict:
    """Inspect Render and Vercel environment variables and report configuration mistakes."""
    render_raw = get_render_env_vars()
    vercel_raw = get_vercel_env_vars()
    targets = get_targets()
    secrets = get_integration_secrets()

    api_targets = [t["url"] for t in targets if t.get("target_type") == "api"]
    web_targets = [t["url"] for t in targets if t.get("target_type") == "web"]

    findings: list[dict] = []
    render_vars_safe: list[dict] = []
    vercel_vars_safe: list[dict] = []

    render_map: dict[str, str] = {}
    if render_raw.get("configured") and not render_raw.get("error"):
        for item in render_raw.get("env_vars", []):
            key = item["key"]
            val = item["value"]
            render_map[key] = val
            render_vars_safe.append({
                "key": key,
                "value_preview": redact_env_value(key, val),
                "sensitive": is_sensitive_key(key),
            })
            findings.extend(_check_common_var_issues("render", key, val))

            if FRONTEND_URL_KEY_RE.search(key) and web_targets and "*" not in val:
                val_lower = val.lower()
                missing_web = [w for w in web_targets if _origin(w) not in val_lower]
                if missing_web:
                    findings.append({
                        "platform": "render",
                        "key": key,
                        "severity": "high",
                        "issue": f"Render '{key}' does not include the monitored Vercel URL ({missing_web[0]}).",
                        "suggestion": f"Include '{_origin(missing_web[0])}' in '{key}' to prevent CORS or redirect mismatches.",
                    })

    vercel_map: dict[str, str] = {}
    if vercel_raw.get("configured") and not vercel_raw.get("error"):
        for item in vercel_raw.get("env_vars", []):
            key = item["key"]
            val = item["value"]
            env_type = item.get("type", "encrypted")
            target_envs = item.get("target", [])
            encrypted_placeholder = not item.get("decrypted", True)
            vercel_map[key] = val
            vercel_vars_safe.append({
                "key": key,
                "value_preview": (
                    "(sensitive - write-only on Vercel)"
                    if encrypted_placeholder and env_type == "sensitive"
                    else ("(encrypted)" if encrypted_placeholder else redact_env_value(key, val))
                ),
                "type": env_type,
                "target": target_envs,
                "sensitive": is_sensitive_key(key),
            })
            findings.extend(_check_common_var_issues("vercel", key, val, encrypted_placeholder=encrypted_placeholder))

            if CLIENT_PREFIX_RE.match(key) and re.search(r"(SECRET|SERVICE_KEY|PRIVATE|PASSWORD|ADMIN_TOKEN)", key, re.IGNORECASE):
                findings.append({
                    "platform": "vercel",
                    "key": key,
                    "severity": "critical",
                    "issue": f"Vercel variable '{key}' exposes a secret-named value to client browsers via its public prefix.",
                    "suggestion": f"Move '{key}' to server-side only (remove client prefix) and rotate the exposed credential.",
                })

            if is_sensitive_key(key) and env_type == "plain" and not CLIENT_PREFIX_RE.match(key):
                findings.append({
                    "platform": "vercel",
                    "key": key,
                    "severity": "medium",
                    "issue": f"Sensitive Vercel variable '{key}' is stored with type 'plain'.",
                    "suggestion": f"Switch '{key}' to 'encrypted' or 'sensitive' on Vercel.",
                })

            if isinstance(target_envs, list) and "production" not in target_envs:
                findings.append({
                    "platform": "vercel",
                    "key": key,
                    "severity": "medium",
                    "issue": f"Vercel variable '{key}' is not enabled for 'production' (targets: {', '.join(target_envs) or 'none'}).",
                    "suggestion": f"Add 'production' target to '{key}' on Vercel if production builds rely on it.",
                })

            if not encrypted_placeholder and API_URL_KEY_RE.search(key) and api_targets:
                expected = api_targets[0].rstrip("/")
                if val.strip() and _origin(val) != _origin(expected):
                    findings.append({
                        "platform": "vercel",
                        "key": key,
                        "severity": "high",
                        "issue": f"Vercel '{key}' ({val}) does not match the monitored Render backend URL ({expected}).",
                        "suggestion": f"Update '{key}' on Vercel to '{expected}'.",
                        "suggested_value": expected,
                    })
                elif val.strip().endswith("/"):
                    findings.append({
                        "platform": "vercel",
                        "key": key,
                        "severity": "low",
                        "issue": f"Vercel '{key}' ends with a trailing slash ({val}), which can produce double-slash API paths.",
                        "suggestion": f"Trim the trailing slash so '{key}' equals '{val.strip().rstrip('/')}'.",
                        "suggested_value": val.strip().rstrip("/"),
                    })

    # Optional cross-check against GitHub .env.example files
    checked_examples: list[str] = []
    if secrets.get("github_token") and secrets.get("github_repo"):
        for candidate, target_platform in (
            (".env.example", "render"),
            ("backend/.env.example", "render"),
            ("app/.env.example", "render"),
            ("frontend/.env.example", "vercel"),
            ("client/.env.example", "vercel"),
        ):
            file_res = github_read_file(candidate)
            if file_res.get("content"):
                checked_examples.append(candidate)
                expected_keys = _parse_env_example_keys(file_res["content"])
                if target_platform == "render" and render_raw.get("configured") and not render_raw.get("error"):
                    for exp_key in expected_keys:
                        if CLIENT_PREFIX_RE.match(exp_key):
                            if vercel_raw.get("configured") and not vercel_raw.get("error") and exp_key not in vercel_map:
                                findings.append({
                                    "platform": "vercel",
                                    "key": exp_key,
                                    "severity": "medium",
                                    "issue": f"Client env '{exp_key}' from '{candidate}' is missing in Vercel.",
                                    "suggestion": f"Add '{exp_key}' to Vercel project environment variables if required.",
                                })
                        elif exp_key != "PORT" and exp_key not in render_map:
                            findings.append({
                                "platform": "render",
                                "key": exp_key,
                                "severity": "medium",
                                "issue": f"Variable '{exp_key}' from '{candidate}' is missing in Render.",
                                "suggestion": f"Verify whether Render service requires '{exp_key}'.",
                            })
                elif target_platform == "vercel" and vercel_raw.get("configured") and not vercel_raw.get("error"):
                    for exp_key in expected_keys:
                        if exp_key not in vercel_map:
                            findings.append({
                                "platform": "vercel",
                                "key": exp_key,
                                "severity": "medium",
                                "issue": f"Frontend env '{exp_key}' from '{candidate}' is missing in Vercel.",
                                "suggestion": f"Add '{exp_key}' to Vercel project environment variables.",
                            })

    return {
        "render": {
            "configured": bool(render_raw.get("configured")),
            "error": render_raw.get("error"),
            "count": len(render_vars_safe),
            "env_vars": render_vars_safe,
        },
        "vercel": {
            "configured": bool(vercel_raw.get("configured")),
            "error": vercel_raw.get("error"),
            "count": len(vercel_vars_safe),
            "env_vars": vercel_vars_safe,
        },
        "checked_repo_examples": checked_examples,
        "findings": findings,
        "summary": {
            "total_issues": len(findings),
            "critical": sum(1 for f in findings if f["severity"] == "critical"),
            "high": sum(1 for f in findings if f["severity"] == "high"),
            "medium": sum(1 for f in findings if f["severity"] == "medium"),
            "low": sum(1 for f in findings if f["severity"] == "low"),
        },
    }
