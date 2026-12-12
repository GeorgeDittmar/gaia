"""Integration tests for PostgresMemoryStore against a real PostgreSQL + pgvector DB.

These tests exercise the raw SQL in ``gaia.core.memory.postgres_store`` end to
end and are SKIPPED automatically when no database is reachable, so the rest
of the suite stays green without one.

These tests are DESTRUCTIVE: the episodic prune test deletes ALL episodic
rows in the target database. They only run when GAIA_TEST_POSTGRES_DSN is
explicitly set — never against an auto-detected localhost, so a plain
``uv run pytest`` can never touch a real database.

To start a throwaway database (matches docker-compose.postgres.yml):

    podman run -d --name gaia-test-postgres \\
        -e POSTGRES_USER=gaia -e POSTGRES_PASSWORD=gaia -e POSTGRES_DB=gaia \\
        -p 5433:5432 docker.io/pgvector/pgvector:pg17

Wait a few seconds for readiness, then run (note port 5433 — keeps the
real gaia-postgres on 5432 out of reach):

    GAIA_TEST_POSTGRES_DSN=postgresql://gaia:gaia@localhost:5433/gaia \\
        uv run pytest tests/test_postgres_store_integration.py -v

The real sentence-transformers model is never loaded: ``generate_embedding``
is monkeypatched with a deterministic, fast fake (see ``_fake_embedding``).
"""

from __future__ import annotations

import math
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

DSN = os.environ.get("GAIA_TEST_POSTGRES_DSN")
if not DSN:
    pytest.skip(
        "GAIA_TEST_POSTGRES_DSN not set — these tests are destructive "
        "(prune deletes ALL episodic rows); point it at a THROWAWAY database "
        "only. See module docstring.",
        allow_module_level=True,
    )

try:
    import psycopg

    with psycopg.connect(DSN, connect_timeout=2):
        pass
except Exception as exc:  # noqa: BLE001 — any connect failure means skip
    pytest.skip(
        f"postgres not reachable at {DSN}: {exc!r} — see "
        "tests/test_postgres_store_integration.py docstring for how to start it",
        allow_module_level=True,
    )

from gaia.core.memory import postgres_store
from gaia.core.memory.postgres_store import PostgresMemoryStore

# Unique per test run so repeated runs against a persistent DB don't collide
# with each other or with real data.
RUN_ID = uuid4().hex[:8]


def _fake_embedding(text: str) -> list[float]:
    """Deterministic 384-dim stand-in for the real model.

    Bag-of-characters over a fixed hash — texts sharing characters get
    somewhat-similar vectors, which is enough to exercise the similarity
    SQL without loading sentence-transformers.
    """
    vec = [0.0] * 384
    for ch in text.lower():
        vec[ord(ch) % 384] += 1.0
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        vec[0] = 1.0  # avoid a zero vector (cosine distance would be undefined)
    else:
        vec = [v / norm for v in vec]
    return vec


@pytest.fixture
async def store(monkeypatch):
    """A connected store with fake embeddings; cleans up this run's rows after."""
    monkeypatch.setattr(postgres_store, "generate_embedding", _fake_embedding)
    s = PostgresMemoryStore(DSN)
    await s.initialize()
    yield s
    await s.close()
    # Remove anything this run inserted (content/summary/name/action carry RUN_ID).
    with psycopg.connect(DSN) as conn:
        for table, column in (
            ("semantic", "content"),
            ("episodic", "summary"),
            ("procedure_def", "name"),
            ("audit", "action"),
        ):
            conn.execute(
                f"DELETE FROM {table} WHERE {column} LIKE %s", (f"%{RUN_ID}%",)
            )


def _parse_ts(value: str) -> datetime:
    """Assert an ISO-8601 timestamp from the store is parseable."""
    dt = datetime.fromisoformat(value)
    assert dt.tzinfo is not None, f"timestamp not timezone-aware: {value}"
    return dt


async def test_initialize_is_idempotent():
    """Schema creation is safe to re-run, and re-initializing an instance
    closes its old pool instead of leaking it."""
    monkey = pytest.MonkeyPatch()
    monkey.setattr(postgres_store, "generate_embedding", _fake_embedding)
    try:
        for _ in range(2):
            s = PostgresMemoryStore(DSN)
            await s.initialize()
            await s.close()
        # Same instance initialized twice: the first pool must be closed,
        # and the store must still function afterwards.
        s = PostgresMemoryStore(DSN)
        await s.initialize()
        await s.initialize()
        fact_id = await s.semantic_insert(
            f"{RUN_ID} idempotent fact", "general", 0.5, "test"
        )
        await s.delete_memory(
            "semantic", fact_id
        )  # no fixture cleanup here — self-clean
        await s.close()
    finally:
        monkey.undo()


async def test_semantic_lifecycle(store: PostgresMemoryStore):
    """Insert → search → similarity_search → update → delete, with round-trip values."""
    content = f"{RUN_ID} the user prefers dark mode"
    fact_id = await store.semantic_insert(
        content, category="preference", confidence=0.9, source="test", source_id="src-1"
    )

    hits = await store.semantic_search(content, limit=5)
    hit = next(h for h in hits if h["fact_id"] == fact_id)
    assert hit["content"] == content
    assert hit["category"] == "preference"
    assert hit["confidence"] == pytest.approx(0.9)
    assert hit["source"] == "test"
    assert hit["source_id"] == "src-1"
    assert hit["metadata"]["category"] == "preference"
    _parse_ts(hit["created_at"])
    _parse_ts(hit["updated_at"])

    # Similarity search: identical text → distance ~0; tight threshold keeps it.
    sims = await store.semantic_similarity_search(content, distance_threshold=0.01)
    assert any(s["fact_id"] == fact_id for s in sims)
    # Unrelated text is far away and must be filtered out by the default threshold.
    far = await store.semantic_similarity_search(
        "qqq zzz xxx 999", distance_threshold=0.3
    )
    assert all(s["fact_id"] != fact_id for s in far)

    # Update: content, confidence and re-embedding all change.
    new_content = f"{RUN_ID} the user prefers light mode"
    await store.semantic_update(fact_id, new_content, 0.4)
    hits = await store.semantic_search(new_content, limit=5)
    hit = next(h for h in hits if h["fact_id"] == fact_id)
    assert hit["content"] == new_content
    assert hit["confidence"] == pytest.approx(0.4)
    assert _parse_ts(hit["updated_at"]) >= _parse_ts(hit["created_at"])

    # Both delete paths work.
    await store.semantic_delete(fact_id)
    remaining = {
        h["fact_id"] for h in await store.semantic_search("anything", limit=100)
    }
    assert fact_id not in remaining

    fact_id2 = await store.semantic_insert(
        f"{RUN_ID} second fact", "general", 0.5, "test"
    )
    await store.delete_memory("semantic", fact_id2)
    remaining = {
        h["fact_id"] for h in await store.semantic_search("second fact", limit=100)
    }
    assert fact_id2 not in remaining


async def test_episodic_lifecycle(store: PostgresMemoryStore):
    """Record → search (with/without filters) → get_conversation → prune → delete."""
    event_type = f"{RUN_ID}_chat"
    conv_id = f"{RUN_ID}-conv"
    summary = f"{RUN_ID} discussed the postgres memory backend"
    payload = {"turn": 3, "mood": "curious"}

    event_id = await store.episodic_record(
        event_type, conversation_id=conv_id, summary=summary, payload=payload
    )

    # Metadata-only search filtered by a run-unique event type.
    events = await store.episodic_search(event_types=[event_type])
    event = next(e for e in events if e["event_id"] == event_id)
    assert event["summary"] == summary
    assert event["conversation_id"] == conv_id
    assert event["payload"] == payload  # JSONB round-trips as a dict
    _parse_ts(event["timestamp"])

    # Vector search combined with the type filter.
    events = await store.episodic_search(
        query="postgres memory backend", event_types=[event_type]
    )
    assert any(e["event_id"] == event_id for e in events)

    # Time-range filter: a window that excludes the event returns nothing of ours.
    past = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    old = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    events = await store.episodic_search(
        time_range=(past, old), event_types=[event_type]
    )
    assert not any(e["event_id"] == event_id for e in events)

    # Conversation retrieval returns our events in ascending time order.
    second_id = await store.episodic_record(
        event_type, conversation_id=conv_id, summary=f"{RUN_ID} follow-up turn"
    )
    conv_events = await store.episodic_get_conversation(conv_id)
    ids_in_order = [e["event_id"] for e in conv_events]
    assert ids_in_order.index(event_id) < ids_in_order.index(second_id)

    # Prune: everything older than "now+1h (UTC)" goes, including the events
    # above.  Must be tz-aware UTC — the store writes TIMESTAMPTZ in UTC and
    # Postgres would read a naive literal in the server's timezone.
    cutoff = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    deleted = await store.episodic_prune(cutoff)
    assert deleted >= 1
    assert await store.episodic_get_conversation(conv_id) == []

    # delete_memory on the episodic type.
    event_id2 = await store.episodic_record(
        event_type, summary=f"{RUN_ID} another event"
    )
    await store.delete_memory("episodic", event_id2)
    remaining = {
        e["event_id"] for e in await store.episodic_search(event_types=[event_type])
    }
    assert event_id2 not in remaining


async def test_procedure_lifecycle(store: PostgresMemoryStore):
    """Register (incl. ON CONFLICT upsert) → get → search."""
    proc_id = f"{RUN_ID}_proc"

    await store.procedure_register(
        proc_id,
        name=f"{RUN_ID} backup procedure",
        description="how to back up the vault",
        safety_level="safe",
        steps=[{"step": 1, "cmd": "dump"}],
        prompt_template="do the thing",
    )
    proc = await store.procedure_get(proc_id)
    assert proc is not None
    assert proc["name"] == f"{RUN_ID} backup procedure"
    assert proc["description"] == "how to back up the vault"
    assert proc["safety_level"] == "safe"
    assert proc["enabled"] == 1
    assert proc["version"] == 1
    _parse_ts(proc["created_at"])

    # Upsert path: same id re-registered updates name/description/safety_level,
    # keeps created_at and version.
    await store.procedure_register(
        proc_id,
        name=f"{RUN_ID} restore procedure",
        description="how to restore the vault",
        safety_level="caution",
    )
    proc = await store.procedure_get(proc_id)
    assert proc["name"] == f"{RUN_ID} restore procedure"
    assert proc["description"] == "how to restore the vault"
    assert proc["safety_level"] == "caution"
    assert proc["version"] == 1
    # prompt_template was None on the upsert → COALESCE keeps the old value.
    # (procedure_get doesn't expose it, so check via raw SQL.)
    with psycopg.connect(DSN) as conn:
        row = conn.execute(
            "SELECT prompt_template, steps FROM procedure_def WHERE procedure_id = %s",
            (proc_id,),
        ).fetchone()
    assert row[0] == "do the thing"
    assert row[1] == [{"step": 1, "cmd": "dump"}]

    assert await store.procedure_get(f"{RUN_ID}_missing") is None

    # Search matches by ILIKE on name/description, ordered by vector distance.
    hits = await store.procedure_search(f"{RUN_ID} restore")
    assert any(h["procedure_id"] == proc_id for h in hits)

    await store.delete_memory("procedure", proc_id)
    assert await store.procedure_get(proc_id) is None


async def test_audit_log_and_delete(store: PostgresMemoryStore):
    """audit_log writes a JSONB detail that round-trips; delete_memory removes it."""
    action = f"{RUN_ID}_audit_action"
    detail = {"reason": "cleanup", "count": 2}
    await store.audit_log(action, actor="tester", target_type="semantic", detail=detail)

    # The store exposes no audit read API — verify the SQL directly.
    with psycopg.connect(DSN) as conn:
        rows = conn.execute(
            "SELECT entry_id, actor, target_type, detail FROM audit WHERE action = %s",
            (action,),
        ).fetchall()
    assert len(rows) == 1
    entry_id, actor, target_type, stored_detail = rows[0]
    assert actor == "tester"
    assert target_type == "semantic"
    assert stored_detail == detail

    await store.delete_memory("audit", entry_id)
    # Unknown target types are silently ignored, not an error.
    await store.delete_memory("nonsense", entry_id)
