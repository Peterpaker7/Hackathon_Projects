-- SeeSaw database schema for Supabase Postgres
-- Run this in Supabase SQL Editor if auto-creation via Supabase Access Token is not enabled.

CREATE TABLE IF NOT EXISTS public.metrics (
    id BIGSERIAL PRIMARY KEY,
    service_name TEXT NOT NULL,
    cpu_percent DOUBLE PRECISION,
    memory_mb DOUBLE PRECISION,
    p95_latency_ms DOUBLE PRECISION,
    monitoring_latency_ms DOUBLE PRECISION,
    is_healthy BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

CREATE TABLE IF NOT EXISTS public.incidents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    service_name TEXT NOT NULL,
    incident_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    description TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now()),
    resolved_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS public.investigations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id UUID NOT NULL,
    model_used TEXT,
    summary TEXT,
    root_cause TEXT,
    confidence DOUBLE PRECISION,
    report JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

CREATE TABLE IF NOT EXISTS public.sentinel_config (
    config_key TEXT PRIMARY KEY,
    config_json JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

NOTIFY pgrst, 'reload schema';
