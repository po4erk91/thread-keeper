"""lessons.md across machines: several nodes, each with its own database and
file, reconciled through the real protocol functions."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from tests.test_sync_protocol import _build_db, _open


class Node:
    """One machine: a migrated database plus its lessons file."""

    def __init__(self, mp, path, name):
        from threadkeeper import lessons
        from threadkeeper.sync import lesson_file, migrate, protocol
        self.lessons, self.lesson_file, self.protocol = lessons, lesson_file, protocol
        self.dir = path / name
        self.dir.mkdir()
        self.db = _build_db(mp["db"], migrate, self.dir / "db.sqlite")
        self.file = self.dir / "lessons.md"
        self.conn = _open(self.db)

    def write(self, title, body, at=None, **kw):
        slug = self.lessons.append_lesson(title, body, path=self.file, **kw)
        if at is not None:
            self.file.write_text(re.sub(
                rf"(slug={slug} ts=)\d+", rf"\g<1>{at}", self.file.read_text()))
            self.age(at)

    def age(self, at):
        os.utime(self.file, (at, at))

    def edit(self, old, new, at=None):
        text = self.file.read_text()
        assert old in text
        self.file.write_text(text.replace(old, new))
        if at is not None:
            self.age(at)

    def remove(self, slug, at=None):
        assert self.lessons.remove_lesson(slug, path=self.file)
        if at is not None:
            self.age(at)

    def settle(self):
        return self.lesson_file.reconcile(self.conn, self.file)

    def slugs(self):
        return [i["slug"] for i in self.lessons.iter_lessons(self.file)]

    def body(self, slug):
        return next(i["body"] for i in self.lessons.iter_lessons(self.file)
                    if i["slug"] == slug)

    def hlc(self, slug):
        row = self.conn.execute(
            "SELECT hlc, origin_node FROM lessons WHERE slug=?", (slug,)).fetchone()
        return tuple(row) if row else None

    def version(self):
        """Everything a peer can observe about this node's lessons."""
        return ([tuple(r) for r in self.conn.execute(
                    "SELECT slug,section,hlc,origin_node FROM lessons ORDER BY slug")],
                [tuple(r) for r in self.conn.execute(
                    "SELECT gid,hlc FROM sync_oplog WHERE tbl='lessons' ORDER BY seq")])

    @property
    def node_id(self):
        return self.conn.execute("SELECT node_id FROM sync_state").fetchone()[0]


def exchange(a, b):
    """One reconcile between two nodes, in the order the daemon uses."""
    a.settle()
    b.settle()
    counts = a.protocol.sync_pair(a.conn, b.conn)
    a.settle()
    b.settle()
    return counts


@pytest.fixture()
def nodes(fresh_mp, tmp_path):
    made = []

    def build(count):
        made.extend(Node(fresh_mp, tmp_path, name) for name in "ABCD"[:count])
        return made
    yield build
    for node in made:
        node.conn.close()


def _trash(kind=None):
    from threadkeeper import trash
    out = []
    for item in sorted(trash.CURATOR_TRASH_DIR.glob("*/meta.json")):
        meta = json.loads(item.read_text())
        if kind in (None, meta["kind"]):
            out.append((meta["slug"], (item.parent / "section.md").read_text()))
    return out


def _section(slug, body, ts):
    return (f"<!-- LESSON:BEGIN slug={slug} ts={ts} source=s origin=shadow_review -->\n"
            f"## {slug}\n\n{body}\n<!-- LESSON:END slug={slug} -->\n\n")


NOW = int(time.time())
OLD = NOW - 86400


# ── convergence ─────────────────────────────────────────────────────────────

def test_two_nodes_converge_to_identical_files(nodes):
    a, b = nodes(2)
    a.write("from a", "text a", summary="short a", source="T1")
    b.write("from b", "text b")
    exchange(a, b)
    assert set(a.slugs()) == {"from-a", "from-b"}
    assert a.file.read_bytes() == b.file.read_bytes()
    assert "source=T1 origin=foreground" in b.file.read_text()
    assert "from-a" in (b.dir / "lesson-index.md").read_text()


def test_lessons_reach_a_third_node_through_a_relay(nodes):
    a, b, c = nodes(3)
    a.write("from a", "text a")
    c.write("from c", "text c")
    exchange(a, b)
    exchange(b, c)
    exchange(a, b)
    assert a.file.read_bytes() == b.file.read_bytes() == c.file.read_bytes()
    assert c.hlc("from-a") == a.hlc("from-a")
    assert c.hlc("from-a")[1] == a.node_id
    a.remove("from-c")
    exchange(a, b)
    exchange(b, c)
    assert c.slugs() == ["from-a"]


def test_an_edit_replaces_the_peer_copy_and_keeps_the_old_text(nodes):
    a, b = nodes(2)
    a.write("rule", "first text", at=OLD)
    exchange(a, b)
    b.edit("first text", "second text")
    exchange(a, b)
    assert "second text" in a.body("rule")
    assert [slug for slug, text in _trash("lesson_replaced")
            if "first text" in text] == ["rule"]


def test_concurrent_edits_the_later_one_wins_whoever_reports_first(nodes):
    a, b = nodes(2)
    a.write("rule", "base text", at=OLD)
    exchange(a, b)
    a.edit("base text", "later text", at=OLD + 200)
    b.edit("base text", "earlier text", at=OLD + 100)
    a.settle()  # the later edit is seen first
    b.settle()
    exchange(a, b)
    assert "later text" in a.body("rule") and "later text" in b.body("rule")
    assert any("earlier text" in text for _s, text in _trash("lesson_replaced"))


def test_unseen_edit_and_unrendered_peer_change_are_merged_by_edit_time(nodes):
    """The file moved and the row moved before anybody compared them."""
    a, b = nodes(2)
    a.write("one", "base one", at=OLD)
    a.write("two", "base two", at=OLD)
    exchange(a, b)
    b.edit("base one", "peer one", at=OLD + 200)
    b.settle()
    b.edit("base two", "peer two", at=OLD + 400)
    b.settle()
    a.edit("base one", "local one", at=OLD + 300)
    a.edit("base two", "local two", at=OLD + 300)
    a.protocol.apply_changes(a.conn, a.protocol.collect_changes(
        b.conn, a.protocol.version_vector(a.conn)))
    a.settle()
    assert "local one" in a.body("one")
    assert "peer two" in a.body("two")
    lost = " ".join(text for _s, text in _trash("lesson_replaced"))
    assert "peer one" in lost and "local two" in lost
    exchange(a, b)
    assert a.file.read_bytes() == b.file.read_bytes()


# ── deletes ─────────────────────────────────────────────────────────────────

def test_delete_travels_and_is_recoverable_on_the_receiver(nodes):
    a, b = nodes(2)
    a.write("rule", "text")
    exchange(a, b)
    b.conn.execute("INSERT INTO lesson_usage(slug,created_at,use_count) "
                   "VALUES('rule',1,7)")
    b.conn.commit()
    a.remove("rule")
    exchange(a, b)
    assert b.slugs() == [] and a.slugs() == []
    assert b.conn.execute("SELECT COUNT(*) FROM lesson_usage").fetchone()[0] == 0
    assert any(slug == "rule" and "text" in text for slug, text in _trash("lesson"))
    exchange(a, b)
    assert b.slugs() == []


@pytest.mark.parametrize("edit_at, delete_at, survives", [
    (OLD + 200, OLD + 100, True), (OLD + 100, OLD + 200, False)])
def test_delete_against_edit(nodes, edit_at, delete_at, survives):
    a, b = nodes(2)
    a.write("rule", "base text", at=OLD)
    a.write("other", "x", at=OLD)
    exchange(a, b)
    a.remove("rule", at=delete_at)
    b.edit("base text", "edited text", at=edit_at)
    exchange(a, b)
    exchange(a, b)
    assert ("rule" in a.slugs()) is survives
    assert a.file.read_bytes() == b.file.read_bytes()
    if not survives:
        assert any("edited text" in text for _s, text in _trash("lesson"))


def test_a_restored_lesson_comes_back_everywhere(nodes):
    a, b = nodes(2)
    a.write("rule", "text", at=OLD)
    exchange(a, b)
    saved = a.lessons.lesson_section("rule", path=a.file)["section"]
    a.remove("rule")
    exchange(a, b)
    assert a.lessons.restore_lesson_section("rule", saved, path=a.file)
    exchange(a, b)
    assert "text" in b.body("rule")
    assert a.file.read_bytes() == b.file.read_bytes()


# ── the file as an input ────────────────────────────────────────────────────

def test_blocks_appended_by_another_program_are_replicated(nodes):
    """What tk-sync-dg does: old blocks appended under the shared lock."""
    a, b = nodes(2)
    a.write("mine", "text")
    exchange(a, b)
    with a.lessons._lessons_file_lock(a.file):
        with a.file.open("a") as f:
            f.write("\n" + _section("dg-one", "from dg", 1000) + "\n")
    exchange(a, b)
    assert "from dg" in b.body("dg-one")
    assert a.file.read_bytes() == b.file.read_bytes()


def test_hand_edit_survives_a_render_and_stray_text_is_kept(nodes):
    a, b = nodes(2)
    a.write("one", "text one")
    a.write("two", "text two")
    exchange(a, b)
    a.edit("<!-- LESSON:BEGIN slug=two", "a note of mine\n\n<!-- LESSON:BEGIN slug=two")
    a.edit("text one", "text one by hand")
    b.write("three", "text three")
    exchange(a, b)
    assert "text one by hand" in b.body("one")
    assert set(a.slugs()) == {"one", "two", "three"}
    assert "a note of mine" in a.file.read_text()
    assert "a note of mine" not in b.file.read_text()


@pytest.mark.parametrize("damage", ["missing", "blank", "truncated"])
def test_a_damaged_file_deletes_nothing(nodes, damage):
    a, b = nodes(2)
    for n in range(30):
        a.write(f"rule {n:02d}", f"text {n}")
    exchange(a, b)
    before = a.file.read_bytes()
    if damage == "missing":
        a.file.unlink()
    elif damage == "blank":
        a.file.write_text("")
    else:
        a.file.write_text(a.file.read_text()[:600])
    if damage != "missing":
        a.age(OLD)
    exchange(a, b)
    assert a.file.read_bytes() == b.file.read_bytes() == before


def test_a_file_that_looks_half_written_is_left_alone_until_it_settles(nodes):
    a, _b = nodes(2)
    a.write("rule", "text", at=OLD)
    a.settle()
    a.edit("<!-- LESSON:END slug=rule -->", "")
    torn = a.file.read_text()
    with pytest.raises(a.lesson_file.FileUnsettled):
        a.settle()
    assert a.file.read_text() == torn
    a.age(OLD + 1)
    a.settle()
    assert "text" in a.body("rule")
    assert _trash("lesson_replaced")


def test_a_save_during_the_render_is_not_overwritten(nodes, monkeypatch):
    a, b = nodes(2)
    a.write("one", "text one")
    exchange(a, b)
    b.write("two", "text two")
    b.settle()
    a.protocol.sync_pair(a.conn, b.conn)
    render = a.lesson_file._render

    def render_while_someone_saves(*args):
        a.edit("text one", "saved meanwhile")
        return render(*args)
    monkeypatch.setattr(a.lesson_file, "_render", render_while_someone_saves)
    with pytest.raises(a.lesson_file.FileUnsettled):
        a.settle()
    monkeypatch.undo()
    a.settle()
    assert "saved meanwhile" in a.body("one")
    assert set(a.slugs()) == {"one", "two"}


def test_unusable_peer_section_is_not_rendered(nodes):
    a, b = nodes(2)
    a.write("good", "text")
    exchange(a, b)
    a.conn.execute(
        "INSERT INTO lessons(slug,section,hlc,origin_node) VALUES('bad','x',?,?)",
        (f"{NOW * 1000:015d}:000009:NX", "NX"))
    a.conn.commit()
    exchange(a, b)
    assert b.slugs() == ["good"]
    assert not b.settle()
    exchange(a, b)
    assert a.hlc("bad") and b.hlc("bad")  # still relayed, never "deleted"


# ── first upgrade ───────────────────────────────────────────────────────────

def test_first_upgrade_is_a_union_and_the_later_edit_wins(nodes):
    a, b = nodes(2)
    header = a.lessons._HEADER
    a.file.write_text(header + _section("same", "x", 100)
                      + _section("only-a", "a", 200)
                      + _section("newer-on-a", "a wins", 900)
                      + _section("newer-on-b", "a loses", 300)
                      + _section("patched-on-a", "a patched", 400))
    b.file.write_text(header + _section("only-b", "b", 150)
                      + _section("same", "x", 100)
                      + _section("newer-on-a", "b loses", 800)
                      + _section("newer-on-b", "b wins", 1300)
                      + _section("patched-on-a", "b original", 400))
    # A patch leaves ts alone; only the event says when it happened.
    a.conn.execute("INSERT INTO events(session_id,kind,target,summary,created_at) "
                   "VALUES('','lesson_append','patched-on-a','op=patch',1200)")
    a.conn.commit()
    b.settle()
    time.sleep(0.01)
    exchange(a, b)  # A upgrades last and must not win for that
    assert a.file.read_bytes() == b.file.read_bytes()
    assert set(a.slugs()) == {"same", "only-a", "only-b", "newer-on-a",
                              "newer-on-b", "patched-on-a"}
    assert "a wins" in b.body("newer-on-a")
    assert "b wins" in a.body("newer-on-b")
    assert "a patched" in b.body("patched-on-a")
    assert sorted(slug for slug, _t in _trash()) == [
        "newer-on-a", "newer-on-b", "patched-on-a"]


@pytest.mark.parametrize("longer_on", [0, 1])
def test_first_upgrade_equal_timestamps_take_the_extended_text(nodes, longer_on):
    pair = nodes(2)
    for index, node in enumerate(pair):
        body = "text, patched later" if index == longer_on else "text"
        node.file.write_text(node.lessons._HEADER + _section("rule", body, 100))
    exchange(*pair)
    assert all("patched later" in node.body("rule") for node in pair)


def test_first_upgrade_with_the_peers_rows_already_there(nodes):
    a, b = nodes(2)
    a.file.write_text(a.lessons._HEADER + _section("rule", "older", 100)
                      + _section("mine", "m", 100))
    b.file.write_text(b.lessons._HEADER + _section("rule", "newer", 200))
    b.settle()
    a.protocol.sync_pair(a.conn, b.conn)
    a.settle()
    assert "newer" in a.body("rule") and "m" in a.body("mine")


def test_an_edit_after_the_upgrade_is_not_hidden_behind_older_stamps(nodes):
    """Peers ask for "newer than h": a late import must sort above h."""
    a, b = nodes(2)
    a.write("rule", "text")
    exchange(a, b)
    with a.file.open("a") as f:
        f.write(_section("late", "old text, new here", 5))
    a.age(OLD)
    exchange(a, b)
    assert "old text, new here" in b.body("late")


# ── crash and echo ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("crash_at", ["_render", "_write", "_save_state"])
def test_crash_between_merge_and_render_is_finished_later(
    nodes, monkeypatch, crash_at,
):
    a, b = nodes(2)
    a.write("rule", "base text", at=OLD)
    a.write("gone", "x", at=OLD)
    exchange(a, b)
    b.edit("base text", "peer text")
    b.remove("gone")
    b.write("new", "n")
    b.settle()
    a.protocol.sync_pair(a.conn, b.conn)
    before = b.version()

    def boom(*_a, **_k):
        raise OSError("power cut")
    monkeypatch.setattr(a.lesson_file, crash_at, boom)
    with pytest.raises(OSError):
        a.settle()
    monkeypatch.undo()
    a.settle()
    assert set(a.slugs()) == {"rule", "new"}
    assert "peer text" in a.body("rule")
    exchange(a, b)
    assert a.file.read_bytes() == b.file.read_bytes()
    assert b.version() == before  # nothing was re-captured as A's own edit


def test_crash_right_after_the_first_import_keeps_the_verdict(nodes, monkeypatch):
    a, b = nodes(2)
    a.file.write_text(a.lessons._HEADER + _section("rule", "older", 100))
    b.file.write_text(b.lessons._HEADER + _section("rule", "newer", 200))
    b.settle()
    a.protocol.sync_pair(a.conn, b.conn)
    monkeypatch.setattr(a.lesson_file, "_write",
                        lambda *_a: (_ for _ in ()).throw(OSError("power cut")))
    with pytest.raises(OSError):
        a.settle()
    monkeypatch.undo()
    a.settle()
    assert "newer" in a.body("rule")


def test_applied_changes_are_not_echoed(nodes):
    a, b = nodes(2)
    a.write("one", "1")
    a.write("two", "2")
    exchange(a, b)
    a.remove("two")
    exchange(a, b)
    seen = a.version(), b.version()
    assert seen[0] == seen[1]
    for _ in range(3):
        assert exchange(a, b) == (0, 0)
    assert (a.version(), b.version()) == seen


def test_idle_tick_neither_reads_nor_writes_the_file(nodes, monkeypatch):
    a, b = nodes(2)
    a.write("one", "1")
    exchange(a, b)
    stamp = a.file.stat()
    index = (a.dir / "lesson-index.md").stat()

    def unexpected(*_a, **_k):
        raise AssertionError("an idle tick must not open the file")
    monkeypatch.setattr(a.lesson_file, "_read", unexpected)
    monkeypatch.setattr(a.lessons, "_lessons_file_lock", unexpected)
    changes = a.conn.total_changes
    assert a.settle() is False
    assert a.conn.total_changes == changes and not a.conn.in_transaction
    assert (a.file.stat().st_mtime_ns, a.file.stat().st_ino) == (
        stamp.st_mtime_ns, stamp.st_ino)
    assert (a.dir / "lesson-index.md").stat().st_mtime_ns == index.st_mtime_ns


# ── mixed versions ──────────────────────────────────────────────────────────

def _as_0_36_1(vv):
    """The version vector an un-upgraded peer sends."""
    return {k: v for k, v in vv.items() if "|" not in k}


def test_an_old_peer_is_never_sent_lessons(nodes):
    a, _b = nodes(2)
    a.write("one", "1")
    a.write("two", "2")
    a.settle()
    a.remove("two")
    a.settle()
    old = _as_0_36_1(a.protocol.version_vector(a.conn))
    assert all(c["tbl"] != "lessons" for c in a.protocol.collect_changes(a.conn, {}))
    assert a.protocol.collect_changes(a.conn, old) == []


def test_lessons_older_than_other_traffic_arrive_after_the_upgrade(nodes):
    """While B was old it took A's newer threads. Its vector for A is then
    past A's lessons, which must still be sent once B knows the table."""
    a, b = nodes(2)
    a.write("rule", "text", at=OLD)
    a.settle()
    a.conn.execute("INSERT INTO threads(id,question,state,opened_at,last_touched_at)"
                   " VALUES('T1','q','active',1,1)")
    a.conn.commit()
    old = _as_0_36_1(b.protocol.version_vector(b.conn))
    b.protocol.apply_changes(b.conn, a.protocol.collect_changes(a.conn, old))
    assert b.protocol.version_vector(b.conn)[a.node_id] > a.hlc("rule")[0]
    exchange(a, b)
    assert b.slugs() == ["rule"]


# ── identity, sync off, transport ───────────────────────────────────────────

@pytest.mark.parametrize("with_file", [True, False])
def test_a_cloned_node_after_reset(nodes, fresh_mp, with_file):
    from threadkeeper.sync import reset_node
    a, b = nodes(2)
    a.write("one", "1", at=OLD)
    a.write("two", "2", at=OLD)
    a.settle()
    a.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    # B becomes a copy of A, on a machine that may have lessons of its own.
    b.conn.close()
    for leftover in b.dir.glob("db.sqlite*"):
        leftover.unlink()
    b.db.write_bytes(a.db.read_bytes())
    if with_file:
        b.file.write_text(b.lessons._HEADER + _section("local", "own", 50))
    assert reset_node.reset_node(b.db, do_apply=True) == 0
    b.conn = _open(b.db)
    assert b.node_id != a.node_id
    b.settle()
    expected = {"one", "two"} | ({"local"} if with_file else set())
    assert set(b.slugs()) == expected
    assert b.conn.execute(
        "SELECT COUNT(*) FROM sync_oplog WHERE tbl='lessons'").fetchone()[0] == 0
    b.write("three", "3")
    exchange(a, b)
    assert set(a.slugs()) == expected | {"three"}
    assert a.file.read_bytes() == b.file.read_bytes()


def test_a_node_without_sync_is_untouched(fresh_mp, tmp_path):
    from threadkeeper import lessons
    from threadkeeper.sync import lesson_file
    path = tmp_path / "plain.md"
    lessons.append_lesson("rule", "text", path=path)
    before = path.read_bytes(), path.stat().st_mtime_ns
    conn = fresh_mp["db"].get_db()
    try:
        assert lesson_file.reconcile(conn, path) is False
        assert lesson_file.peer_written(conn) == {}
        for table in ("lessons", "lesson_file_state", "lesson_file_meta"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    finally:
        conn.close()
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_exchange_over_http(nodes, monkeypatch):
    """The daemon and the listener do the file work themselves. Both run in
    one process here, so the lessons path follows the database in use."""
    from threadkeeper.sync import daemon, server
    a, b = nodes(2)
    a.write("from a", "text a")
    b.write("from b", "text b")
    real = a.lesson_file.reconcile

    def by_database(conn, path=None):
        db_file = conn.execute("PRAGMA database_list").fetchone()[2]
        return real(conn, a.file if os.path.samefile(db_file, a.db) else b.file)
    monkeypatch.setattr(a.lesson_file, "reconcile", by_database)
    monkeypatch.setattr(server, "get_db", lambda: _open(b.db))
    monkeypatch.setattr(server, "SYNC_TOKEN", "s3cret")
    monkeypatch.setattr(daemon, "SYNC_TOKEN", "s3cret")
    monkeypatch.setattr(daemon, "get_db", lambda: _open(a.db))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server._Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert daemon.sync_with_peer(url) == (1, 1)
        assert a.file.read_bytes() == b.file.read_bytes()
        assert daemon.sync_with_peer(url) == (0, 0)
    finally:
        httpd.shutdown()
    assert set(b.slugs()) == {"from-a", "from-b"}


def test_a_broken_lessons_file_does_not_stop_the_exchange(nodes, caplog):
    a, _b = nodes(2)
    a.file.write_bytes(b"\xff\xfe not utf-8")
    real = a.lesson_file.reconcile
    a.lesson_file.reconcile = lambda conn: real(conn, a.file)
    a.lesson_file.refresh(a.conn)
    a.lesson_file.refresh(a.conn)
    assert a.file.read_bytes() == b"\xff\xfe not utf-8"
    assert not a.conn.in_transaction
    assert sum("lesson sync failed" in r.message for r in caplog.records) == 1


def test_scheduled_curator_skips_lessons_written_on_a_peer(nodes, monkeypatch):
    from threadkeeper import curator
    a, b = nodes(2)
    a.write("mine", "text")
    b.write("theirs", "text")
    exchange(a, b)
    snapshot = [{"slug": i["slug"], "body": i["body"], "ts": i["ts"], "usage": {}}
                for i in a.lessons.iter_lessons(a.file)]
    planned = []

    def collect(_conn, _audit, lesson_snapshot, **_kw):
        planned.append([i["slug"] for i in lesson_snapshot])
        return [], 0, 0, 0
    monkeypatch.setattr(curator, "_collect_inventory_batches", collect)
    audit = {"skills": []}
    curator._plan_review(a.conn, audit, snapshot, "f", scheduled=True)
    # Edited here, not captured yet: it is this node's again.
    for item in snapshot:
        if item["slug"] == "theirs":
            item["body"] += " edited"
    curator._plan_review(a.conn, audit, snapshot, "f", scheduled=True)
    curator._plan_review(a.conn, audit, snapshot, "f", scheduled=False)
    assert [sorted(p) for p in planned] == [
        ["mine"], ["mine", "theirs"], ["mine", "theirs"]]
