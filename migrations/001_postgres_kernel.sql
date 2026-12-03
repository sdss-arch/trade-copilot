-- Phase R4 Production PostgreSQL 16 + pgvector Kernel Schema
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS entities (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type    VARCHAR(40) NOT NULL,
    canonical_key  VARCHAR(255) NOT NULL,
    display_name   VARCHAR(255),
    attributes     JSONB NOT NULL DEFAULT '{}'::jsonb,
    priority_tier  CHAR(1) NOT NULL DEFAULT 'C',
    ttl_expires_at TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (entity_type, canonical_key)
);

CREATE TABLE IF NOT EXISTS entity_relations (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id         UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    target_id         UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation_type     VARCHAR(50) NOT NULL,
    attributes        JSONB NOT NULL DEFAULT '{}'::jsonb,
    weight            DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    evidence_event_id UUID,
    valid_from        TIMESTAMPTZ,
    valid_to          TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (source_id, target_id, relation_type)
);

CREATE TABLE IF NOT EXISTS signal_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id       UUID REFERENCES entities(id) ON DELETE CASCADE,
    signal_type     VARCHAR(60) NOT NULL,
    payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    signal_strength DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    idempotency_key VARCHAR(255) UNIQUE,
    occurred_at     TIMESTAMPTZ NOT NULL,
    expires_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS memory_facts (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id      UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    memory_kind    VARCHAR(30) NOT NULL,
    fact_key       VARCHAR(255) NOT NULL,
    fact_value     TEXT NOT NULL,
    confidence     DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    provenance_url TEXT,
    ttl_expires_at TIMESTAMPTZ,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (entity_id, memory_kind, fact_key)
);

CREATE TABLE IF NOT EXISTS entity_embeddings (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id  UUID NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    chunk_key  VARCHAR(150) NOT NULL,
    content    TEXT NOT NULL,
    embedding  VECTOR(1536) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (entity_id, chunk_key)
);

CREATE TABLE IF NOT EXISTS suppression_hashes (
    email_hash CHAR(64) NOT NULL,
    scope      VARCHAR(100) NOT NULL DEFAULT 'GLOBAL',
    reason     VARCHAR(50) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (email_hash, scope)
);

CREATE TABLE IF NOT EXISTS sending_domains (
    domain            VARCHAR(255) PRIMARY KEY,
    pool_tier         VARCHAR(30) NOT NULL DEFAULT 'new_warmup',
    daily_limit       INTEGER NOT NULL DEFAULT 30,
    sent_today        INTEGER NOT NULL DEFAULT 0,
    total_sent        INTEGER NOT NULL DEFAULT 0,
    total_bounces     INTEGER NOT NULL DEFAULT 0,
    total_complaints  INTEGER NOT NULL DEFAULT 0,
    status            VARCHAR(20) NOT NULL DEFAULT 'HEALTHY',
    last_reset_date   DATE NOT NULL DEFAULT CURRENT_DATE,
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    workflow_name     VARCHAR(100) NOT NULL,
    subject_entity_id UUID REFERENCES entities(id) ON DELETE CASCADE,
    current_node      VARCHAR(100) NOT NULL,
    state_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    status            VARCHAR(30) NOT NULL DEFAULT 'RUNNING',
    interrupt_reason  TEXT,
    required_action   VARCHAR(100),
    wake_at           TIMESTAMPTZ,
    error_message     TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS workflow_checkpoints (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id              UUID NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    step_seq            INTEGER NOT NULL,
    node_name           VARCHAR(100) NOT NULL,
    state_snapshot_json JSONB NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS workflow_signals (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id       UUID NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    signal_name  VARCHAR(100) NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    consumed_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_signal_events_entity ON signal_events(entity_id, signal_type);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_status ON workflow_runs(status, wake_at);
CREATE INDEX IF NOT EXISTS idx_memory_facts_entity ON memory_facts(entity_id, memory_kind);
CREATE INDEX IF NOT EXISTS idx_entity_embeddings_vec ON entity_embeddings USING hnsw (embedding vector_cosine_ops);
