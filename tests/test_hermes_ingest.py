"""Hermes agent transcript ingestion.

Hermes keeps every surface (chats, cron, kanban workers) in one state.db, and
compaction copies rows under new ids. These tests build both databases by hand
with synthetic content, without a Hermes install.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
import yaml

T0 = 1_790_000_000.25
LONG = "The report compares three options and recommends the second one. " * 5

MESSAGE_COLUMNS = {
    "tool_calls": "TEXT", "active": "INTEGER NOT NULL DEFAULT 1",
    "compacted": "INTEGER NOT NULL DEFAULT 0", "observed": "INTEGER DEFAULT 0",
    "_compressed_summary": "INTEGER NOT NULL DEFAULT 0", "display_kind": "TEXT",
    "display_metadata": "TEXT", "message_uid": "TEXT",
    "absorbed_message_uids": "TEXT",
}


class Store:
    """Writes a synthetic Hermes home."""

    def __init__(self, home: Path, old_schema: bool = False):
        self.home = home
        home.mkdir(exist_ok=True)
        self.columns = {} if old_schema else MESSAGE_COLUMNS
        self.db = sqlite3.connect(home / "state.db", isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, "
            "title TEXT, model TEXT, model_config TEXT, cwd TEXT, "
            "started_at REAL, ended_at REAL)"
        )
        self.db.execute(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT, "
            "timestamp REAL NOT NULL"
            + "".join(f", {c} {t}" for c, t in self.columns.items()) + ")"
        )
        self._tick = 0

    def session(self, sid: str, source: str, **values):
        values = {"id": sid, "source": source, "model": "model-x", **values}
        self._insert("sessions", values)

    def message(self, sid: str, role: str, content, **values) -> int:
        self._tick += 1
        values = {
            "session_id": sid, "role": role, "content": content,
            "timestamp": T0 + self._tick, **values,
        }
        if self.columns:
            values.setdefault("message_uid", f"uid-{self._tick}")
        return self._insert("messages", values)

    def update(self, row_id: int, **values):
        sets = ", ".join(f"{k}=?" for k in values)
        self.db.execute(f"UPDATE messages SET {sets} WHERE id=?", (*values.values(), row_id))

    def copy(self, row_id: int, **changes) -> int:
        """Compaction's clone: a fresh live row with the same payload."""
        cur = self.db.execute("SELECT * FROM messages WHERE id=?", (row_id,))
        row = dict(zip([d[0] for d in cur.description], cur.fetchone()))
        del row["id"]
        return self._insert("messages", {**row, "active": 1, "compacted": 0, **changes})

    def kanban(self, path: str = "kanban.db"):
        fp = self.home / path
        fp.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(fp, isolation_level=None)
        conn.execute(
            "CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, "
            "completed_at INTEGER, result TEXT)"
        )
        conn.execute(
            "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, "
            "outcome TEXT, summary TEXT, ended_at INTEGER, metadata TEXT)"
        )
        return conn

    def _insert(self, table: str, values: dict) -> int:
        marks = ", ".join("?" * len(values))
        return self.db.execute(
            f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})",
            tuple(values.values()),
        ).lastrowid


@pytest.fixture()
def hermes(tmp_path, fresh_mp, monkeypatch):
    """(store, adapter, configure) with ingest limited to this adapter."""
    from threadkeeper import adapters, config
    from threadkeeper.adapters.hermes import HermesAdapter

    adapter = HermesAdapter()
    adapter.home = tmp_path / "hermes-home"
    monkeypatch.setattr(adapters, "installed_adapters", lambda: [adapter])

    def configure(dialog=("desktop", "telegram", "tui"), summary=(), min_chars=200):
        monkeypatch.setattr(config, "HERMES_DIALOG_SOURCES", list(dialog))
        monkeypatch.setattr(config, "HERMES_SUMMARY_SOURCES", list(summary))
        monkeypatch.setattr(config, "HERMES_SUMMARY_MIN_CHARS", min_chars)

    configure()
    return Store(adapter.home), adapter, configure


def _read(adapter) -> list[tuple[str, str]]:
    return [
        (m.role, m.content)
        for fp in adapter.transcript_files() for m in adapter.iter_messages(fp)
    ]


def _uuids(adapter) -> list[str]:
    return [m.uuid for fp in adapter.transcript_files() for m in adapter.iter_messages(fp)]


def _ingest(mode="all", **kw):
    from threadkeeper import db, ingest

    conn = db.get_db()
    try:
        run = ingest._ingest_all if mode == "all" else ingest._ingest_recent_only
        added = run(conn, **kw)[0]
        rows = conn.execute(
            "SELECT content FROM dialog_messages WHERE source='hermes' ORDER BY created_at"
        ).fetchall()
        return added, [r[0] for r in rows]
    finally:
        conn.close()


# ----- live conversations ----------------------------------------------

def test_keeps_only_user_prompts_and_final_answers(hermes):
    store, adapter, _ = hermes
    store.session("s1", "desktop", cwd="/work/proj")
    store.message("s1", "system", "system prompt")
    store.message("s1", "session_meta", "")
    store.message("s1", "user", "compare the three options")
    store.message("s1", "assistant", "Let me look.", tool_calls='[{"id": "c1"}]')
    store.message("s1", "tool", "raw tool output")
    store.message("s1", "assistant", "", display_kind="hidden")
    store.message("s1", "assistant", "The second option is best.", tool_calls="[]")
    store.message("s1", "assistant", "Turn failed: overloaded", display_kind="failed_turn")
    store.message("s1", "assistant", "Operation interrupted: waiting for model response (2s elapsed).")

    msgs = list(adapter.iter_messages(adapter.state_db))

    assert [(m.role, m.content) for m in msgs] == [
        ("user", "compare the three options"),
        ("assistant", "The second option is best."),
    ]
    assert {(m.session_id, m.model, m.origin_path) for m in msgs} == {
        ("s1", "model-x", "/work/proj")
    }
    assert msgs[0].created_at == int(T0 + 3)
    assert all(m.uuid.startswith("hermes:") for m in msgs)


@pytest.mark.parametrize("content, values", [
    ("[System: The active model has changed]", {}),
    ("[System note: Your previous turn was interrupted mid-run]", {}),
    ("[IMPORTANT: Background process 7 finished]", {}),
    ("[ASYNC DELEGATION BATCH COMPLETE — d1]", {}),
    ("[Cron delivery: weekly]\nreport text", {}),
    ("[voice message could not be transcribed automatically; the audio is available at: /a.ogg]", {}),
    ("typed by nobody", {"display_kind": "model_switch"}),
    ("merged for the model", {"display_metadata": '{"model_only": true}'}),
    ("group chatter", {"observed": 1}),
    ("[CONTEXT COMPACTION — REFERENCE ONLY] older summary", {}),
    ("summary body", {"_compressed_summary": 1}),
    ("\x00json:not json", {}),
    (None, {}),
])
def test_synthetic_user_rows_are_dropped(hermes, content, values):
    store, adapter, _ = hermes
    store.session("s1", "telegram")
    store.message("s1", "user", content, **values)
    assert _read(adapter) == []


@pytest.mark.parametrize("content, values, expected", [
    ("[OUT-OF-BAND USER MESSAGE — a direct message]\nuse blue instead\n[/OUT-OF-BAND USER MESSAGE]",
     {"display_kind": "steer"}, "use blue instead"),
    ("read this\n\n--- Attached Context ---\n\nfile body", {}, "read this"),
    ("what next?\n<memory-context>recalled</memory-context>", {}, "what next?"),
    ("\x00json:" + json.dumps([
        {"type": "text", "text": "see the photo"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]), {}, "see the photo"),
    ('look {"url":"data:image/png;base64,' + "A" * 5000 + '"}', {}, 'look {"url":""}'),
    ("[CONTEXT COMPACTION] old\n--- END OF CONTEXT SUMMARY — respond to the message "
     "below, not the summary above ---\n\nand the price?",
     {"_compressed_summary": 1}, "and the price?"),
    ("[PRIOR CONTEXT — for reference only; not a new message]\nearlier ask\n"
     "[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]\nsummary",
     {"_compressed_summary": 1}, "earlier ask"),
])
def test_user_text_is_unwrapped(hermes, content, values, expected):
    store, adapter, _ = hermes
    store.session("s1", "telegram")
    store.message("s1", "user", content, **values)
    assert _read(adapter) == [("user", expected)]


def test_source_filter(hermes):
    store, adapter, configure = hermes
    for source in ("desktop", "telegram", "tui", "cron", "kanban", "brand-new"):
        store.session(source, source)
        store.message(source, "user", f"asked in {source}")
    store.session("child", "desktop", model_config='{"_delegate_from": "desktop"}')
    store.message("child", "user", "written by an agent")

    assert {t for _, t in _read(adapter)} == {
        "asked in desktop", "asked in telegram", "asked in tui",
    }
    configure(dialog=("subagent", "no-such-source"), summary=("another",))
    assert _read(adapter) == [("user", "written by an agent")]
    configure(dialog=())
    assert adapter.transcript_files() == []


# ----- compaction and rewind -------------------------------------------

def test_compaction_and_rewind_do_not_duplicate_or_change_uuids(hermes):
    store, adapter, _ = hermes
    store.session("s1", "telegram")
    first = store.message("s1", "user", "the first question")
    answer = store.message("s1", "assistant", "the first answer")
    # Telegram stamps whole seconds, so two messages can share one.
    same_second = [
        store.message("s1", "user", text, timestamp=1_790_000_100.0)
        for text in ("part one of it", "part two of it")
    ]
    before = _uuids(adapter)
    assert len(set(before)) == 4
    assert _ingest()[0] == 4

    # In-place compaction: old rows archived, the tail carried as copies.
    store.update(first, active=0, compacted=1)
    store.message("s1", "assistant", "[CONTEXT COMPACTION] summary", _compressed_summary=1)
    for row in (answer, *same_second):
        store.update(row, active=0, compacted=0)
    store.copy(answer, timestamp=T0 + 9_999)  # re-stamped copy, same uid
    for row in same_second:
        store.copy(row)
    # Session rotation: the child starts with the carried tail.
    store.session("s2", "telegram")
    store.copy(answer, session_id="s2")
    # Rewound by the user, before it was ever read.
    store.message("s1", "user", "never mind this one", active=0)

    assert sorted(_uuids(adapter)) == sorted(before)
    assert _ingest()[0] == 0


def test_merged_turn_replaces_the_messages_it_absorbed(hermes):
    store, adapter, _ = hermes
    store.session("s1", "desktop")
    store.message("s1", "user", "second ask", message_uid="b", active=0, compacted=1)
    store.message("s1", "user", "first ask\nsecond ask", message_uid="a",
                  absorbed_message_uids='["b"]')
    assert _read(adapter) == [("user", "first ask\nsecond ask")]


def test_uuids_survive_the_upgrade_that_adds_message_uid(hermes):
    store, adapter, _ = hermes
    store.session("s1", "desktop")
    row = store.message("s1", "user", "asked before the upgrade", message_uid=None)
    before = _uuids(adapter)
    store.update(row, message_uid="minted-later")
    assert _uuids(adapter) == before


# ----- outcomes ---------------------------------------------------------

def test_session_outcome_needs_a_finished_session_and_a_final_answer(hermes):
    store, adapter, configure = hermes
    configure(summary=("cron", "oneshot"))

    def run(sid, *rows, ended=T0 + 500, source="cron"):
        store.session(sid, source, title=f"Job {sid}", ended_at=ended)
        store.message(sid, "user", "[IMPORTANT: you run as a scheduled job] do it")
        for role, content, values in rows:
            store.message(sid, role, content, **values)

    run("good", ("assistant", "working", {"tool_calls": '[{"id": 1}]'}),
        ("assistant", LONG, {}), ("user", "[System: notice]", {}))
    run("one", ("assistant", LONG + "1", {}), source="oneshot")
    run("short", ("assistant", "ok", {}))
    run("running", ("assistant", LONG, {}), ended=None)
    run("failed", ("assistant", LONG, {}), ("assistant", LONG, {"display_kind": "failed_turn"}))
    run("cut", ("assistant", LONG, {}), ("assistant", LONG, {"tool_calls": '[{"id": 1}]'}))

    assert _read(adapter) == [
        ("assistant", f"Job good\n\n{LONG.strip()}"),
        ("assistant", f"Job one\n\n{LONG}1"),
    ]
    configure(summary=("cron",), min_chars=0)
    assert ("assistant", "Job short\n\nok") in _read(adapter)


def test_kanban_outcome_is_the_last_completed_run(hermes):
    store, adapter, configure = hermes
    configure(summary=("kanban",))
    store.session("w1", "kanban", title="worker", ended_at=T0)
    store.message("w1", "assistant", LONG)
    board, extra = store.kanban(), store.kanban("kanban/boards/side/kanban.db")
    board.executemany("INSERT INTO tasks VALUES (?,?,?,?,?)", [
        ("t1", "Pick a sensor", "done", 1_790_000_900, None),
        ("t2", "Still blocked", "blocked", None, None),
        ("t3", "Trivial", "done", 1_790_000_901, None),
        ("t4", "Only a result", "archived", 1_790_000_902, "R" * 200),
    ])
    board.executemany("INSERT INTO task_runs VALUES (?,?,?,?,?,?)", [
        (1, "t1", "completed", "outdated " * 40, 1_790_000_500, None),
        (2, "t1", "completed", LONG, 1_790_000_800, '{"worker_session_id": "w1"}'),
        (3, "t1", "crashed", None, 1_790_000_850, None),
        (4, "t2", "blocked", LONG, 1_790_000_800, None),
        (5, "t3", "completed", "done", 1_790_000_800, "not json"),
    ])
    extra.execute("INSERT INTO tasks VALUES ('x1', 'Side board', 'done', 1790000903, ?)", (LONG,))

    msgs = [m for fp in adapter.transcript_files() for m in adapter.iter_messages(fp)]

    assert [(m.uuid, m.session_id, m.content) for m in msgs] == [
        ("hermes:task:t1:2", "w1", f"Pick a sensor\n\n{LONG.strip()}"),
        ("hermes:task:t4", "t4", "Only a result\n\n" + "R" * 200),
        ("hermes:task:x1", "x1", f"Side board\n\n{LONG.strip()}"),
    ]
    # As full dialog the worker sessions are read instead of the board.
    configure(dialog=("kanban",), summary=("kanban",))
    assert _read(adapter) == [("assistant", LONG.strip())]


# ----- ingest state -----------------------------------------------------

def test_incremental_ingest_adds_only_new_messages(hermes):
    store, adapter, _ = hermes
    store.session("s1", "desktop")
    store.message("s1", "user", "the first question")
    assert _ingest() == (1, ["the first question"])
    assert _ingest()[0] == 0
    store.message("s1", "assistant", "the first answer")
    assert _ingest() == (1, ["the first question", "the first answer"])


def test_changed_setting_picks_up_older_sessions(hermes):
    store, adapter, configure = hermes
    store.session("s1", "desktop")
    store.message("s1", "user", "the first question")
    store.session("c1", "cron", title="Weekly job", ended_at=T0)
    store.message("c1", "assistant", LONG)
    old = T0 - 86_400
    store.db.close()
    os.utime(adapter.state_db, (old, old))

    # The live loop must do it too, although the file is outside its window.
    assert _ingest("recent")[0] == 1
    assert _ingest("recent")[0] == 0
    configure(summary=("cron",), min_chars=10_000)
    assert _ingest("recent")[0] == 0
    configure(summary=("cron",))
    added, contents = _ingest("recent")
    assert added == 1 and f"Weekly job\n\n{LONG.strip()}" in contents
    # Moving the source to full dialog must not store the answer again.
    configure(dialog=("desktop", "cron"))
    assert _ingest("recent")[0] == 0


def test_live_loop_drains_a_backlog_larger_than_its_cap(hermes):
    store, adapter, _ = hermes
    store.session("s1", "desktop")
    for i in range(5):
        store.message("s1", "user", f"question number {i}")
    store.db.close()
    os.utime(adapter.state_db, (T0, T0))
    assert [_ingest("recent", max_msgs=2)[0] for _ in range(4)] == [2, 2, 1, 0]


def test_settings_parse_csv_and_none(fresh_mp, monkeypatch):
    from threadkeeper import config

    assert config.HERMES_DIALOG_SOURCES == ["desktop", "telegram", "tui"]
    assert (config.HERMES_SUMMARY_SOURCES, config.HERMES_SUMMARY_MIN_CHARS) == ([], 200)
    monkeypatch.setenv("THREADKEEPER_HERMES_DIALOG_SOURCES", "none")
    monkeypatch.setenv("THREADKEEPER_HERMES_SUMMARY_SOURCES", " Kanban, ,cron ")
    monkeypatch.setenv("THREADKEEPER_HERMES_SUMMARY_MIN_CHARS", "50")
    config.reload_settings()
    assert config.HERMES_DIALOG_SOURCES == []
    assert config.HERMES_SUMMARY_SOURCES == ["kanban", "cron"]
    assert config.HERMES_SUMMARY_MIN_CHARS == 50


def test_dialog_search_finds_hermes_from_any_project(hermes, fresh_mp):
    store, _, configure = hermes
    configure(summary=("cron",))
    store.session("s1", "telegram")
    store.message("s1", "user", "which zirconium kettle should we buy")
    store.session("c1", "cron", title="Weekly humidity digest", ended_at=T0)
    store.message("c1", "assistant", LONG)
    assert _ingest()[0] == 2
    search = fresh_mp["mcp"]._tool_manager._tools["dialog_search"].fn
    assert "zirconium" in str(search(query="zirconium kettle", mode="fts"))
    assert "humidity" in str(search(query="humidity digest", mode="fts"))


# ----- damaged and foreign stores --------------------------------------

def test_missing_store_is_not_an_error(hermes):
    store, adapter, configure = hermes
    configure(summary=("kanban", "cron"))
    store.db.close()
    for fp in adapter.home.iterdir():
        fp.unlink()
    assert adapter.transcript_files() == []
    assert _ingest() == (0, [])


def test_locked_store_is_retried_and_does_not_stop_other_adapters(hermes, monkeypatch, tmp_path):
    from threadkeeper import adapters
    from threadkeeper.adapters.base import NormalizedMessage

    store, adapter, _ = hermes
    store.session("s1", "desktop")
    store.message("s1", "user", "the first question")
    transcript = tmp_path / "other.jsonl"
    transcript.write_text("x")

    class Other:
        name = "other"
        project_label = staticmethod(lambda fp: "other")
        transcript_files = staticmethod(lambda: [transcript])
        iter_messages = staticmethod(lambda fp: iter([NormalizedMessage(
            uuid="other:1", session_id="o", role="user", content="from another cli",
            model="", created_at=int(T0), raw={},
        )]))

    monkeypatch.setattr(adapters, "installed_adapters", lambda: [adapter, Other()])
    store.db.execute("PRAGMA locking_mode=EXCLUSIVE")
    store.db.execute("PRAGMA journal_mode=DELETE")
    store.db.execute("BEGIN EXCLUSIVE")
    assert _ingest() == (1, [])  # only the other CLI's message
    store.db.execute("COMMIT")
    store.db.close()
    assert _ingest() == (1, ["the first question"])


def test_reading_neither_blocks_the_writer_nor_leaves_files(hermes):
    store, adapter, _ = hermes
    store.session("s1", "desktop")
    store.message("s1", "user", "the first question")
    store.db.execute("BEGIN IMMEDIATE")  # Hermes is mid-write
    store.message("s1", "user", "not committed yet")
    messages = adapter.iter_messages(adapter.state_db)
    assert next(messages).content == "the first question"
    store.db.execute("COMMIT")  # the generator is still open
    assert store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    store.db.close()

    assert [p.name for p in adapter.home.iterdir()] == ["state.db"]
    assert len(_read(adapter)) == 2
    assert [p.name for p in adapter.home.iterdir()] == ["state.db"]


def test_old_schema_is_read(hermes, tmp_path):
    _, adapter, configure = hermes
    adapter.home = tmp_path / "old-home"
    store = Store(adapter.home, old_schema=True)
    store.session("s1", "desktop")
    store.message("s1", "user", "asked long ago")
    assert _read(adapter) == [("user", "asked long ago")]


@pytest.mark.parametrize("content", [b"not a database at all" * 100, b""])
def test_unknown_store_is_skipped(hermes, content):
    store, adapter, configure = hermes
    configure(summary=("kanban", "cron"))
    store.db.close()
    for name in ("state.db", "kanban.db"):
        (adapter.home / name).write_bytes(content)
    assert _read(adapter) == []
    assert _ingest() == (0, [])


# ----- detection and MCP registration ----------------------------------

def test_a_cache_directory_alone_is_not_an_install(hermes, tmp_path, monkeypatch):
    from threadkeeper.adapters import hermes as module

    _, adapter, _ = hermes
    monkeypatch.setattr(module, "find_cli_executable", lambda *names: "")
    assert adapter.is_installed()
    adapter.home = tmp_path / "caches-only"
    (adapter.home / "cache").mkdir(parents=True)
    assert not adapter.is_installed()


def test_hermes_home_is_honored(monkeypatch, tmp_path):
    from threadkeeper.adapters.hermes import HermesAdapter

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert HermesAdapter().state_db == tmp_path / "state.db"


def test_registration_reports_the_entry_and_never_edits_the_config(hermes):
    _, adapter, _ = hermes
    call = dict(name="thread-keeper", command="/opt/py: 3/bin/python",
                args=["-m", "threadkeeper.server"], env={"PYTHONPATH": "/repo"})
    entry = {k: call[k] for k in ("command", "args", "env")}
    text = "# my notes\nmcp_servers:\n  other: {command: x}  # keep\n"
    adapter.config_path.write_text(text)

    status = adapter.register_mcp_server(**call)
    assert "\n" not in status and "manual step" in status
    snippet = status.split("under mcp_servers: ", 1)[1]
    assert yaml.safe_load(snippet) == {"thread-keeper": entry}
    assert adapter.unregister_mcp_server("thread-keeper") == "hermes: not present"
    assert adapter.config_path.read_text() == text

    pasted = text + f"  {snippet}\n"
    adapter.config_path.write_text(pasted)
    assert adapter.register_mcp_server(**call) == "hermes: already current"
    assert "update under" in adapter.register_mcp_server(**{**call, "args": []})
    assert "remove thread-keeper" in adapter.unregister_mcp_server("thread-keeper")
    assert adapter.config_path.read_text() == pasted

    adapter.config_path.write_text("mcp_servers: [unclosed\n")
    assert "left unchanged" in adapter.register_mcp_server(**call)
    assert "left unchanged" in adapter.unregister_mcp_server("thread-keeper")
