"""Production PostgreSQL + pgvector adapter and unified local/vector semantic memory service."""

import hashlib
import json
import math
from pathlib import Path

from app.kernel.storage import KernelStore, new_uuid, utc_iso


def deterministic_hash_embedding(text: str, dims: int = 32) -> list[float]:
    """Local zero-dependency normalized trigram-hash embedding for offline semantic search tests."""
    vec = [0.0] * dims
    cleaned = " ".join(text.lower().split())
    if not cleaned:
        return vec
    padded = f" {cleaned} "
    for i in range(max(1, len(padded) - 2)):
        trigram = padded[i : i + 3]
        digest = hashlib.blake2b(trigram.encode("utf-8"), digest_size=4).digest()
        idx = int.from_bytes(digest, "big") % dims
        vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between equal-length vectors."""
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return round(dot / (na * nb), 6)


class VectorMemoryService:
    """Semantic vector memory backed by SQLite JSON locally or pgvector `<=>` in PostgreSQL."""

    def __init__(self, store: KernelStore) -> None:
        self.store = store

    def upsert_chunk(
        self, entity_id: str, chunk_key: str, content: str, embedding: list[float] | None = None
    ) -> None:
        vec = embedding or deterministic_hash_embedding(content)
        self.store.conn.execute(
            """
            INSERT INTO entity_embeddings (id, entity_id, chunk_key, content, embedding_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(entity_id, chunk_key) DO UPDATE SET
                content = excluded.content,
                embedding_json = excluded.embedding_json
            """,
            (new_uuid(), entity_id, chunk_key, content, json.dumps(vec), utc_iso()),
        )
        self.store.conn.commit()

    def search_similar(
        self, query_text: str, *, entity_type: str | None = None, top_k: int = 5
    ) -> list[dict]:
        q_vec = deterministic_hash_embedding(query_text)
        sql = """
            SELECT ee.entity_id, ee.chunk_key, ee.content, ee.embedding_json,
                   e.entity_type, e.canonical_key, e.display_name
            FROM entity_embeddings ee
            JOIN entities e ON e.id = ee.entity_id
        """
        params: list[object] = []
        if entity_type:
            sql += " WHERE e.entity_type = ?"
            params.append(entity_type)
        rows = self.store.conn.execute(sql, params).fetchall()
        scored: list[dict] = []
        for r in rows:
            vec = json.loads(r["embedding_json"])
            sim = cosine_similarity(q_vec, vec)
            scored.append(
                {
                    "entity_id": str(r["entity_id"]),
                    "entity_type": str(r["entity_type"]),
                    "canonical_key": str(r["canonical_key"]),
                    "display_name": r["display_name"],
                    "chunk_key": str(r["chunk_key"]),
                    "content": str(r["content"]),
                    "similarity": sim,
                }
            )
        scored.sort(key=lambda item: item["similarity"], reverse=True)
        return scored[:top_k]


class PostgresKernelStore:
    """Async PostgreSQL 16 + pgvector backend using asyncpg (Phase R4 production deployment)."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._pool = None

    async def connect(self) -> None:
        import asyncpg  # lazy import so local zero-dependency tests stay unaffected

        self._pool = await asyncpg.create_pool(dsn=self.dsn, min_size=2, max_size=10)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def apply_migrations(self, sql_path: str | Path | None = None) -> None:
        assert self._pool is not None, "Call connect() before apply_migrations()"
        target = Path(sql_path) if sql_path else (
            Path(__file__).resolve().parents[2] / "migrations" / "001_postgres_kernel.sql"
        )
        ddl = target.read_text(encoding="utf-8")
        async with self._pool.acquire() as conn:
            await conn.execute(ddl)

    async def search_similar_pgvector(
        self, query_embedding: list[float], top_k: int = 5
    ) -> list[dict]:
        """Execute native pgvector cosine similarity query (<=>)."""
        assert self._pool is not None, "Call connect() before querying"
        vec_literal = "[" + ",".join(str(x) for x in query_embedding) + "]"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT ee.entity_id::text, ee.chunk_key, ee.content,
                       1 - (ee.embedding <=> $1::vector) AS similarity
                FROM entity_embeddings ee
                ORDER BY ee.embedding <=> $1::vector
                LIMIT $2
                """,
                vec_literal,
                top_k,
            )
        return [dict(r) for r in rows]
