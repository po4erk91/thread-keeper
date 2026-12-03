"""Ingest prepares expensive payloads before taking SQLite's writer slot."""
from __future__ import annotations

from pathlib import Path

from threadkeeper.adapters.base import NormalizedMessage


class _Adapter:
    name = "txn-test"

    def __init__(self, messages):
        self.messages = messages

    def iter_messages(self, _path: Path):
        yield from self.messages

    def project_label(self, _path: Path) -> str:
        return "txn-project"


def _message(idx: int) -> NormalizedMessage:
    return NormalizedMessage(
        uuid=f"txn-{idx}",
        session_id="txn-session",
        role="user",
        content=f"expensive embedding payload number {idx}",
        model="test",
        created_at=1_900_000_000 + idx,
        raw={"role": "user"},
    )


def test_embeddings_finish_before_first_ingest_write(fresh_mp, tmp_path,
                                                     monkeypatch):
    from threadkeeper import ingest

    conn = fresh_mp["db"].get_db()
    fp = tmp_path / "conversation.jsonl"
    fp.write_text("fixture\n", encoding="utf-8")
    seen_transaction_state: list[bool] = []

    monkeypatch.setattr(ingest, "SEMANTIC_AVAILABLE", True)

    def _fake_embed(_text: str):
        seen_transaction_state.append(conn.in_transaction)
        return None

    monkeypatch.setattr(ingest, "_embed", _fake_embed)
    added = ingest._ingest_file(
        conn, fp, max_msgs=10, adapter=_Adapter([_message(1), _message(2)])
    )
    try:
        assert added == 2
        assert seen_transaction_state == [False, False]
        assert conn.in_transaction is True  # writes are pending only afterward
    finally:
        conn.rollback()
        conn.close()


def test_initial_ingest_is_disabled_in_test_runtime(fresh_mp):
    from threadkeeper import ingest

    ingest._start_initial_ingest()
    assert ingest._initial_ingest_thread is None


def _skill_turn(idx: int, session_id: str = "txn-session") -> NormalizedMessage:
    """An assistant turn that only calls a skill, so it stores no dialog row."""
    return NormalizedMessage(
        uuid=f"txn-skill-{idx}",
        session_id=session_id,
        role="assistant",
        content="",
        model="test",
        created_at=1_900_000_100 + idx,
        raw={"role": "assistant"},
    )


def _recorded_foreground_flags(conn) -> list[int]:
    return [
        row["foreground"] for row in conn.execute(
            "SELECT foreground FROM skill_use_events "
            "WHERE skill_name='txn-skill' ORDER BY created_at"
        )
    ]


def test_child_lineage_is_resolved_before_first_ingest_write(fresh_mp, tmp_path,
                                                             monkeypatch):
    from threadkeeper import ingest

    conn = fresh_mp["db"].get_db()
    fp = tmp_path / "conversation.jsonl"
    fp.write_text("fixture\n", encoding="utf-8")
    lineage_lookups_in_transaction: list[bool] = []

    def _slow_lineage_lookup(_conn, _session_id):
        lineage_lookups_in_transaction.append(conn.in_transaction)
        return False

    monkeypatch.setattr(ingest, "_is_spawned_child_session", _slow_lineage_lookup)
    monkeypatch.setattr(ingest, "_scan_message_for_skill_use", lambda _raw: ["txn-skill"])

    ingest._ingest_file(
        conn, fp, max_msgs=10,
        adapter=_Adapter([_message(1), _skill_turn(1), _skill_turn(2)]),
    )
    try:
        assert lineage_lookups_in_transaction == [False]
        assert _recorded_foreground_flags(conn) == [1, 1]
    finally:
        conn.rollback()
        conn.close()


def test_spawn_marker_in_the_same_batch_marks_the_session_as_child(
    fresh_mp, tmp_path, monkeypatch,
):
    from threadkeeper import ingest

    conn = fresh_mp["db"].get_db()
    fp = tmp_path / "child.jsonl"
    fp.write_text("fixture\n", encoding="utf-8")
    spawn_preamble = NormalizedMessage(
        uuid="txn-child-preamble",
        session_id="txn-child",
        role="user",
        content="You were spawned in the background by parent conversation abc.",
        model="test",
        created_at=1_900_000_050,
        raw={"role": "user"},
    )
    monkeypatch.setattr(ingest, "_scan_message_for_skill_use", lambda _raw: ["txn-skill"])

    ingest._ingest_file(
        conn, fp, max_msgs=10,
        adapter=_Adapter([spawn_preamble, _skill_turn(1, session_id="txn-child")]),
    )
    try:
        assert _recorded_foreground_flags(conn) == [0]
    finally:
        conn.rollback()
        conn.close()
