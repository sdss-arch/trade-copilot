"""Kernel 1: Extensible Entity Ontology, Triple Memory & Immutable Signal Event Ledger."""

from datetime import datetime, timedelta, timezone
import json
from typing import Literal
from pydantic import BaseModel, Field

from app.kernel.storage import KernelStore, new_uuid, utc_iso

MemoryKind = Literal["HARD_FACT", "EPISODIC", "PROCEDURAL"]


class EntityRecord(BaseModel):
    id: str
    entity_type: str
    canonical_key: str
    display_name: str | None = None
    attributes: dict = Field(default_factory=dict)
    priority_tier: str = "C"
    ttl_expires_at: str | None = None
    created_at: str
    updated_at: str


class RelationRecord(BaseModel):
    id: str
    source_id: str
    target_id: str
    relation_type: str
    attributes: dict = Field(default_factory=dict)
    weight: float = 1.0
    evidence_event_id: str | None = None


class MemoryFactRecord(BaseModel):
    id: str
    entity_id: str
    memory_kind: MemoryKind
    fact_key: str
    fact_value: str
    confidence: float = 1.0
    provenance_url: str | None = None
    ttl_expires_at: str | None = None


class SignalEventRecord(BaseModel):
    id: str
    entity_id: str | None = None
    signal_type: str
    payload: dict = Field(default_factory=dict)
    signal_strength: float = 0.5
    idempotency_key: str | None = None
    occurred_at: str
    expires_at: str | None = None


class OntologyService:
    """Unified graph, triple-memory, signal ledger, and suppression operations."""

    def __init__(self, store: KernelStore) -> None:
        self.store = store

    def upsert_entity(
        self,
        entity_type: str,
        canonical_key: str,
        *,
        display_name: str | None = None,
        attributes: dict | None = None,
        priority_tier: str | None = None,
        ttl_days: int | None = None,
    ) -> EntityRecord:
        """Create or merge attributes into a canonical entity."""
        now_dt = datetime.now(timezone.utc)
        now = utc_iso(now_dt)
        ttl_iso = utc_iso(now_dt + timedelta(days=ttl_days)) if ttl_days is not None else None
        norm_key = canonical_key.strip().lower()

        row = self.store.conn.execute(
            "SELECT * FROM entities WHERE entity_type = ? AND canonical_key = ?",
            (entity_type, norm_key),
        ).fetchone()

        if row:
            existing_attrs = json.loads(row["attributes"] or "{}")
            merged_attrs = {**existing_attrs, **(attributes or {})}
            new_name = display_name if display_name is not None else row["display_name"]
            new_tier = priority_tier if priority_tier is not None else row["priority_tier"]
            new_ttl = ttl_iso if ttl_iso is not None else row["ttl_expires_at"]
            self.store.conn.execute(
                """
                UPDATE entities
                SET display_name = ?, attributes = ?, priority_tier = ?,
                    ttl_expires_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_name, self.store.json_dumps(merged_attrs), new_tier, new_ttl, now, row["id"]),
            )
            self.store.conn.commit()
            return self.get_entity(str(row["id"]))  # type: ignore[return-value]

        eid = new_uuid()
        self.store.conn.execute(
            """
            INSERT INTO entities (
                id, entity_type, canonical_key, display_name, attributes,
                priority_tier, ttl_expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                entity_type,
                norm_key,
                display_name,
                self.store.json_dumps(attributes or {}),
                priority_tier or "C",
                ttl_iso,
                now,
                now,
            ),
        )
        self.store.conn.commit()
        return self.get_entity(eid)  # type: ignore[return-value]

    def get_entity(self, entity_id: str) -> EntityRecord | None:
        row = self.store.conn.execute("SELECT * FROM entities WHERE id = ?", (entity_id,)).fetchone()
        return self._row_to_entity(row) if row else None

    def get_entity_by_key(self, entity_type: str, canonical_key: str) -> EntityRecord | None:
        row = self.store.conn.execute(
            "SELECT * FROM entities WHERE entity_type = ? AND canonical_key = ?",
            (entity_type, canonical_key.strip().lower()),
        ).fetchone()
        return self._row_to_entity(row) if row else None

    def list_entities(self, entity_type: str | None = None, limit: int = 500) -> list[EntityRecord]:
        if entity_type:
            rows = self.store.conn.execute(
                "SELECT * FROM entities WHERE entity_type = ? ORDER BY updated_at DESC LIMIT ?",
                (entity_type, limit),
            ).fetchall()
        else:
            rows = self.store.conn.execute(
                "SELECT * FROM entities ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_entity(r) for r in rows]

    def link_relation(
        self,
        source_id: str,
        target_id: str,
        relation_type: str,
        *,
        attributes: dict | None = None,
        weight: float = 1.0,
        evidence_event_id: str | None = None,
    ) -> RelationRecord:
        now = utc_iso()
        existing = self.store.conn.execute(
            """
            SELECT * FROM entity_relations
            WHERE source_id = ? AND target_id = ? AND relation_type = ?
            """,
            (source_id, target_id, relation_type),
        ).fetchone()
        if existing:
            merged = {**json.loads(existing["attributes"] or "{}"), **(attributes or {})}
            self.store.conn.execute(
                """
                UPDATE entity_relations
                SET attributes = ?, weight = ?, evidence_event_id = COALESCE(?, evidence_event_id)
                WHERE id = ?
                """,
                (self.store.json_dumps(merged), weight, evidence_event_id, existing["id"]),
            )
            self.store.conn.commit()
            rid = str(existing["id"])
        else:
            rid = new_uuid()
            self.store.conn.execute(
                """
                INSERT INTO entity_relations (
                    id, source_id, target_id, relation_type, attributes,
                    weight, evidence_event_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    source_id,
                    target_id,
                    relation_type,
                    self.store.json_dumps(attributes or {}),
                    weight,
                    evidence_event_id,
                    now,
                ),
            )
            self.store.conn.commit()
        row = self.store.conn.execute("SELECT * FROM entity_relations WHERE id = ?", (rid,)).fetchone()
        return RelationRecord(
            id=str(row["id"]),
            source_id=str(row["source_id"]),
            target_id=str(row["target_id"]),
            relation_type=str(row["relation_type"]),
            attributes=json.loads(row["attributes"] or "{}"),
            weight=float(row["weight"]),
            evidence_event_id=row["evidence_event_id"],
        )

    def list_relations(
        self,
        entity_id: str,
        *,
        direction: Literal["outgoing", "incoming", "both"] = "both",
        relation_type: str | None = None,
    ) -> list[RelationRecord]:
        clauses: list[str] = []
        params: list[object] = []
        if direction == "outgoing":
            clauses.append("source_id = ?")
            params.append(entity_id)
        elif direction == "incoming":
            clauses.append("target_id = ?")
            params.append(entity_id)
        else:
            clauses.append("(source_id = ? OR target_id = ?)")
            params.extend([entity_id, entity_id])
        if relation_type:
            clauses.append("relation_type = ?")
            params.append(relation_type)

        rows = self.store.conn.execute(
            f"SELECT * FROM entity_relations WHERE {' AND '.join(clauses)}", params
        ).fetchall()
        return [
            RelationRecord(
                id=str(r["id"]),
                source_id=str(r["source_id"]),
                target_id=str(r["target_id"]),
                relation_type=str(r["relation_type"]),
                attributes=json.loads(r["attributes"] or "{}"),
                weight=float(r["weight"]),
                evidence_event_id=r["evidence_event_id"],
            )
            for r in rows
        ]

    def put_fact(
        self,
        entity_id: str,
        memory_kind: MemoryKind,
        fact_key: str,
        fact_value: str,
        *,
        confidence: float = 1.0,
        provenance_url: str | None = None,
        ttl_days: int | None = None,
    ) -> MemoryFactRecord:
        now_dt = datetime.now(timezone.utc)
        now = utc_iso(now_dt)
        ttl_iso = utc_iso(now_dt + timedelta(days=ttl_days)) if ttl_days is not None else None
        existing = self.store.conn.execute(
            """
            SELECT id FROM memory_facts
            WHERE entity_id = ? AND memory_kind = ? AND fact_key = ?
            """,
            (entity_id, memory_kind, fact_key),
        ).fetchone()
        if existing:
            fid = str(existing["id"])
            self.store.conn.execute(
                """
                UPDATE memory_facts
                SET fact_value = ?, confidence = ?, provenance_url = ?, ttl_expires_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (fact_value, confidence, provenance_url, ttl_iso, now, fid),
            )
        else:
            fid = new_uuid()
            self.store.conn.execute(
                """
                INSERT INTO memory_facts (
                    id, entity_id, memory_kind, fact_key, fact_value,
                    confidence, provenance_url, ttl_expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fid,
                    entity_id,
                    memory_kind,
                    fact_key,
                    fact_value,
                    confidence,
                    provenance_url,
                    ttl_iso,
                    now,
                    now,
                ),
            )
        self.store.conn.commit()
        return MemoryFactRecord(
            id=fid,
            entity_id=entity_id,
            memory_kind=memory_kind,
            fact_key=fact_key,
            fact_value=fact_value,
            confidence=confidence,
            provenance_url=provenance_url,
            ttl_expires_at=ttl_iso,
        )

    def get_facts(
        self,
        entity_id: str,
        *,
        memory_kind: MemoryKind | None = None,
        include_expired: bool = False,
    ) -> list[MemoryFactRecord]:
        now = utc_iso()
        clauses = ["entity_id = ?"]
        params: list[object] = [entity_id]
        if memory_kind:
            clauses.append("memory_kind = ?")
            params.append(memory_kind)
        if not include_expired:
            clauses.append("(ttl_expires_at IS NULL OR ttl_expires_at > ?)")
            params.append(now)

        rows = self.store.conn.execute(
            f"SELECT * FROM memory_facts WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
            params,
        ).fetchall()
        return [
            MemoryFactRecord(
                id=str(r["id"]),
                entity_id=str(r["entity_id"]),
                memory_kind=r["memory_kind"],  # type: ignore[arg-type]
                fact_key=str(r["fact_key"]),
                fact_value=str(r["fact_value"]),
                confidence=float(r["confidence"]),
                provenance_url=r["provenance_url"],
                ttl_expires_at=r["ttl_expires_at"],
            )
            for r in rows
        ]

    def record_signal(
        self,
        entity_id: str | None,
        signal_type: str,
        payload: dict,
        *,
        signal_strength: float = 0.5,
        idempotency_key: str | None = None,
        occurred_at: datetime | None = None,
        ttl_days: int | None = None,
    ) -> tuple[SignalEventRecord, bool]:
        """Append an immutable signal event to the ledger (idempotent by idempotency_key)."""
        if idempotency_key:
            existing = self.store.conn.execute(
                "SELECT * FROM signal_events WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if existing:
                return self._row_to_signal(existing), False

        now_dt = datetime.now(timezone.utc)
        occ_iso = utc_iso(occurred_at or now_dt)
        exp_iso = utc_iso(now_dt + timedelta(days=ttl_days)) if ttl_days is not None else None
        sid = new_uuid()
        self.store.conn.execute(
            """
            INSERT INTO signal_events (
                id, entity_id, signal_type, payload, signal_strength,
                idempotency_key, occurred_at, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                entity_id,
                signal_type,
                self.store.json_dumps(payload),
                signal_strength,
                idempotency_key,
                occ_iso,
                exp_iso,
                utc_iso(now_dt),
            ),
        )
        self.store.conn.commit()
        row = self.store.conn.execute("SELECT * FROM signal_events WHERE id = ?", (sid,)).fetchone()
        return self._row_to_signal(row), True

    def list_active_signals(
        self, entity_id: str, signal_type: str | None = None
    ) -> list[SignalEventRecord]:
        now = utc_iso()
        clauses = ["entity_id = ?", "(expires_at IS NULL OR expires_at > ?)"]
        params: list[object] = [entity_id, now]
        if signal_type:
            clauses.append("signal_type = ?")
            params.append(signal_type)
        rows = self.store.conn.execute(
            f"SELECT * FROM signal_events WHERE {' AND '.join(clauses)} ORDER BY occurred_at DESC",
            params,
        ).fetchall()
        return [self._row_to_signal(r) for r in rows]

    def add_suppression(
        self,
        email_hash: str,
        reason: str,
        *,
        scope: str = "GLOBAL",
        erase_entity_id: str | None = None,
    ) -> None:
        self.store.conn.execute(
            """
            INSERT OR IGNORE INTO suppression_hashes (email_hash, scope, reason, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (email_hash, scope, reason, utc_iso()),
        )
        if erase_entity_id:
            self.store.conn.execute("DELETE FROM entities WHERE id = ?", (erase_entity_id,))
        self.store.conn.commit()

    def is_suppressed(self, email_hash: str, scope: str = "GLOBAL") -> bool:
        row = self.store.conn.execute(
            "SELECT 1 FROM suppression_hashes WHERE email_hash = ? AND scope IN ('GLOBAL', ?)",
            (email_hash, scope),
        ).fetchone()
        return row is not None

    @staticmethod
    def _row_to_entity(row) -> EntityRecord:
        return EntityRecord(
            id=str(row["id"]),
            entity_type=str(row["entity_type"]),
            canonical_key=str(row["canonical_key"]),
            display_name=row["display_name"],
            attributes=json.loads(row["attributes"] or "{}"),
            priority_tier=str(row["priority_tier"]),
            ttl_expires_at=row["ttl_expires_at"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_signal(row) -> SignalEventRecord:
        return SignalEventRecord(
            id=str(row["id"]),
            entity_id=row["entity_id"],
            signal_type=str(row["signal_type"]),
            payload=json.loads(row["payload"] or "{}"),
            signal_strength=float(row["signal_strength"]),
            idempotency_key=row["idempotency_key"],
            occurred_at=str(row["occurred_at"]),
            expires_at=row["expires_at"],
        )
