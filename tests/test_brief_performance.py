"""Bound the database work behind SessionStart independently of machine speed."""
import time
from contextlib import closing


def _seed_history(conn, now):
    old = now - 3600
    conn.execute(
        "INSERT INTO threads (id, question, state, opened_at, last_touched_at) "
        "VALUES ('T123', 'important', 'closed', ?, ?)", (old, old),
    )
    conn.executemany(
        "INSERT INTO verbatim (speaker, content, thread_id, created_at, memory_scope) "
        "VALUES ('user', ?, 'T123', ?, 'global')",
        ((f'quote {i}', old + i) for i in range(100)),
    )
    conn.executemany(
        "INSERT INTO events (session_id, kind, target, created_at) "
        "VALUES ('other', 'note:move', ?, ?)",
        ((f'unrelated-{i}', old + 200) for i in range(20_000)),
    )
    conn.executemany(
        "INSERT INTO events (session_id, kind, target, created_at) "
        "VALUES ('other', ?, 'T123', ?)",
        [(kind, old + 300) for kind in ('idle_thread', 'note:move', 'note:move')],
    )
    conn.executemany(
        "INSERT INTO dialog_messages (uuid, source, session_id, role, content, "
        "created_at, memory_scope) VALUES (?, 'cli', 'old', 'user', 'past', ?, 'global')",
        ((str(i), old) for i in range(20_000)),
    )
    conn.executemany(
        "INSERT INTO dialog_messages (uuid, source, session_id, role, content, "
        "created_at, memory_scope) VALUES (?, 'cli', ?, 'user', ?, ?, ?)",
        [(sid, sid, content, now, scope) for sid, content, scope in (
            ('self', 'mine', 'global'), ('peer', 'recent', 'global'),
            ('hidden', 'private', 'unresolved'), ('tool', '[tool_result] output', 'global'),
        )],
    )
    conn.commit()


def test_session_start_work_is_bounded_on_existing_history(mp_with_cid, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_PROJECT_NAMESPACE", "prj_" + "a" * 20)
    pkg = mp_with_cid("self")
    db = pkg["db"]
    with closing(db.get_db()) as conn:
        _seed_history(conn, int(time.time()))
        conn.execute("DROP INDEX IF EXISTS idx_events_target_created_kind")
    db.bootstrap_db(force=True)

    # Count SQLite VM instructions, excluding setup and one-time index creation.
    ticks = 0

    def progress():
        nonlocal ticks
        ticks += 1
        return 0

    with db.read_db() as conn:
        conn.set_progress_handler(progress, 1000)
        text = pkg["brief"].render_brief(conn, lean=True)

    assert "live=0 peers=1" in text
    assert 'react=1 user> "quote 99"' in text
    assert text.count("react=1 user>") == 5
    assert 'u="recent"' in text and 'u="mine"' in text
    assert "private" not in text and "past" not in text
    assert 0 < ticks < 50, f"SessionStart executed about {ticks * 1000:,} instructions"


def test_existing_session_counts_only_new_events_from_others(fresh_mp, monkeypatch):
    monkeypatch.setattr(fresh_mp["identity"], "_session_id", "self")
    with closing(fresh_mp["db"].get_db()) as conn:
        conn.execute(
            "INSERT INTO cursors (session_id, last_event_id, updated_at) VALUES ('self', 1, 0)"
        )
        conn.executemany(
            "INSERT INTO events (id, session_id, kind, created_at) VALUES (?, ?, 'search', 0)",
            [(1, 'other'), (2, 'self'), (3, 'other')],
        )
        conn.commit()
    with fresh_mp["db"].read_db() as conn:
        text = fresh_mp["brief"].render_brief(conn, lean=True)
    assert "live=1 " in text
