import json
import logging
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger("sentinel.database")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(Path(__file__).resolve().parent / ".env")

_DEFAULT_DATABASE_PATH = Path(__file__).resolve().parent / "sentinel.db"
DATABASE_PATH = _DEFAULT_DATABASE_PATH

supabase_url = os.getenv("SUPABASE_URL", "").strip()
supabase_key = os.getenv("SUPABASE_SERVICE_KEY", "").strip()
supabase = None
_real_supabase_client = None
storage_fallback_reason: str | None = None
config_storage_backend: str = "sqlite"
config_storage_note: str | None = None
_attempted_ddl_keys: set[tuple[str, str]] = set()

_CONFIG_SYSTEM_SERVICE = "__sentinel_system__"
_COMPAT_STORAGE_NOTE = (
    "Stored in Supabase compatibility mode. Run sentinel-backend/supabase_schema.sql "
    "in Supabase SQL Editor to move config into a dedicated sentinel_config table."
)

SENTINEL_CONFIG_DDL = """
CREATE TABLE IF NOT EXISTS public.sentinel_config (
    config_key TEXT PRIMARY KEY,
    config_json JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);
NOTIFY pgrst, 'reload schema';
""".strip()


def _normalize_supabase_url(url: str) -> str:
    return re.sub(r"/rest/v1/?$", "", url.strip().rstrip("/"))


def _extract_project_ref(url: str) -> str:
    match = re.search(r"https?://([a-z0-9-]+)\.supabase\.co", url or "", re.IGNORECASE)
    return match.group(1) if match else ""


def _is_transient_transport_error(error: Exception) -> bool:
    name = type(error).__name__
    msg = str(error).lower()
    return name in {
        "RemoteProtocolError",
        "ReadError",
        "WriteError",
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "PoolTimeout",
        "ProtocolError",
        "ConnectionResetError",
    } or any(
        token in msg
        for token in (
            "server disconnected",
            "connection reset",
            "remoteprotocolerror",
            "readerror",
            "eof occurred",
            "broken pipe",
            "timed out",
            "temporarily unavailable",
        )
    )


def _is_missing_table_error(error: Exception) -> bool:
    msg = str(error).lower()
    return (
        "pgrst205" in msg
        or "42p01" in msg
        or "could not find the table" in msg
        or "does not exist" in msg
    )


def _create_supabase_client():
    from supabase import create_client

    return create_client(_normalize_supabase_url(supabase_url), supabase_key)


def _run_supabase_query(fn):
    global supabase, _real_supabase_client
    client = supabase
    if client is None:
        return None
    try:
        return fn(client)
    except Exception as error:
        if not _is_transient_transport_error(error):
            raise
        logger.warning("Transient Supabase error (%s); reconnecting and retrying once.", error)
        time.sleep(0.15)
        if _real_supabase_client is client and supabase_url and supabase_key:
            try:
                refreshed = _create_supabase_client()
                supabase = refreshed
                _real_supabase_client = refreshed
                client = refreshed
            except Exception as reconnect_error:
                logger.warning("Failed to refresh Supabase client (%s); retrying with existing client.", reconnect_error)
        return fn(client)


def ensure_supabase_config_table(access_token: str = "") -> tuple[bool, str | None]:
    global config_storage_backend, config_storage_note
    if supabase is None:
        return False, "Supabase client is not active."

    def _probe() -> bool:
        _run_supabase_query(
            lambda client: client.table("sentinel_config").select("config_key").limit(1).execute()
        )
        return True

    try:
        _probe()
        config_storage_backend = "supabase"
        config_storage_note = None
        return True, None
    except Exception as probe_error:
        if not _is_missing_table_error(probe_error):
            msg = f"Supabase config table check failed ({probe_error}); using SQLite fallback."
            config_storage_backend = "sqlite"
            config_storage_note = msg
            return False, msg

        token = (access_token or os.getenv("SUPABASE_ACCESS_TOKEN", "")).strip()
        project_ref = _extract_project_ref(supabase_url)
        if not (token and project_ref):
            msg = (
                "Supabase 'sentinel_config' table does not exist yet. "
                "Run sentinel-backend/supabase_schema.sql in Supabase SQL Editor or save your Supabase Access Token (sbp_...) in Setup."
            )
            config_storage_backend = "sqlite"
            config_storage_note = msg
            return False, msg

        ddl_key = (project_ref, token)
        if ddl_key in _attempted_ddl_keys:
            return False, config_storage_note
        _attempted_ddl_keys.add(ddl_key)

        try:
            import httpx

            resp = httpx.post(
                f"https://api.supabase.com/v1/projects/{project_ref}/database/query",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={"query": SENTINEL_CONFIG_DDL},
                timeout=20,
            )
            resp.raise_for_status()
            for _ in range(3):
                time.sleep(0.6)
                try:
                    _probe()
                    config_storage_backend = "supabase"
                    config_storage_note = None
                    logger.info("Auto-created 'sentinel_config' table in Supabase project %s.", project_ref)
                    return True, None
                except Exception:
                    continue
            msg = "Created 'sentinel_config' table in Supabase; schema cache is still refreshing."
            config_storage_backend = "sqlite"
            config_storage_note = msg
            return False, msg
        except Exception as ddl_error:
            msg = f"Could not auto-create 'sentinel_config' table in Supabase ({ddl_error}); using SQLite fallback."
            logger.warning(msg)
            config_storage_backend = "sqlite"
            config_storage_note = msg
            return False, msg


def _init_supabase():
    global supabase, _real_supabase_client, storage_fallback_reason, config_storage_backend, config_storage_note
    if not (supabase_url and supabase_key):
        return
    try:
        client = _create_supabase_client()
        for table in ("metrics", "incidents", "investigations"):
            client.table(table).select("*").limit(1).execute()
        supabase = client
        _real_supabase_client = client
        storage_fallback_reason = None
        ensure_supabase_config_table()
    except Exception as error:
        logger.warning("Supabase unavailable (%s); falling back to SQLite.", error)
        supabase = None
        _real_supabase_client = None
        config_storage_backend = "sqlite"
        storage_fallback_reason = f"Supabase unavailable ({error}); using SQLite fallback."
        config_storage_note = storage_fallback_reason


def _connect():
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def _connection():
    connection = _connect()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _initialize_sqlite():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connection() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service_name TEXT NOT NULL,
                cpu_percent REAL,
                memory_mb REAL,
                p95_latency_ms REAL,
                monitoring_latency_ms REAL,
                is_healthy INTEGER NOT NULL,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY,
                service_name TEXT NOT NULL,
                incident_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                resolved_at TEXT
            );
            CREATE TABLE IF NOT EXISTS investigations (
                id TEXT PRIMARY KEY,
                incident_id TEXT NOT NULL,
                model_used TEXT,
                summary TEXT,
                root_cause TEXT,
                confidence REAL,
                report TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sentinel_config (
                config_key TEXT PRIMARY KEY,
                config_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)


def _ensure_sqlite_config_table():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connection() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS sentinel_config (
                config_key TEXT PRIMARY KEY,
                config_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )


def _sqlite_rows(query: str, values: tuple = ()):
    with _connection() as connection:
        rows = connection.execute(query, values).fetchall()
    return [dict(row) for row in rows]


def _read_investigation_rows(rows: list[dict]):
    for row in rows:
        if isinstance(row.get("report"), str):
            row["report"] = json.loads(row["report"])
    return rows


_init_supabase()
if supabase is None:
    _initialize_sqlite()


def save_metrics(data: dict, service_name: str = "target-app"):
    values = {
        "service_name": service_name,
        "cpu_percent": data.get("cpu_percent"),
        "memory_mb": data.get("memory_mb"),
        "p95_latency_ms": data.get("p95_latency_ms"),
        "monitoring_latency_ms": data.get("monitoring_latency_ms"),
        "is_healthy": data.get("is_healthy", False),
    }

    if supabase is not None:
        response = _run_supabase_query(lambda client: client.table("metrics").insert(values).execute())
        return response.data

    recorded_at = data.get("collected_at") or datetime.now(timezone.utc).isoformat()
    with _connection() as connection:
        cursor = connection.execute(
            """INSERT INTO metrics
            (service_name, cpu_percent, memory_mb, p95_latency_ms,
             monitoring_latency_ms, is_healthy, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                values["service_name"],
                values["cpu_percent"],
                values["memory_mb"],
                values["p95_latency_ms"],
                values["monitoring_latency_ms"],
                int(bool(values["is_healthy"])),
                recorded_at,
            ),
        )
        return [{"id": cursor.lastrowid}]


def get_recent_metrics(limit: int = 100, service_name: str | None = None):
    limit = max(1, min(int(limit), 500))
    if supabase is not None:
        def _query(client):
            query = client.table("metrics").select("*")
            if service_name:
                query = query.eq("service_name", service_name)
            return query.order("recorded_at", desc=True).limit(limit).execute()

        response = _run_supabase_query(_query)
        return response.data

    if service_name:
        rows = _sqlite_rows(
            "SELECT * FROM metrics WHERE service_name = ? ORDER BY recorded_at DESC LIMIT ?",
            (service_name, limit),
        )
    else:
        rows = _sqlite_rows(
            "SELECT * FROM metrics ORDER BY recorded_at DESC LIMIT ?",
            (limit,),
        )
    for row in rows:
        row["is_healthy"] = bool(row["is_healthy"])
    return rows


def get_recent_incidents(limit: int = 100):
    limit = max(1, min(int(limit), 500))
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("incidents")
            .select("*")
            .neq("service_name", _CONFIG_SYSTEM_SERVICE)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return response.data

    return _sqlite_rows(
        "SELECT * FROM incidents WHERE service_name != ? ORDER BY created_at DESC LIMIT ?",
        (_CONFIG_SYSTEM_SERVICE, limit),
    )


def get_recent_investigations(limit: int = 100):
    limit = max(1, min(int(limit), 500))
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("investigations")
            .select("*")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return _read_investigation_rows(response.data or [])

    return _read_investigation_rows(_sqlite_rows(
        "SELECT * FROM investigations ORDER BY created_at DESC LIMIT ?",
        (limit,),
    ))


def get_incident_investigations(incident_id: str, limit: int = 10):
    limit = max(1, min(int(limit), 100))
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("investigations")
            .select("*")
            .eq("incident_id", incident_id)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return _read_investigation_rows(response.data or [])

    return _read_investigation_rows(_sqlite_rows(
        """SELECT * FROM investigations
        WHERE incident_id = ? ORDER BY created_at DESC LIMIT ?""",
        (incident_id, limit),
    ))


def get_open_incident(service_name: str):
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("incidents")
            .select("*")
            .eq("service_name", service_name)
            .eq("status", "open")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None

    rows = _sqlite_rows(
        """SELECT * FROM incidents
        WHERE service_name = ? AND status = 'open'
        ORDER BY created_at DESC LIMIT 1""",
        (service_name,),
    )
    return rows[0] if rows else None


def save_incident(incident: dict, service_name: str = "target-app"):
    values = {
        "service_name": service_name,
        "incident_type": incident["incident_type"],
        "severity": incident["severity"],
        "description": incident["description"],
        "status": "open",
    }
    if supabase is not None:
        response = _run_supabase_query(lambda client: client.table("incidents").insert(values).execute())
        return response.data[0] if response.data else None

    record = {
        "id": str(uuid.uuid4()),
        **values,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "resolved_at": None,
    }
    with _connection() as connection:
        connection.execute(
            """INSERT INTO incidents
            (id, service_name, incident_type, severity, description, status, created_at, resolved_at)
            VALUES (:id, :service_name, :incident_type, :severity, :description, :status, :created_at, :resolved_at)""",
            record,
        )
    return record


def update_incident(incident_id: str, changes: dict):
    allowed_fields = {"severity", "description", "status", "resolved_at"}
    updates = {key: value for key, value in changes.items() if key in allowed_fields}
    if not updates:
        return []
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("incidents")
            .update(updates)
            .eq("id", incident_id)
            .execute()
        )
        return response.data

    assignments = ", ".join(f"{key} = ?" for key in updates)
    with _connection() as connection:
        cursor = connection.execute(
            f"UPDATE incidents SET {assignments} WHERE id = ?",
            (*updates.values(), incident_id),
        )
        return [{"id": incident_id}] if cursor.rowcount else []


def resolve_incident(incident_id: str):
    return update_incident(incident_id, {
        "status": "resolved",
        "resolved_at": datetime.now(timezone.utc).isoformat(),
    })


def get_incident(incident_id: str):
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("incidents")
            .select("*")
            .eq("id", incident_id)
            .limit(1)
            .execute()
        )
        return response.data[0] if response.data else None

    rows = _sqlite_rows(
        "SELECT * FROM incidents WHERE id = ? LIMIT 1",
        (incident_id,),
    )
    return rows[0] if rows else None


def save_investigation(incident_id: str, report: dict):
    values = {
        "incident_id": incident_id,
        "model_used": report.get("model_used"),
        "summary": report.get("summary"),
        "root_cause": report.get("root_cause"),
        "confidence": report.get("confidence"),
        "report": report,
    }
    if supabase is not None:
        response = _run_supabase_query(lambda client: client.table("investigations").insert(values).execute())
        return _read_investigation_rows(response.data or [])

    record = {
        "id": str(uuid.uuid4()),
        **values,
        "report": json.dumps(report, default=str),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    with _connection() as connection:
        connection.execute(
            """INSERT INTO investigations
            (id, incident_id, model_used, summary, root_cause, confidence, report, created_at)
            VALUES (:id, :incident_id, :model_used, :summary, :root_cause, :confidence, :report, :created_at)""",
            record,
        )
    record["report"] = report
    return [record]


def get_investigation(investigation_id: str):
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("investigations")
            .select("*")
            .eq("id", investigation_id)
            .limit(1)
            .execute()
        )
        rows = _read_investigation_rows(response.data or [])
        return rows[0] if rows else None

    rows = _read_investigation_rows(_sqlite_rows(
        "SELECT * FROM investigations WHERE id = ? LIMIT 1",
        (investigation_id,),
    ))
    return rows[0] if rows else None


def update_investigation(investigation_id: str, report: dict):
    if supabase is not None:
        response = _run_supabase_query(
            lambda client: client.table("investigations")
            .update({"report": report})
            .eq("id", investigation_id)
            .execute()
        )
        return _read_investigation_rows(response.data or [])

    serialized = json.dumps(report, default=str)
    with _connection() as connection:
        cursor = connection.execute(
            "UPDATE investigations SET report = ? WHERE id = ?",
            (serialized, investigation_id),
        )
        return [{"id": investigation_id}] if cursor.rowcount else []


def _config_row_uuid(config_key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://seesaw.local/config/{config_key}"))


def _parse_config_json(raw) -> dict | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _get_supabase_compat_config(config_key: str) -> dict | None:
    row_id = _config_row_uuid(config_key)
    response = _run_supabase_query(
        lambda client: client.table("incidents")
        .select("description")
        .eq("id", row_id)
        .eq("service_name", _CONFIG_SYSTEM_SERVICE)
        .limit(1)
        .execute()
    )
    rows = response.data or []
    if not rows:
        return None
    return _parse_config_json(rows[0].get("description"))


def _save_supabase_compat_config(config_key: str, serialized: str, updated_at: str) -> None:
    _run_supabase_query(
        lambda client: client.table("incidents")
        .upsert(
            {
                "id": _config_row_uuid(config_key),
                "service_name": _CONFIG_SYSTEM_SERVICE,
                "incident_type": config_key,
                "severity": "low",
                "status": "resolved",
                "description": serialized,
                "resolved_at": updated_at,
            },
            on_conflict="id",
        )
        .execute()
    )


def get_config_storage_status() -> dict[str, str | None]:
    return {
        "config_storage_backend": config_storage_backend if supabase is not None else "sqlite",
        "config_storage_note": config_storage_note,
    }


def get_app_config(config_key: str = "sentinel_config") -> dict | None:
    global config_storage_backend, config_storage_note
    if supabase is not None:
        try:
            response = _run_supabase_query(
                lambda client: client.table("sentinel_config")
                .select("config_json")
                .eq("config_key", config_key)
                .limit(1)
                .execute()
            )
            config_storage_backend = "supabase"
            config_storage_note = None
            rows = response.data or []
            if rows:
                return _parse_config_json(rows[0].get("config_json"))
            # Migrate compat config if sentinel_config table was recently created
            try:
                compat = _get_supabase_compat_config(config_key)
                if compat is not None:
                    save_app_config(compat, config_key=config_key)
                    return compat
            except Exception:
                pass
            return None
        except Exception as error:
            if _is_missing_table_error(error):
                try:
                    compat = _get_supabase_compat_config(config_key)
                    config_storage_backend = "supabase"
                    config_storage_note = _COMPAT_STORAGE_NOTE
                    return compat
                except Exception as compat_error:
                    logger.warning(
                        "Failed reading '%s' from Supabase compat store (%s); falling back to SQLite.",
                        config_key,
                        compat_error,
                    )
                    config_storage_backend = "sqlite"
                    config_storage_note = f"Supabase config read fallback ({compat_error}); using SQLite."
            else:
                logger.warning("Failed reading '%s' from Supabase (%s); falling back to SQLite.", config_key, error)
                config_storage_backend = "sqlite"
                config_storage_note = f"Supabase config read fallback ({error}); using SQLite."

    _ensure_sqlite_config_table()
    rows = _sqlite_rows(
        "SELECT config_json FROM sentinel_config WHERE config_key = ? LIMIT 1",
        (config_key,),
    )
    if not rows:
        return None
    return _parse_config_json(rows[0].get("config_json"))


def save_app_config(data: dict, config_key: str = "sentinel_config") -> bool:
    global config_storage_backend, config_storage_note
    serialized = json.dumps(data, default=str)
    payload_obj = json.loads(serialized)
    updated_at = datetime.now(timezone.utc).isoformat()

    saved_remote = False
    if supabase is not None:
        try:
            _run_supabase_query(
                lambda client: client.table("sentinel_config")
                .upsert(
                    {
                        "config_key": config_key,
                        "config_json": payload_obj,
                        "updated_at": updated_at,
                    },
                    on_conflict="config_key",
                )
                .execute()
            )
            config_storage_backend = "supabase"
            config_storage_note = None
            saved_remote = True
        except Exception as error:
            if _is_missing_table_error(error):
                try:
                    _save_supabase_compat_config(config_key, serialized, updated_at)
                    config_storage_backend = "supabase"
                    config_storage_note = _COMPAT_STORAGE_NOTE
                    saved_remote = True
                except Exception as compat_error:
                    logger.warning(
                        "Failed saving '%s' to Supabase compat store (%s); persisting to SQLite fallback.",
                        config_key,
                        compat_error,
                    )
                    config_storage_backend = "sqlite"
                    config_storage_note = f"Supabase config write fallback ({compat_error}); saved to SQLite."
            else:
                logger.warning("Failed saving '%s' to Supabase (%s); persisting to SQLite fallback.", config_key, error)
                config_storage_backend = "sqlite"
                config_storage_note = f"Supabase config write fallback ({error}); saved to SQLite."

    _ensure_sqlite_config_table()
    with _connection() as connection:
        connection.execute(
            """INSERT INTO sentinel_config (config_key, config_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(config_key) DO UPDATE SET
                config_json = excluded.config_json,
                updated_at = excluded.updated_at""",
            (config_key, serialized, updated_at),
        )
    return saved_remote or True
