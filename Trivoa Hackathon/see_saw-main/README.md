# Project Sentinel

Sentinel monitors a configured target application and provides live health checks, Prometheus metric history, recent target logs, threshold-based incident detection, AI-assisted root-cause investigation, human-approved recovery execution with health verification, and an operational audit stream.

## Prerequisites

- **Python 3.12+** (tested on Python 3.13)
- **Node.js & npm**

## Configuration

### 1. Backend environment (`.env`)

Copy `.env.example` to `.env` in the project root and configure your values:

```powershell
Copy-Item .env.example .env
```

Supported variables:

- `SENTINEL_ADMIN_USER`, `SENTINEL_ADMIN_PASSWORD`, and `SENTINEL_AUTH_SECRET`: Optional operator login credentials and signing secret (defaults to `admin` / `sentinel-admin` for local demos when `SENTINEL_ADMIN_PASSWORD` is omitted).
- `TARGET_URL`: Live target application exposing `/health`, `/metrics`, `/logs/recent`, and `/recovery/execute` (e.g. `https://dont-trust-api.onrender.com`). Can also be configured in the unified **Connections & Keys** UI after login.
- `TARGET_SERVICE_NAME`: Optional service display name override (defaults to the `TARGET_URL` hostname).
- `ADAPTION_API_KEY`: Enables AI root-cause investigation via Adaption. Without it, Sentinel produces a clearly labeled `live-evidence-summary` using live health, metrics, and logs.
- `LLM_PRIMARY_MODEL` and `LLM_FALLBACK_MODEL`: Optional Adaption models (defaults: `glm-5.2` and `deepseek-v4-flash`).
- `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`: Optional hosted persistence. Use the Supabase project base URL (`https://<project-ref>.supabase.co`) and a server-side **secret / `service_role` key** (not a `sb_publishable_...` anon key unless table permissions are explicitly granted). If omitted or inaccessible, Sentinel automatically falls back to local SQLite at `sentinel-backend\sentinel.db` and surfaces the fallback reason on the **Settings** page.
- `RECOVERY_TOKEN`: Optional Bearer token sent in the `Authorization` header when calling `{TARGET_URL}/recovery/execute`.
- `RENDER_API_KEY` & `RENDER_SERVICE_ID`: Optional Render REST API credentials for inspecting deploys, restarting, redeploying, or rolling back Render services.
- `VERCEL_TOKEN`, `VERCEL_PROJECT_ID`, and `VERCEL_TEAM_ID`: Optional Vercel REST API credentials for inspecting deployments, redeploying, or rolling back Vercel deployments.
- `GITHUB_TOKEN`, `GITHUB_REPO`, and `GITHUB_BASE_BRANCH`: Optional GitHub repository integration allowing the AI agent to inspect code, commit a fix on a branch, and open a Pull Request.
- `SUPABASE_ACCESS_TOKEN`: Optional Supabase Management API token for project health diagnostics.
- `CPU_WARNING` (`85`), `CPU_CRITICAL` (`95`), `LATENCY_WARNING` (`1000` ms), `LATENCY_CRITICAL` (`3000` ms): Optional anomaly detection thresholds.

### 2. Frontend environment (`sentinel-frontend\.env`)

Copy `sentinel-frontend\.env.example` to `sentinel-frontend\.env`:

```powershell
Copy-Item sentinel-frontend\.env.example sentinel-frontend\.env
```

Set `VITE_API_BASE_URL` to match the backend host and port (default `http://127.0.0.1:8000`).

## Run Locally

### 1. Start the backend

From the project root:

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r sentinel-backend\requirements.txt

```powershell
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

> **Port conflict note:** If port `8000` or `5173` is already used by another local service (for example, a local target app), run the backend on another port such as `--port 8001` and update `VITE_API_BASE_URL=http://127.0.0.1:8001` in `sentinel-frontend\.env` before starting the frontend.

### 2. Start the frontend

In a second terminal:

```powershell
cd sentinel-frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open the URL printed by Vite (typically `http://127.0.0.1:5173`, or the next available port such as `http://127.0.0.1:5174` if `5173` is occupied).

## Verification & Checks

Run the backend test suite from the project root:

```powershell
python -m pytest -v
```

Run frontend linting and production build from `sentinel-frontend`:

```powershell
cd sentinel-frontend
npm run lint
npm run build
```

## Autonomous Self-Healing & Approval Guardrails

When `auto_heal_enabled` is turned on in **Settings** (and `ADAPTION_API_KEY` is configured), Sentinel automatically runs an AI investigation when a new incident opens:

- **Auto-heal actions** (configurable per action in **Settings → Self-healing policy & permissions**, defaulting to `reduce_cpu_load`, `target_reconcile`, `render_restart`, and `github_create_pr`) execute autonomously and verify recovery via health checks or Pull Request creation.
- **Permission-gated actions** (defaulting to `restart_service`, `render_redeploy`, `render_rollback`, `vercel_redeploy`, `vercel_rollback`, `supabase_reconcile`, and `mcp_tool`) pause in `awaiting_approval` until an operator clicks **Approve & execute** on the **Recovery Actions** page (or calls `POST /recovery/{investigation_id}/approve`).
- **External MCP servers** (HTTP Streamable or stdio) can also be added and tested on the **Settings** page.

## API Endpoints

- `POST /auth/login`, `GET /auth/info`, `GET /auth/me` — Operator sign-in and session verification
- `GET /status` — Latest in-memory monitoring sample
- `GET /services` — Live target health check combined with latest metrics
- `GET /metrics` — Recent persisted metric samples (`limit` 1–500)
- `GET /logs` — Proxied recent request logs from `{TARGET_URL}/logs/recent`
- `GET /incidents` — Recorded incidents (`limit` 1–500)
- `POST /incidents/{incident_id}/investigate` — Run AI or live-evidence investigation
- `GET /incidents/{incident_id}/investigations` — Saved investigations for an incident
- `GET /recovery` — Recommended recovery actions and execution/verification status
- `POST /recovery/{investigation_id}/approve` — Explicitly approve, execute, and verify recovery
- `GET /audit` — Merged operational timeline (incidents, investigations, recovery executions)
- `GET /settings` — Runtime configuration, monitored targets, thresholds, healing policy, masked integration status, and MCP servers
- `PUT /settings/connections`, `POST /settings/complete-setup` — Save all website URLs and platform API keys in one step
- `POST /settings/targets` — Add or update a Render API or Vercel web target URL
- `DELETE /settings/targets/{target_id}` — Remove a monitored target URL
- `PUT /settings/thresholds` — Update CPU and latency warning/critical limits live
- `PUT /settings/healing-policy` — Toggle automatic self-healing, cooldown, and per-action permissions
- `PUT /settings/integrations` — Save Render, Vercel, GitHub, and Supabase integration keys/IDs securely
- `POST /settings/mcp-servers`, `DELETE /settings/mcp-servers/{server_id}`, `POST /settings/mcp-servers/{server_id}/discover` — Configure and test external MCP servers
- `GET /integrations/env-audit` — Audit Render & Vercel environment variables (and repo `.env.example`) for misconfigurations
