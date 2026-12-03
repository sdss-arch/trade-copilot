"""Next-generation kernel SQLite backend implementing Ontology, Event Ledger, Durable Workflows & Suppression."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import uuid


def utc_iso(dt: datetime | None = None) -> str:
    """Return ISO-8601 UTC timestamp string."""
    target = dt or datetime.now(timezone.utc)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    return target.isoformat()


def new_uuid() -> str:
    """Generate string UUID."""
    return str(uuid.uuid4())


KERNEL_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS entities (
    id             TEXT PRIMARY KEY,
    entity_type    TEXT NOT NULL,
    canonical_key  TEXT NOT NULL,
    display_name   TEXT,
    attributes     TEXT NOT NULL DEFAULT '{}',
    priority_tier  TEXT DEFAULT 'C',
    ttl_expires_at TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE(entity_type, canonical_key)
);

CREATE TABLE IF NOT EXISTS entity_relations (
    id                TEXT PRIMARY KEY,
    source_id         TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    target_id         TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation_type     TEXT NOT NULL,
    attributes        TEXT NOT NULL DEFAULT '{}',
    weight            REAL DEFAULT 1.0,
    evidence_event_id TEXT,
    valid_from        TEXT,
    valid_to          TEXT,
    created_at        TEXT NOT NULL,
    UNIQUE(source_id, target_id, relation_type)
);

CREATE TABLE IF NOT EXISTS signal_events (
    id              TEXT PRIMARY KEY,
    entity_id       TEXT REFERENCES entities(id) ON DELETE CASCADE,
    signal_type     TEXT NOT NULL,
    payload         TEXT NOT NULL DEFAULT '{}',
    signal_strength REAL DEFAULT 0.5,
    idempotency_key TEXT UNIQUE,
    occurred_at     TEXT NOT NULL,
    expires_at      TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_facts (
    id             TEXT PRIMARY KEY,
    entity_id      TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    memory_kind    TEXT NOT NULL,
    fact_key       TEXT NOT NULL,
    fact_value     TEXT NOT NULL,
    confidence     REAL DEFAULT 1.0,
    provenance_url TEXT,
    ttl_expires_at TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE(entity_id, memory_kind, fact_key)
);

CREATE TABLE IF NOT EXISTS suppression_hashes (
    email_hash TEXT NOT NULL,
    scope      TEXT NOT NULL DEFAULT 'GLOBAL',
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (email_hash, scope)
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id            TEXT PRIMARY KEY,
    workflow_name     TEXT NOT NULL,
    subject_entity_id TEXT REFERENCES entities(id) ON DELETE CASCADE,
    current_node      TEXT NOT NULL,
    state_json        TEXT NOT NULL DEFAULT '{}',
    status            TEXT NOT NULL DEFAULT 'RUNNING',
    interrupt_reason  TEXT,
    required_action   TEXT,
    wake_at           TEXT,
    error_message     TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_checkpoints (
    id                  TEXT PRIMARY KEY,
    run_id              TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    step_seq            INTEGER NOT NULL,
    node_name           TEXT NOT NULL,
    state_snapshot_json TEXT NOT NULL,
    created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_signals (
    id           TEXT PRIMARY KEY,
    run_id       TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    signal_name  TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    consumed_at  TEXT,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entity_embeddings (
    id             TEXT PRIMARY KEY,
    entity_id      TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    chunk_key      TEXT NOT NULL,
    content        TEXT NOT NULL,
    embedding_json TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    UNIQUE(entity_id, chunk_key)
);

CREATE TABLE IF NOT EXISTS sending_domains (
    domain           TEXT PRIMARY KEY,
    pool_tier        TEXT NOT NULL DEFAULT 'new_warmup',
    daily_limit      INTEGER NOT NULL DEFAULT 30,
    sent_today       INTEGER NOT NULL DEFAULT 0,
    total_sent       INTEGER NOT NULL DEFAULT 0,
    total_bounces    INTEGER NOT NULL DEFAULT 0,
    total_complaints INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'HEALTHY',
    last_reset_date  TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signal_events_entity ON signal_events(entity_id, signal_type);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_status ON workflow_runs(status, wake_at);
CREATE INDEX IF NOT EXISTS idx_memory_facts_entity ON memory_facts(entity_id, memory_kind);
"""


class KernelStore:
    """SQLite persistence layer backing the Next-Gen Event-Sourced Kernel."""

    def __init__(self, db_path: str = "./trade_copilot.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(KERNEL_SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    @staticmethod
    def json_dumps(obj: object) -> str:
        return json.dumps(obj, ensure_ascii=False)
