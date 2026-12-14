"""Step 4: anti-entropy convergence. Three migrated DBs with distinct node
ids write concurrently; reconciling along a chain (A-B, B-C — no direct A-C)
must converge all three to the union, resolve concurrent edits by LWW, and
propagate deletes as tombstones. See docs/sync.md."""
from __future__ import annotations

import sqlite3


def _build_db(dbmod, migrate, path):
    """Materialize + migrate a standalone DB file at `path`."""
    old = dbmod.DB_PATH
    dbmod.DB_PATH = path
    # bootstrap_db latches once per process; force it to re-materialize schema
    # at this fresh path (the fixture only resets the latch once per test).
    dbmod.bootstrap_db(force=True)
    try:
        dbmod.get_db().close()
        assert migrate.apply(path, do_apply=True) == 0
    finally:
        dbmod.DB_PATH = old
        dbmod._BOOTSTRAPPED = False
    return path


def _open(path):
    c = sqlite3.connect(str(path))
    c.row_factory = sqlite3.Row
    return c


def _add_thread(conn, gen, question):
    tid = gen("T")
    conn.execute(
        "INSERT INTO threads(id,question,state,opened_at,last_touched_at)"
        " VALUES(?,?,?,?,?)", (tid, question, "active", 1, 1))
    conn.commit()  # capture trigger stamps hlc/origin
    return tid


def _questions(conn):
    return {r[0] for r in conn.execute(
        "SELECT question FROM threads WHERE deleted=0 OR deleted IS NULL")}


def test_three_node_convergence_lww_and_delete(fresh_mp, tmp_path):
    from threadkeeper.sync import migrate, protocol
    from threadkeeper.helpers import gen_global_id
    db = fresh_mp["db"]

    pa = _build_db(db, migrate, tmp_path / "A.sqlite")
    pb = _build_db(db, migrate, tmp_path / "B.sqlite")
    pc = _build_db(db, migrate, tmp_path / "C.sqlite")
    a, b, c = _open(pa), _open(pb), _open(pc)
    try:
        # concurrent independent writes on each node
        ta = _add_thread(a, gen_global_id, "from-A")
        _add_thread(b, gen_global_id, "from-B")
        _add_thread(c, gen_global_id, "from-C")

        # reconcile along a CHAIN only: A<->B, B<->C. No direct A<->C link.
        for _ in range(3):
            protocol.sync_pair(a, b)
            protocol.sync_pair(b, c)

        # transitive union: every node has all three (A's data reached C via B)
        for conn in (a, b, c):
            assert {"from-A", "from-B", "from-C"} <= _questions(conn)

        # concurrent edit of the SAME row on A and C → LWW by hlc.
        a.execute("UPDATE threads SET question='edited-on-A' WHERE id=?", (ta,))
        a.commit()
        c.execute("UPDATE threads SET question='edited-on-C' WHERE id=?", (ta,))
        c.commit()
        # Concurrent (non-causal) edits: LWW resolves by HLC total order, which
        # is NOT the same as wall order for two sub-millisecond-apart writes on
        # different nodes. Whichever edit carries the higher HLC must win, and
        # every node must converge on it.
        ha = a.execute("SELECT hlc FROM threads WHERE id=?", (ta,)).fetchone()[0]
        hc = c.execute("SELECT hlc FROM threads WHERE id=?", (ta,)).fetchone()[0]
        expected = "edited-on-C" if hc > ha else "edited-on-A"
        for _ in range(3):
            protocol.sync_pair(a, b)
            protocol.sync_pair(b, c)
        for conn in (a, b, c):
            q = conn.execute("SELECT question FROM threads WHERE id=?", (ta,)).fetchone()[0]
            assert q == expected, (conn, q, expected)

        # delete on B propagates everywhere (tombstone), no resurrection
        b.execute("DELETE FROM threads WHERE question='from-B'")
        b.commit()
        for _ in range(3):
            protocol.sync_pair(a, b)
            protocol.sync_pair(b, c)
        for conn in (a, b, c):
            assert "from-B" not in _questions(conn), conn

        # idempotent: another round changes nothing
        assert protocol.sync_pair(a, b) == (0, 0)
    finally:
        a.close(); b.close(); c.close()


def test_receive_advances_hlc_so_later_local_edit_wins(fresh_mp, tmp_path):
    """Blocker #1 regression: after receiving a clock-ahead remote row, a
    subsequent LOCAL edit must carry an HLC greater than the received value —
    otherwise LWW silently drops the user's edit on the next reconcile."""
    from threadkeeper.sync import migrate, protocol
    from threadkeeper.sync import identity as sync_id
    from threadkeeper.helpers import gen_global_id
    db = fresh_mp["db"]

    pa = _build_db(db, migrate, tmp_path / "A.sqlite")
    pb = _build_db(db, migrate, tmp_path / "B.sqlite")
    a, b = _open(pa), _open(pb)
    try:
        # Skew B's clock ~60s into the future, then write a row on B.
        future = sync_id._now_ms() + 60_000
        b.execute("UPDATE sync_state SET hlc_phys_ms=?, hlc_counter=0 WHERE id=1",
                  (future,))
        b.commit()
        tid = _add_thread(b, gen_global_id, "from-B-future")

        # A pulls B's future-clocked row.
        protocol.apply_changes(a, protocol.collect_changes(b, protocol.version_vector(a)))

        # The user edits that row locally on A (A's wall clock is normal).
        a.execute("UPDATE threads SET question='edited-on-A' WHERE id=?", (tid,))
        a.commit()

        a_hlc = a.execute("SELECT hlc FROM threads WHERE id=?", (tid,)).fetchone()[0]
        b_hlc = b.execute("SELECT hlc FROM threads WHERE id=?", (tid,)).fetchone()[0]
        assert a_hlc > b_hlc, f"local edit hlc {a_hlc!r} !> received {b_hlc!r}"

        # Reconcile: both nodes must converge on A's edit (LWW picks the later write).
        for _ in range(2):
            protocol.sync_pair(a, b)
        for conn in (a, b):
            q = conn.execute("SELECT question FROM threads WHERE id=?",
                             (tid,)).fetchone()[0]
            assert q == "edited-on-A", (conn, q)
    finally:
        a.close(); b.close()


def test_sync_recomputes_missing_embeddings(fresh_mp, tmp_path):
    """F4 regression: embeddings are stripped from the wire, so a synced concept
    (or dialog row) lands with NULL embedding and must be re-embedded locally
    during rebuild_derived — else it is invisible to semantic search."""
    from threadkeeper.config import SEMANTIC_AVAILABLE
    if not SEMANTIC_AVAILABLE:
        import pytest
        pytest.skip("needs embeddings")
    from threadkeeper.sync import migrate, protocol
    from threadkeeper.helpers import gen_global_id
    db = fresh_mp["db"]
    pa = _build_db(db, migrate, tmp_path / "A.sqlite")
    pb = _build_db(db, migrate, tmp_path / "B.sqlite")
    a, b = _open(pa), _open(pb)
    try:
        cid = gen_global_id("C")
        a.execute("INSERT INTO concepts(id,description,registered_at) VALUES(?,?,?)",
                  (cid, "octopus camouflage behaviour", 1))
        a.commit()
        protocol.sync_pair(a, b)
        # B received the concept (content) and re-embedded it locally.
        emb = b.execute("SELECT embedding FROM concepts WHERE id=?", (cid,)).fetchone()[0]
        assert emb is not None, "synced concept embedding was not recomputed on B"
    finally:
        a.close()
        b.close()


def test_apply_preserves_local_embedding_on_unchanged_content(fresh_mp):
    """F4 regression: a winning remote put must not clobber the local embedding
    (never shipped) when the embed-source text is unchanged."""
    from threadkeeper.sync import migrate, protocol
    from threadkeeper.helpers import gen_global_id
    db = fresh_mp["db"]
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0
    conn = db.get_db()
    try:
        cid = gen_global_id("C")
        conn.execute(
            "INSERT INTO concepts(id,description,embedding,embed_backend,registered_at)"
            " VALUES(?,?,?,?,?)", (cid, "same text", b"\x01\x02\x03\x04", "onnx", 1))
        conn.commit()
        # a remote put with the SAME description but a dominating hlc
        row = dict(conn.execute("SELECT * FROM concepts WHERE id=?", (cid,)).fetchone())
        row.pop("embedding", None)
        row.pop("embed_backend", None)
        newer = "999999999999999:000000:Npeer"
        row["hlc"] = newer
        row["origin_node"] = "Npeer"
        assert protocol.apply_changes(
            conn, [{"tbl": "concepts", "op": "put", "hlc": newer,
                    "origin": "Npeer", "row": row}]) == 1
        emb = conn.execute("SELECT embedding FROM concepts WHERE id=?", (cid,)).fetchone()[0]
        assert emb == b"\x01\x02\x03\x04", "local embedding clobbered on unchanged-content upsert"
    finally:
        conn.close()


def test_push_embedding_backfill_is_bounded(fresh_mp, tmp_path):
    """R3-F regression: /sync/push (rebuild_derived) must re-embed at most the
    budget per call so a large corpus can't blow the client timeout; the
    remainder is finished by later (background) passes."""
    from threadkeeper.config import SEMANTIC_AVAILABLE
    if not SEMANTIC_AVAILABLE:
        import pytest
        pytest.skip("needs embeddings")
    from threadkeeper.sync import migrate, protocol
    from threadkeeper.ingest import _backfill_sync_embeddings
    from threadkeeper.helpers import gen_global_id
    db = fresh_mp["db"]
    _build_db(db, migrate, tmp_path / "A.sqlite")
    conn = _open(tmp_path / "A.sqlite")
    try:
        # seed more NULL-embedding concepts than the push budget
        for i in range(5):
            conn.execute(
                "INSERT INTO concepts(id,description,registered_at) VALUES(?,?,?)",
                (gen_global_id("C"), f"anteater fact number {i}", 1))
        conn.commit()

        def _null():
            return conn.execute(
                "SELECT COUNT(*) FROM concepts WHERE embedding IS NULL").fetchone()[0]
        assert _null() == 5

        # one bounded pass processes no more than the budget
        did = _backfill_sync_embeddings(conn, max_rows=2)
        assert did == 2, did
        assert _null() == 3

        # subsequent bounded passes finish the remainder
        _backfill_sync_embeddings(conn, max_rows=2)
        _backfill_sync_embeddings(conn, max_rows=2)
        assert _null() == 0

        # the /sync/push path honors the module budget: shrink it and confirm
        # rebuild_derived leaves the excess for later.
        for i in range(3):
            conn.execute(
                "INSERT INTO concepts(id,description,registered_at) VALUES(?,?,?)",
                (gen_global_id("C"), f"badger fact {i}", 1))
        conn.commit()
        import threadkeeper.sync.protocol as pmod
        old = pmod._SYNC_EMBED_PUSH_BUDGET
        pmod._SYNC_EMBED_PUSH_BUDGET = 1
        try:
            protocol.rebuild_derived(conn)
        finally:
            pmod._SYNC_EMBED_PUSH_BUDGET = old
        assert _null() == 2, "rebuild_derived exceeded the push budget"
    finally:
        conn.close()


def test_background_embedding_backfill_is_not_an_lww_write(
    fresh_mp, tmp_path, monkeypatch,
):
    """A derived embedding update must not re-stamp a replicated note.

    Otherwise a background backfill on B can get a higher HLC than a concurrent
    content edit on A and make the old content win LWW. This covers the actual
    bounded background helper used after /sync/push leaves NULL rows behind.
    """
    import numpy as np

    from threadkeeper import embeddings, ingest
    from threadkeeper.sync import migrate, protocol
    from threadkeeper.sync import identity as sync_id
    from threadkeeper.helpers import gen_global_id

    db = fresh_mp["db"]
    pa = _build_db(db, migrate, tmp_path / "A.sqlite")
    pb = _build_db(db, migrate, tmp_path / "B.sqlite")
    a, b = _open(pa), _open(pb)
    try:
        tid = _add_thread(a, gen_global_id, "embedding-race")
        nid = gen_global_id("")
        a.execute(
            "INSERT INTO notes(id,thread_id,content,kind,created_at) "
            "VALUES(?,?,?,?,?)",
            (nid, tid, "old content", "move", 1),
        )
        a.commit()

        # Model a note beyond the bounded /sync/push slice.
        old_budget = protocol._SYNC_EMBED_PUSH_BUDGET
        protocol._SYNC_EMBED_PUSH_BUDGET = 0
        try:
            protocol.sync_pair(a, b)
        finally:
            protocol._SYNC_EMBED_PUSH_BUDGET = old_budget
        before = b.execute(
            "SELECT origin_node,hlc FROM notes WHERE id=?", (nid,)
        ).fetchone()
        oplog_before = b.execute("SELECT COUNT(*) FROM sync_oplog").fetchone()[0]

        # A real user edit races with B's later derived-only backfill.
        a.execute("UPDATE notes SET content='user edit wins' WHERE id=?", (nid,))
        a.commit()
        future = sync_id._now_ms() + 120_000
        b.execute(
            "UPDATE sync_state SET hlc_phys_ms=?,hlc_counter=0 WHERE id=1",
            (future,),
        )
        b.commit()

        monkeypatch.setattr(fresh_mp["config"], "SEMANTIC_AVAILABLE", True)
        monkeypatch.setattr(
            embeddings,
            "encode_many",
            lambda texts: np.zeros(
                (len(texts), fresh_mp["config"].EMBED_DIM), dtype="float32"
            ),
        )
        assert ingest._backfill_background_embeddings(b, max_rows=20) == 1

        after = b.execute(
            "SELECT origin_node,hlc,embedding FROM notes WHERE id=?", (nid,)
        ).fetchone()
        assert b.execute(
            "SELECT embedding FROM embedding_generation_vectors "
            "WHERE memory_kind='note' AND memory_id=? AND generation=?",
            (nid, embeddings.embedding_fingerprint()),
        ).fetchone()[0] is not None
        assert (after["origin_node"], after["hlc"]) == (
            before["origin_node"], before["hlc"]
        )
        assert (
            b.execute("SELECT COUNT(*) FROM sync_oplog").fetchone()[0]
            == oplog_before
        )

        # Reconcile the user edit. With no synthetic B-side LWW write, the edit
        # must win on both replicas despite B's future local clock.
        protocol.sync_pair(a, b)
        for conn in (a, b):
            assert conn.execute(
                "SELECT content FROM notes WHERE id=?", (nid,)
            ).fetchone()[0] == "user edit wins"
    finally:
        a.close()
        b.close()


def test_apply_changes_rejects_column_names_the_table_lacks(fresh_mp, tmp_path):
    import pytest
    from threadkeeper.sync import migrate, protocol

    conn = _open(_build_db(fresh_mp["db"], migrate, tmp_path / "A.sqlite"))
    injected = "question) SELECT ?1, (SELECT group_concat(name) FROM sqlite_master) WHERE ?2 IS NOT NULL --"
    change = {"tbl": "threads", "op": "put", "hlc": "9", "origin": "peer",
              "row": {"id": "Tinjected", injected: "x"}}
    try:
        with pytest.raises(protocol.UnknownColumnError):
            protocol.apply_changes(conn, [change])
        conn.rollback()
        stored = conn.execute(
            "SELECT 1 FROM threads WHERE id='Tinjected'").fetchone()
        assert stored is None
    finally:
        conn.close()


# ── merge path: in-place updates, atomic LWW, search index consistency ──────

def _merge(src, dst):
    """One direction of a reconcile, without the derived-index rebuild, so the
    assertions below hold for the merge itself."""
    from threadkeeper.sync import protocol
    return protocol.apply_changes(
        dst, protocol.collect_changes(src, protocol.version_vector(dst)))


def _fts_ok(conn, fts):
    # The check is an INSERT, so sqlite3 opens a transaction for it; end it
    # either way so the probe leaves the connection as it found it.
    try:
        conn.execute(f"INSERT INTO {fts}({fts}, rank) VALUES('integrity-check', 1)")
        conn.commit()
        return True
    except sqlite3.DatabaseError:
        conn.rollback()
        return False


def _match(conn, table, fts, term):
    return conn.execute(
        f"SELECT COUNT(*) FROM {table} s JOIN {fts} f ON f.rowid=s.rowid "
        f"WHERE {fts} MATCH ?", (term,)).fetchone()[0]


def _pair(fresh_mp, tmp_path):
    from threadkeeper.sync import migrate
    db = fresh_mp["db"]
    a = _open(_build_db(db, migrate, tmp_path / "A.sqlite"))
    b = _open(_build_db(db, migrate, tmp_path / "B.sqlite"))
    return a, b


def _add_note_and_message(conn, gen, tid, note_text, message_text,
                          session="s1"):
    nid, uuid = gen(""), gen("")
    conn.execute(
        "INSERT INTO notes(id,thread_id,content,kind,created_at) "
        "VALUES(?,?,?,?,?)", (nid, tid, note_text, "move", 1))
    conn.execute(
        "INSERT INTO dialog_messages(uuid,session_id,source,role,content,created_at) "
        "VALUES(?,?,?,?,?,?)", (uuid, session, "test", "user", message_text, 1))
    conn.commit()
    return nid, uuid


def test_merge_keeps_search_indexes_consistent_in_both_directions(fresh_mp, tmp_path):
    """Insert, update and delete of a note and a message, A→B then B→A: the
    new term is found, the old one is not, and both external-content FTS
    indexes agree with their tables — with no ingester and no rebuild."""
    from threadkeeper.helpers import gen_global_id
    a, b = _pair(fresh_mp, tmp_path)
    try:
        tid = _add_thread(a, gen_global_id, "search consistency")
        nid, uuid = _add_note_and_message(
            a, gen_global_id, tid, "alpha zebra", "alpha quokka")

        for src, dst in ((a, b), (b, a)):
            _merge(src, dst)
        assert _match(b, "notes", "notes_fts", "zebra") == 1
        assert _match(b, "dialog_messages", "dialog_fts", "quokka") == 1

        a.execute("UPDATE notes SET content='beta yak' WHERE id=?", (nid,))
        a.execute("UPDATE dialog_messages SET content='beta walrus' WHERE uuid=?", (uuid,))
        a.commit()
        _merge(a, b)
        assert _match(b, "notes", "notes_fts", "yak") == 1
        assert _match(b, "notes", "notes_fts", "zebra") == 0
        assert _match(b, "dialog_messages", "dialog_fts", "walrus") == 1
        assert _match(b, "dialog_messages", "dialog_fts", "quokka") == 0
        assert _fts_ok(b, "notes_fts") and _fts_ok(b, "dialog_fts")

        # the other direction: B edits, then deletes
        b.execute("UPDATE notes SET content='gamma ibex' WHERE id=?", (nid,))
        b.commit()
        _merge(b, a)
        assert _match(a, "notes", "notes_fts", "ibex") == 1
        assert _match(a, "notes", "notes_fts", "yak") == 0
        b.execute("DELETE FROM dialog_messages WHERE uuid=?", (uuid,))
        b.commit()
        _merge(b, a)
        assert _match(a, "dialog_messages", "dialog_fts", "walrus") == 0
        assert a.execute(
            "SELECT COUNT(*) FROM dialog_messages WHERE uuid=?", (uuid,)
        ).fetchone()[0] == 0
        for conn in (a, b):
            assert _fts_ok(conn, "notes_fts") and _fts_ok(conn, "dialog_fts")
    finally:
        a.close(); b.close()


def test_merge_keeps_rowid_of_an_updated_row(fresh_mp, tmp_path):
    from threadkeeper.helpers import gen_global_id
    a, b = _pair(fresh_mp, tmp_path)
    try:
        tid = _add_thread(a, gen_global_id, "rowid")
        nid, _ = _add_note_and_message(a, gen_global_id, tid, "one", "two")
        _merge(a, b)
        before = b.execute("SELECT rowid FROM notes WHERE id=?", (nid,)).fetchone()[0]
        a.execute("UPDATE notes SET content='three' WHERE id=?", (nid,))
        a.commit()
        _merge(a, b)
        assert b.execute(
            "SELECT rowid, content FROM notes WHERE id=?", (nid,)
        ).fetchone()[:] == (before, "three")
    finally:
        a.close(); b.close()


def test_merge_invalidates_the_local_vector_only_when_text_changes(fresh_mp, tmp_path):
    """A metadata-only update keeps the local vector; a text change clears the
    tag in the same merge, so the vector of the old text is out of search
    until maintenance recomputes it."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync.capture import applying_guard
    a, b = _pair(fresh_mp, tmp_path)
    try:
        tid = _add_thread(a, gen_global_id, "vectors")
        nid, uuid = _add_note_and_message(a, gen_global_id, tid, "note body", "message body")
        cid = gen_global_id("C")
        a.execute("INSERT INTO concepts(id,description,registered_at) VALUES(?,?,?)",
                  (cid, "concept body", 1))
        a.commit()
        _merge(a, b)
        with applying_guard(b):
            for table, key, value in (("notes", "id", nid),
                                      ("dialog_messages", "uuid", uuid),
                                      ("concepts", "id", cid)):
                b.execute(f"UPDATE {table} SET embedding=?, embed_backend='gen' "
                          f"WHERE {key}=?", (b"\x01\x02\x03\x04", value))
        b.commit()

        def _vector(table, key, value):
            return b.execute(
                f"SELECT embedding, embed_backend FROM {table} WHERE {key}=?",
                (value,)).fetchone()[:]

        # metadata only
        a.execute("UPDATE notes SET kind='insight' WHERE id=?", (nid,))
        a.execute("UPDATE dialog_messages SET role='assistant' WHERE uuid=?", (uuid,))
        a.execute("UPDATE concepts SET confidence='high' WHERE id=?", (cid,))
        a.commit()
        _merge(a, b)
        assert b.execute("SELECT kind FROM notes WHERE id=?", (nid,)).fetchone()[0] == "insight"
        for args in (("notes", "id", nid), ("dialog_messages", "uuid", uuid),
                     ("concepts", "id", cid)):
            assert _vector(*args) == (b"\x01\x02\x03\x04", "gen"), args

        # text
        a.execute("UPDATE notes SET content='note body v2' WHERE id=?", (nid,))
        a.execute("UPDATE dialog_messages SET content='message body v2' WHERE uuid=?", (uuid,))
        a.execute("UPDATE concepts SET description='concept body v2' WHERE id=?", (cid,))
        a.commit()
        _merge(a, b)
        for args in (("notes", "id", nid), ("dialog_messages", "uuid", uuid),
                     ("concepts", "id", cid)):
            assert _vector(*args) == (None, None), args
    finally:
        a.close(); b.close()


def test_merge_drops_the_vec0_vector_of_changed_text_until_maintenance(
    fresh_mp, tmp_path, monkeypatch,
):
    import numpy as np
    import pytest
    from threadkeeper import embeddings, ingest
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import migrate
    from threadkeeper.sync.capture import applying_guard

    db = fresh_mp["db"]
    a = _open(_build_db(db, migrate, tmp_path / "A.sqlite"))
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0
    b = db.get_db()  # the receiving side, with sqlite-vec loaded
    try:
        if not db.vec_available():
            pytest.skip("sqlite-vec extension not available in this environment")
        b.execute(
            "UPDATE embedding_generation_state SET active_generation=?, state='ready' "
            "WHERE id=1", (embeddings.embedding_fingerprint(contextual=False),))
        b.commit()
        monkeypatch.setattr(fresh_mp["config"], "SEMANTIC_AVAILABLE", True)
        monkeypatch.setattr(
            embeddings, "encode_many",
            lambda texts: np.zeros((len(texts), fresh_mp["config"].EMBED_DIM), dtype="float32"))

        def _in_vec():
            return b.execute(
                "SELECT 1 FROM notes_vec_map m JOIN notes_vec v ON v.rowid=m.rowid "
                "WHERE m.gid=?", (nid,)).fetchone() is not None

        tid = _add_thread(a, gen_global_id, "vec0")
        nid, _ = _add_note_and_message(a, gen_global_id, tid, "old text", "msg")
        _merge(a, b)
        with applying_guard(b):
            assert ingest._backfill_sync_embeddings(b) >= 1
        assert _in_vec()

        a.execute("UPDATE notes SET content='new text' WHERE id=?", (nid,))
        a.commit()
        _merge(a, b)
        assert not _in_vec(), "vector of the old text is still searchable"
        assert b.execute(
            "SELECT embed_backend FROM notes WHERE id=?", (nid,)).fetchone()[0] is None

        with applying_guard(b):
            assert ingest._backfill_sync_embeddings(b) == 1
        assert _in_vec()
    finally:
        a.close(); b.close()


def test_subject_change_invalidates_dependent_contextual_vectors(fresh_mp, tmp_path):
    """A note's contextual source includes its thread's question. Changing the
    question on a peer leaves the note body untouched, yet the note's stored
    contextual vector must stop matching its source."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.memory_compat import source_hash
    a, b = _pair(fresh_mp, tmp_path)
    try:
        tid = _add_thread(a, gen_global_id, "original subject")
        nid, _ = _add_note_and_message(a, gen_global_id, tid, "short body", "msg")
        _merge(a, b)
        doc = b.execute(
            "SELECT embedding_text FROM retrieval_documents "
            "WHERE memory_kind='note' AND memory_id=?", (nid,)).fetchone()[0]
        assert "original subject" in doc
        stored_hash = source_hash("note", doc)
        b.execute("UPDATE retrieval_documents SET dirty=0 "
                  "WHERE memory_kind='note' AND memory_id=?", (nid,))
        b.commit()

        a.execute("UPDATE threads SET question='changed subject' WHERE id=?", (tid,))
        a.commit()
        _merge(a, b)
        text, dirty = b.execute(
            "SELECT embedding_text, dirty FROM retrieval_documents "
            "WHERE memory_kind='note' AND memory_id=?", (nid,)).fetchone()[:]
        assert "changed subject" in text and "original subject" not in text
        assert dirty == 1
        assert source_hash("note", text) != stored_hash
    finally:
        a.close(); b.close()


def test_lww_decision_and_write_are_atomic_with_a_concurrent_local_edit(
    fresh_mp, tmp_path, monkeypatch,
):
    """While a changeset is being merged no local edit can slip in between the
    HLC comparison and the write. The edit lands after the merge, from a clock
    that dominates it, and re-delivering the changeset cannot overwrite it."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import migrate, protocol
    db = fresh_mp["db"]
    pa = _build_db(db, migrate, tmp_path / "A.sqlite")
    pb = _build_db(db, migrate, tmp_path / "B.sqlite")
    a, b = _open(pa), _open(pb)
    try:
        tid = _add_thread(a, gen_global_id, "v1")
        _merge(a, b)
        a.execute("UPDATE threads SET question='remote edit' WHERE id=?", (tid,))
        a.commit()
        changes = protocol.collect_changes(a, protocol.version_vector(b))
        incoming_hlc = max(c["hlc"] for c in changes)

        blocked = []
        original = protocol._has_newer_tombstone

        def probe(conn, table, gid, hlc):
            if not blocked:
                other = sqlite3.connect(str(pb), timeout=0.2)
                try:
                    other.execute("UPDATE threads SET question='local edit' WHERE id=?", (tid,))
                    other.commit()
                    blocked.append("not blocked")
                except sqlite3.OperationalError as exc:
                    blocked.append(str(exc))
                finally:
                    other.close()
            return original(conn, table, gid, hlc)

        monkeypatch.setattr(protocol, "_has_newer_tombstone", probe)
        assert protocol.apply_changes(b, changes) >= 1
        assert blocked and "locked" in blocked[0], blocked

        other = sqlite3.connect(str(pb))
        try:
            other.execute("UPDATE threads SET question='local edit' WHERE id=?", (tid,))
            other.commit()
        finally:
            other.close()
        local_hlc = b.execute("SELECT hlc FROM threads WHERE id=?", (tid,)).fetchone()[0]
        assert local_hlc > incoming_hlc
        protocol.apply_changes(b, changes)  # redelivery
        assert b.execute(
            "SELECT question FROM threads WHERE id=?", (tid,)).fetchone()[0] == "local edit"
    finally:
        a.close(); b.close()


def test_failed_changeset_is_rolled_back_whole(fresh_mp, tmp_path):
    import pytest
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import protocol
    a, b = _pair(fresh_mp, tmp_path)
    try:
        _add_thread(a, gen_global_id, "would be merged")
        changes = protocol.collect_changes(a, {})
        bad = dict(changes[0])
        bad["row"] = dict(bad["row"], no_such_column=1)
        clock = b.execute("SELECT hlc_phys_ms, hlc_counter FROM sync_state").fetchone()[:]
        with pytest.raises(protocol.UnknownColumnError):
            protocol.apply_changes(b, changes + [bad])
        assert "would be merged" not in _questions(b)
        assert b.execute(
            "SELECT hlc_phys_ms, hlc_counter FROM sync_state").fetchone()[:] == clock
        assert not b.in_transaction
    finally:
        a.close(); b.close()


def test_redelivered_delete_is_recorded_once(fresh_mp, tmp_path):
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import protocol
    a, b = _pair(fresh_mp, tmp_path)
    try:
        tid = _add_thread(a, gen_global_id, "to delete")
        _merge(a, b)
        a.execute("DELETE FROM threads WHERE id=?", (tid,))
        a.commit()
        changes = [c for c in protocol.collect_changes(a, protocol.version_vector(b))
                   if c["op"] == "del"]
        assert changes
        for _ in range(3):
            protocol.apply_changes(b, changes)
        assert b.execute(
            "SELECT COUNT(*) FROM sync_oplog WHERE tbl='threads' AND gid=? AND op='del'",
            (tid,)).fetchone()[0] == 1
    finally:
        a.close(); b.close()


# ── one-off search index repair ─────────────────────────────────────────────

def _old_merge_put(conn, table, row):
    """What the previous release did to an existing row: INSERT OR REPLACE."""
    from threadkeeper.sync.capture import applying_guard
    cols = list(row)
    with applying_guard(conn):
        conn.execute(
            f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) "
            f"VALUES ({','.join('?' for _ in cols)})", [row[c] for c in cols])
    conn.commit()


def _row(conn, table, key, value):
    r = conn.execute(f"SELECT * FROM {table} WHERE {key}=?", (value,)).fetchone()
    return {k: r[k] for k in r.keys() if k not in ("embedding", "embed_backend")}


def _clear_marker(conn):
    from threadkeeper import vector_maintenance as vm
    conn.execute(f"DELETE FROM {vm.STATE_TABLE} WHERE name='search_index_repair'")
    conn.commit()


def _stale_store(fresh_mp, tmp_path, name="B.sqlite"):
    """A current-version store whose FTS indexes were left stale by the old
    merge path. No backup/restore in between: that would rebuild the index."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import migrate
    path = _build_db(fresh_mp["db"], migrate, tmp_path / name)
    conn = _open(path)
    tid = _add_thread(conn, gen_global_id, "stale")
    nid, uuid = _add_note_and_message(conn, gen_global_id, tid, "old noteterm", "old dialogterm")
    _old_merge_put(conn, "notes", dict(_row(conn, "notes", "id", nid), content="new noteterm"))
    _old_merge_put(conn, "dialog_messages",
                   dict(_row(conn, "dialog_messages", "uuid", uuid), content="new dialogterm"))
    _clear_marker(conn)
    return path, conn, tid, nid, uuid


def test_old_merge_path_left_fts_stale_and_repair_fixes_it_once(
    fresh_mp, tmp_path, monkeypatch,
):
    from threadkeeper.sync import index_repair, protocol
    _path, conn, _tid, nid, _uuid = _stale_store(fresh_mp, tmp_path)
    try:
        # the damage is real: the indexes disagree with their tables
        assert not _fts_ok(conn, "notes_fts")
        assert not _fts_ok(conn, "dialog_fts")
        assert not index_repair.verified(conn)

        assert index_repair.ensure(conn) is True
        assert index_repair.verified(conn)
        assert _fts_ok(conn, "notes_fts") and _fts_ok(conn, "dialog_fts")
        assert _match(conn, "notes", "notes_fts", "old") == 0
        assert _match(conn, "notes", "notes_fts", "new") == 1

        # the first incoming update now works against a consistent index
        row = _row(conn, "notes", "id", nid)
        newer = "9" + row["hlc"][1:]
        row.update(content="merged noteterm", hlc=newer, origin_node="Npeer")
        assert protocol.apply_changes(
            conn, [{"tbl": "notes", "op": "put", "hlc": newer,
                    "origin": "Npeer", "row": row}]) == 1
        assert _match(conn, "notes", "notes_fts", "merged") == 1
        assert _fts_ok(conn, "notes_fts")

        # a later start does not repeat the work
        def _must_not_run(_conn):
            raise AssertionError("repair ran again")
        monkeypatch.setattr(index_repair, "_repair", _must_not_run)
        assert index_repair.ensure(conn) is True
    finally:
        conn.close()


def test_two_processes_starting_together_repair_once(fresh_mp, tmp_path, monkeypatch):
    import threading
    import time as _time
    from threadkeeper.sync import index_repair
    path, conn, *_ = _stale_store(fresh_mp, tmp_path)
    conn.close()
    calls = []
    original = index_repair._repair

    def slow_repair(c):
        calls.append(1)
        _time.sleep(0.3)
        return original(c)

    monkeypatch.setattr(index_repair, "_repair", slow_repair)
    results = []

    def start():
        c = sqlite3.connect(str(path), timeout=10)
        try:
            results.append(index_repair.ensure(c))
        finally:
            c.close()

    threads = [threading.Thread(target=start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [True, True]
    assert len(calls) == 1


def test_failed_repair_leaves_no_marker_and_keeps_merges_off(
    fresh_mp, tmp_path, monkeypatch,
):
    import pytest
    from threadkeeper.sync import index_repair, protocol
    _path, conn, *_ = _stale_store(fresh_mp, tmp_path)
    try:
        original = index_repair._repair

        def broken(c):
            c.execute("INSERT INTO notes_fts(notes_fts) VALUES('rebuild')")
            raise sqlite3.DatabaseError("simulated repair failure")

        monkeypatch.setattr(index_repair, "_repair", broken)
        assert index_repair.ensure(conn) is False
        assert not index_repair.verified(conn)
        assert not conn.in_transaction
        assert not _fts_ok(conn, "notes_fts"), "the partial repair was not rolled back"
        with pytest.raises(protocol.SyncBusyError):
            protocol.apply_changes(conn, [])

        monkeypatch.setattr(index_repair, "_repair", original)
        assert index_repair.ensure(conn) is True  # the next start succeeds
        assert protocol.apply_changes(conn, []) == 0
    finally:
        conn.close()


def test_repair_rederives_documents_whose_subject_was_replaced(fresh_mp, tmp_path):
    """The old merge path moved a conversation's first message to another
    session without refreshing the documents of the session it left: they kept
    the old subject, and so did their contextual vectors' source."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import index_repair, migrate
    conn = _open(_build_db(fresh_mp["db"], migrate, tmp_path / "B.sqlite"))
    try:
        first, reply = gen_global_id(""), gen_global_id("")
        conn.execute(
            "INSERT INTO dialog_messages(uuid,session_id,source,role,content,created_at) "
            "VALUES(?,?,?,?,?,?)", (first, "s1", "test", "user", "oldsubject question", 1))
        conn.execute(
            "INSERT INTO dialog_messages(uuid,session_id,source,role,content,created_at) "
            "VALUES(?,?,?,?,?,?)", (reply, "s1", "test", "assistant", "short reply", 2))
        conn.commit()

        def _doc():
            return conn.execute(
                "SELECT embedding_text, dirty FROM retrieval_documents "
                "WHERE memory_kind='dialog' AND memory_id=?", (reply,)).fetchone()[:]

        assert "oldsubject" in _doc()[0]
        conn.execute("UPDATE retrieval_documents SET dirty=0")
        conn.commit()
        _old_merge_put(conn, "dialog_messages",
                       dict(_row(conn, "dialog_messages", "uuid", first), session_id="s2"))
        assert "oldsubject" in _doc()[0], "precondition: the old path left it stale"
        _clear_marker(conn)

        assert index_repair.ensure(conn) is True
        text, dirty = _doc()
        assert "oldsubject" not in text
        assert dirty == 1, "the changed document must be re-embedded"
        assert conn.execute(
            "SELECT COUNT(*) FROM retrieval_documents d JOIN retrieval_fts f "
            "ON f.rowid=d.rowid WHERE retrieval_fts MATCH 'oldsubject' "
            "AND d.memory_id=?", (reply,)).fetchone()[0] == 0
        assert _fts_ok(conn, "retrieval_fts")
    finally:
        conn.close()


def test_repair_does_not_create_documents_a_store_never_had(fresh_mp, tmp_path):
    """A store upgraded from an older release has retrieval documents only for
    rows written since. The one-off check repairs what exists; it must not
    build the rest under the writer lock."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import index_repair, migrate
    conn = _open(_build_db(fresh_mp["db"], migrate, tmp_path / "B.sqlite"))
    try:
        tid = _add_thread(conn, gen_global_id, "upgraded")
        old_note, _ = _add_note_and_message(conn, gen_global_id, tid, "old body", "old msg")
        new_note, _ = _add_note_and_message(conn, gen_global_id, tid, "new body", "new msg")
        conn.execute("DELETE FROM retrieval_documents WHERE memory_id=?", (old_note,))
        conn.commit()
        _clear_marker(conn)

        assert index_repair.ensure(conn) is True
        present = {r[0] for r in conn.execute(
            "SELECT memory_id FROM retrieval_documents WHERE memory_kind='note'")}
        assert new_note in present and old_note not in present
        assert _fts_ok(conn, "retrieval_fts")
    finally:
        conn.close()
