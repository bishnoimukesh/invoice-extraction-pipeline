-- One document has one job. Every try at a job is one attempt. A finished job has one extraction.
CREATE TABLE IF NOT EXISTS documents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sha256 text NOT NULL UNIQUE,
    filename text NOT NULL,
    suffix text NOT NULL,
    size_bytes bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS jobs (
    id bigserial PRIMARY KEY,
    document_id uuid NOT NULL UNIQUE REFERENCES documents (id),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'done', 'failed')),
    attempts int NOT NULL DEFAULT 0,
    max_attempts int NOT NULL DEFAULT 4,
    run_after timestamptz NOT NULL DEFAULT now(),
    lease_token uuid,
    lease_until timestamptz,
    last_error text
);
CREATE INDEX IF NOT EXISTS jobs_waiting ON jobs (run_after) WHERE state IN ('queued', 'running');

CREATE TABLE IF NOT EXISTS attempts (
    lease_token uuid PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES jobs (id),
    method text NOT NULL,
    outcome text NOT NULL DEFAULT 'running',
    error text,
    -- Holds the highest possible cost until the real one is known. If a worker dies it stays,
    -- because the call may have been billed.
    cost_usd double precision NOT NULL DEFAULT 0,
    input_tokens bigint NOT NULL DEFAULT 0,
    output_tokens bigint NOT NULL DEFAULT 0,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS attempts_by_time ON attempts (started_at);
CREATE INDEX IF NOT EXISTS attempts_by_job ON attempts (job_id);

CREATE TABLE IF NOT EXISTS extractions (
    job_id bigint PRIMARY KEY REFERENCES jobs (id),
    method text NOT NULL,
    fields jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('approved', 'needs_review')),
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
-- Databases made before review existed.
ALTER TABLE extractions ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'needs_review';
ALTER TABLE extractions ADD COLUMN IF NOT EXISTS reason text NOT NULL DEFAULT 'made before scoring';
-- The rows and whether they were trusted. Null when line items were not read.
ALTER TABLE extractions ADD COLUMN IF NOT EXISTS items jsonb;

-- What a person decided. The machine's own output is never changed, so the two can be compared.
-- A document can be reviewed again; the newest review counts.
CREATE TABLE IF NOT EXISTS reviews (
    id bigserial PRIMARY KEY,
    job_id bigint NOT NULL REFERENCES jobs (id),
    fields jsonb NOT NULL,
    changed text[] NOT NULL,
    seconds double precision,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS reviews_by_job ON reviews (job_id, id DESC);
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS items jsonb;
