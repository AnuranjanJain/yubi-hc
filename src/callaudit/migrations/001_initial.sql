CREATE TABLE call_revisions (
    id uuid PRIMARY KEY,
    source text NOT NULL,
    call_id text NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    payload_hash bytea NOT NULL,
    payload jsonb NOT NULL,
    initial_policy text NOT NULL,
    UNIQUE (source, call_id, revision)
);

CREATE TABLE audits (
    id uuid PRIMARY KEY,
    revision_id uuid NOT NULL REFERENCES call_revisions(id),
    policy_version text NOT NULL,
    state text NOT NULL DEFAULT 'PENDING'
        CHECK (state IN ('PENDING', 'RUNNING', 'RETRY_WAIT', 'SUCCEEDED', 'FAILED')),
    verdict text CHECK (verdict IN ('PASS', 'VIOLATION', 'REVIEW_REQUIRED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    lease_until timestamptz,
    claim_token uuid,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    error_code text,
    UNIQUE (revision_id, policy_version),
    CHECK ((state = 'SUCCEEDED') = (verdict IS NOT NULL)),
    CHECK ((state = 'RUNNING') = (claim_token IS NOT NULL AND lease_until IS NOT NULL))
);

CREATE INDEX audits_available_idx ON audits (available_at, id)
    WHERE state IN ('PENDING', 'RETRY_WAIT');
CREATE INDEX audits_expiring_idx ON audits (lease_until, id) WHERE state = 'RUNNING';
CREATE INDEX audits_recent_idx ON audits (created_at DESC, id DESC);
CREATE INDEX audits_verdict_idx ON audits (verdict, created_at DESC, id DESC)
    WHERE verdict IS NOT NULL;

CREATE TABLE findings (
    audit_id uuid NOT NULL REFERENCES audits(id),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    item jsonb NOT NULL,
    PRIMARY KEY (audit_id, ordinal)
);
