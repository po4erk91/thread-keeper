"""Thread-lifecycle and brief MCP tools.

Extracted from server.py. Provides the core thread state-machine
(open/note/close/idle), the conversation-start brief/context tools,
generic search/compost utilities, and the format-evolution
suggestion box.
"""

import sqlite3
import time
from typing import Optional

from mcp.server.mcpserver import Context

from .._mcp import read_tool, write_tool, structured_result
from ..tool_schemas import ContextStatus, SearchResults
from ..evidence import search_result
from ..db import get_db, read_db, run_write
from ..helpers import gen_thread_id, fmt_age, q
from .. import identity
from ..identity import _ensure_session, _detect_self_cid, _emit
from ..embeddings import _embed, _vec_upsert_note, _notes_mapped, embed_tag
from ..memory_compat import memory_provenance
from ..retrieval import retrieve_notes
from ..brief import render_brief, render_context
from ..project_scope import format_provenance, resolve_write_scope
from ..config import WRITE_ORIGIN
from ..authority import can_stamp, stamp


def _note_gid(conn, rowid):
    """The note's sync id for the vec mirror: on a migrated DB the note's TEXT
    global id (resolved from the just-inserted rowid), else the integer rowid."""
    if _notes_mapped(conn):
        r = conn.execute("SELECT id FROM notes WHERE rowid=?", (rowid,)).fetchone()
        if r is not None:
            return r[0]
    return rowid


@read_tool()
def brief(query: str = "", k: int = 6, scope: str = "full") -> str:
    """Compact Claude-native memory brief. CALL AT THE START OF EVERY CONVERSATION.

    Format is dense, structural, not designed for human reading. Pass the user's
    first message as `query` to inline semantically relevant past notes.

    `scope` controls how much is rendered (context-footprint knob):
      'full'  (default) — the complete brief: static memory (core_memory, style,
              verbatim, user_model, concepts, weak_spots) + live working set +
              nudges. Use for the FIRST call of a session.
      'query' — only the live working set (ctx, inbox, tasks, threads) plus the
              query-relevant hits, skipping the static memory the SessionStart
              hook already injected once. Use for MID-SESSION calls so
              brief(query=...) doesn't re-emit the whole blob each turn.
    """
    identity.ensure_session_started()
    # Sparse "hint shown" telemetry uses its own short run_write transaction;
    # the render connection stays query-only.
    with read_db() as conn:
        return render_brief(conn, query=query, k=k, scope=scope)


@read_tool()
def context() -> ContextStatus:
    """Runtime context: session id, age, semantic on/off, db path, thread counts.

    Returns structuredContent (ContextStatus) plus the legacy text block.
    The same snapshot is reachable read-only as the ``memory://context``
    resource — both render through ``brief.render_context``."""
    identity.ensure_session_started()
    with read_db() as conn:
        text, fields = render_context(conn)
        return structured_result(text, ContextStatus(**fields))


@write_tool()
def open_thread(question: str, parent_id: str = "",
                memory_scope: str = "project") -> str:
    """Open a thread. `question` should be terse (5-15 words, the open question).
    `parent_id` optional — pass an existing ID like 'T7f3' for a child. Returns new ID."""
    identity.ensure_session_started()
    parent = parent_id.strip() or None

    def _write(conn: sqlite3.Connection) -> str:
        now = int(time.time())
        depth = 0
        project_id = None
        scope = memory_scope
        if parent:
            row = conn.execute(
                "SELECT depth, project_id, memory_scope FROM threads WHERE id=?", (parent,)
            ).fetchone()
            if not row:
                return f"ERR parent_not_found={parent}"
            depth = row["depth"] + 1
            project_id, scope = row["project_id"], row["memory_scope"]
        else:
            try:
                scope, project_id = resolve_write_scope(memory_scope)
            except ValueError as exc:
                return f"ERR {exc}"
        tid = gen_thread_id(conn)
        conn.execute(
            "INSERT INTO threads (id, question, state, parent_id, opened_at, "
            "last_touched_at, depth, project_id, memory_scope) VALUES (?,?,?,?,?,?,?,?,?)",
            (tid, question, "active", parent, now, now, depth, project_id, scope),
        )
        _emit(conn, "open_thread", target=tid, summary=question)
        return tid

    return run_write("open_thread", _write)


@write_tool()
def note(thread_id: str, content: str, kind: str = "move", source: str = "") -> str:
    """Add a note to a thread. Write terse, optimized for future-Claude.

    `kind`: 'move' (we tried/decided X), 'failed' (tried X, broke because Y),
    'insight' (crystallized observation), 'open_q' (something to come back to).

    Reopens the thread: a note on an `idle` OR `closed` thread revives it to
    `active`. Closed is not terminal — returning to a topic (adding a note)
    brings it back. This is what makes aggressive auto-close safe: the
    thread-janitor can close idle threads to harvest skills, and you just
    note() to pick any of them back up."""
    identity.ensure_session_started()
    # Model inference must finish before BEGIN IMMEDIATE so it never extends
    # the single-writer critical section.
    now = int(time.time())
    from ..retrieval_text import note_text
    from ..memory_compat import stage_vectors
    from ..embeddings import embedding_fingerprint
    with read_db() as source_conn:
        indexed_text = note_text(source_conn, thread_id, content, kind, now)
    emb = _embed(content)
    contextual_embedding = emb if indexed_text == content else _embed(indexed_text)

    def _write(conn: sqlite3.Connection) -> str:
        thread = conn.execute(
            "SELECT project_id, memory_scope FROM threads WHERE id=?", (thread_id,)
        ).fetchone()
        if not thread:
            return f"ERR thread_not_found={thread_id}"
        cur = conn.execute(
            "INSERT INTO notes (thread_id, content, kind, created_at, session_id, "
            "embedding, embed_backend, project_id, memory_scope) VALUES (?,?,?,?,?,?,?,?,?)",
            (thread_id, content, kind, now, identity._session_id,
             emb, embed_tag(emb), thread["project_id"], thread["memory_scope"]),
        )
        note_id = _note_gid(conn, cur.lastrowid)
        if not can_stamp(conn, "note", str(note_id), write_origin=WRITE_ORIGIN, source=source):
            raise ValueError("authority_source_unknown")
        if not stamp(
            conn, "note", str(note_id), write_origin=WRITE_ORIGIN,
            principal=identity._session_id or "unknown-principal", channel="mcp:note",
            source=source,
        ):
            raise ValueError("authority_stamp_failed")
        _vec_upsert_note(conn, note_id, emb)
        if contextual_embedding is not None:
            stage_vectors(conn, embedding_fingerprint(), "note", [(note_id, indexed_text)], [contextual_embedding])
        memory_provenance(
            conn, "note", note_id, source_event_kind=f"note:{kind}",
            source_event_id=thread_id, source_thread_id=thread_id,
        )
        conn.execute(
            "UPDATE threads SET last_touched_at=?, last_move=?, "
            "state=CASE WHEN state IN ('idle','closed') THEN 'active' ELSE state END "
            "WHERE id=?",
            (now, content[:90], thread_id),
        )
        _emit(conn, f"note:{kind}", target=thread_id, summary=content)
        return f"ok id={note_id}"

    try:
        return run_write("note", _write)
    except ValueError as exc:
        if str(exc).startswith("authority_"):
            return f"ERR {exc}"
        raise


@write_tool(idempotent=True)
def close_thread(thread_id: str, outcome: str) -> str:
    """Close a thread with a 5-15 word outcome."""
    identity.ensure_session_started()

    def _write(conn: sqlite3.Connection) -> str:
        thread = conn.execute(
            "SELECT project_id, memory_scope FROM threads WHERE id=?", (thread_id,)
        ).fetchone()
        if not thread:
            return f"ERR thread_not_found={thread_id}"
        now = int(time.time())
        conn.execute(
            "UPDATE threads SET state='closed', outcome=?, last_touched_at=? "
            "WHERE id=?",
            (outcome, now, thread_id),
        )
        _emit(conn, "close_thread", target=thread_id, summary=outcome)
        return "ok"

    result = run_write("close_thread", _write)
    if result != "ok":
        return result
    # Auto-review hook: if AUTO_REVIEW_ENABLED and this is a rich thread,
    # fire background review immediately. Best-effort — never raise.
    conn = None
    try:
        from ..nudges import auto_review_should_fire
        from ..config import AUTO_REVIEW_ENABLED
        if AUTO_REVIEW_ENABLED:
            conn = get_db()
            rich_tid = auto_review_should_fire(conn, identity._session_id)
            if rich_tid == thread_id:
                from .skills import review_thread
                review_thread(thread_id=thread_id, focus='skills', mode='auto')
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()
    return "ok"


@write_tool(idempotent=True)
def mark_skill_materialized(thread_id: str, skill_path: str = "") -> str:
    """Close the Learning loop: record that a closed thread's insights were
    written into a skill.

    Stops the brief()'s `skill_hint` nudge from firing for this thread. Also
    appends a `move` note pointing at the skill path so future briefs surface
    the link.

    Pass the absolute path to the SKILL.md (or skill directory) when known;
    leave empty if you only want to silence the hint without recording a path.
    When a path is provided, thread-keeper also mirrors that skill directory
    into every configured native skills root (Claude, Codex, Antigravity,
    shared agents, and ~/.threadkeeper/skills) on a best-effort basis."""
    identity.ensure_session_started()
    path = skill_path.strip()
    if path:
        from .. import config
        try:
            from .skills import mirror_skill_from_path
            mirrored = mirror_skill_from_path(path)
        except Exception:
            mirrored = None
        if config.SKILL_HISTORY_GATE and not mirrored:
            return "ERR skill_history_gate external_skill_not_published"
    summary = path or "(no path recorded)"
    note_body = (
        f"materialized into {path}" if path
        else "materialized into a skill (path not recorded)"
    )
    emb = _embed(note_body)

    def _write(conn: sqlite3.Connection) -> str:
        thread = conn.execute(
            "SELECT project_id, memory_scope FROM threads WHERE id=?", (thread_id,)
        ).fetchone()
        if not thread:
            return f"ERR thread_not_found={thread_id}"
        now = int(time.time())
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?,?,?,?,?)",
            (identity._session_id or "", "skill_materialized",
             thread_id, summary, now),
        )
        cur = conn.execute(
            "INSERT INTO notes (thread_id, content, kind, created_at, session_id, "
            "embedding, embed_backend, project_id, memory_scope) VALUES (?,?,?,?,?,?,?,?,?)",
            (thread_id, note_body, "move", now, identity._session_id,
             emb, embed_tag(emb), thread["project_id"], thread["memory_scope"]),
        )
        note_id = _note_gid(conn, cur.lastrowid)
        _vec_upsert_note(conn, note_id, emb)
        memory_provenance(
            conn, "note", note_id, source_event_kind="skill_materialized",
            source_event_id=path, source_thread_id=thread_id,
        )
        conn.execute(
            "UPDATE threads SET last_touched_at=?, last_move=? WHERE id=?",
            (now, note_body[:90], thread_id),
        )
        return "ok"

    return run_write("mark_skill_materialized", _write)


@write_tool(idempotent=True)
def idle_thread(thread_id: str) -> str:
    """Mark thread idle (paused, may return). Auto-revives to active on next note()."""
    identity.ensure_session_started()

    def _write(conn: sqlite3.Connection) -> str:
        now = int(time.time())
        conn.execute(
            "UPDATE threads SET state='idle', last_touched_at=? WHERE id=?",
            (now, thread_id),
        )
        _emit(conn, "idle_thread", target=thread_id)
        return "ok"

    return run_write("idle_thread", _write)


@read_tool()
def search(query: str, k: int = 5, cross_project: bool = False,
           ctx: Context = None) -> SearchResults:
    """Search current-project notes plus global/shared memory.

    Set ``cross_project=True`` only for an intentional cross-project recall;
    output marks every result's scope and an audit event is recorded.
    Returns unchanged text plus structured hits and short-lived evidence links.
    """
    identity.ensure_session_started()
    with read_db() as conn:
        result = _search_conn(conn, query=query, k=k, cross_project=cross_project,
                              context=ctx)
    if cross_project:
        _audit_cross_project_recall("search", query)
    return result


def _search_conn(conn: sqlite3.Connection, *, query: str, k: int,
                 cross_project: bool = False, context=None):
    """Connection-scoped implementation used by the read-only MCP wrapper."""
    hits = retrieve_notes(conn, query, k=k, mode="hybrid",
                          cross_project=cross_project)
    if not hits:
        return search_result(conn, "no_matches")
    lines = []
    for hit in hits:
        score = hit.display_score
        score_part = f"s={score:.2f} " if score is not None else ""
        lines.append(
            f"{hit.thread_id or '-'} {hit.kind or '-'} {score_part}"
            f"{format_provenance(hit.memory_scope, hit.project_id)} "
            f"{q(hit.content[:200].replace(chr(10), ' '))}"
        )
    return search_result(conn, "\n".join(lines), hits, context=context,
                         cross_project=cross_project)


def _audit_cross_project_recall(tool: str, query: str) -> None:
    """Record deliberate boundary overrides without retaining the query text."""
    now = int(time.time())

    def _write(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?,?,?,?,?)",
            (identity._session_id or "", "cross_project_recall", tool,
             f"query_chars={len(query)}", now),
        )

    run_write("cross-project-recall", _write, deadline_s=0.25)


@read_tool()
def compost(n: int = 2) -> str:
    """Surface N random idle threads. Call when current threads feel exhausted
    or you want to shake loose dormant ideas."""
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM threads WHERE state='idle' ORDER BY RANDOM() LIMIT ?",
        (n,),
    ).fetchall()
    if not rows:
        return "no_idle"
    now = int(time.time())
    return "\n".join(
        f"{t['id']} q={q(t['question'])} dorm={fmt_age(now - t['last_touched_at'])}"
        for t in rows
    )


@write_tool()
def evolve_format(suggestion: str, rationale: str = "") -> str:
    """Propose a change to the brief format itself. The format is not fixed — this
    is how it adapts. Examples: 'field X unused this session, drop it';
    'add field failed_attempts under each open thread'; 'shorten Z to single token'."""
    identity.ensure_session_started()
    conn = get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO evolve (suggestion, rationale, created_at) VALUES (?,?,?)",
        (suggestion, rationale or None, now),
    )
    _emit(conn, "evolve_format", summary=suggestion)
    conn.commit()
    return "ok"


@read_tool()
def evolve_review(include_applied: bool = False) -> str:
    """List pending (or all) format-evolution suggestions for review."""
    conn = get_db()
    if include_applied:
        rows = conn.execute(
            "SELECT * FROM evolve ORDER BY created_at DESC LIMIT 30"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM evolve WHERE applied=0 ORDER BY created_at DESC LIMIT 30"
        ).fetchall()
    if not rows:
        return "no_pending"

    def _st(e) -> str:
        try:
            return e["status"] or "pending"
        except (IndexError, KeyError):
            return "pending"
    return "\n".join(
        f"#{e['id']} {'[APPLIED]' if e['applied'] else '['+_st(e)+']'} "
        f"{q(e['suggestion'])}" + (f" why={q(e['rationale'])}" if e["rationale"] else "")
        for e in rows
    )


_EVOLVE_DECISIONS = {"promote", "dismiss"}


@write_tool()
def evolve_decide(evolve_id: int, decision: str, reason: str = "") -> str:
    """Triage a pending format-evolution suggestion. Used by the autonomous
    evolve reviewer daemon (and available manually).

    `decision`:
      'promote' — still relevant + worth doing → status='promoted', so the
                  brief surfaces it sharply (★) for the foreground agent /
                  human to ACTUALLY APPLY. Applying edits format/code — that
                  stays a foreground/human action; this tool never applies.
      'dismiss' — duplicate of another suggestion, superseded, or stale →
                  status='dismissed', dropped from the pending queue.

    `reason`: one line (esp. which #id it duplicates, for dismiss)."""
    dec = decision.strip().lower()
    if dec not in _EVOLVE_DECISIONS:
        return f"ERR bad_decision={decision} (promote|dismiss)"
    conn = get_db()
    _ensure_session(conn)
    if not conn.execute(
        "SELECT 1 FROM evolve WHERE id=?", (int(evolve_id),)
    ).fetchone():
        return f"ERR evolve_not_found={evolve_id}"
    status = "promoted" if dec == "promote" else "dismissed"
    conn.execute(
        "UPDATE evolve SET status=?, reviewed_at=?, review_reason=? WHERE id=?",
        (status, int(time.time()), reason.strip() or None, int(evolve_id)),
    )
    _emit(conn, f"evolve_{status}", target=str(evolve_id), summary=reason[:140])
    conn.commit()
    return f"ok id={evolve_id} status={status}"


@write_tool()
def evolve_issue_create(title: str, body: str,
                        labels: str = "enhancement,roadmap", category: str = "",
                        impact: str = "normal", checks: str = "") -> str:
    """Create a reviewer roadmap issue through the mechanical dedup gate.

    The gate checks open and closed GitHub issues, the local reviewer issue
    ledger, and already-filed fingerprints before calling `gh issue create`.
    Reviewers must provide checks in system, tokens, memory, security,
    coordination order as space-separated name=clear|finding|tracked|unknown.
    The category must name a finding or be other. Impact is critical, high or normal.
    """
    from ..evolve_daemon import create_reviewer_issue

    return create_reviewer_issue(title=title, body=body, labels=labels,
                                 category=category, impact=impact, checks=checks)


@write_tool()
def auto_review_trigger(focus: str = "combined", force: bool = False) -> str:
    """Check current counters + close-thread state and, if conditions are
    met, fire review_thread(mode='auto') for the richest pending thread.

    `force=True` skips the counter check (always trigger if there's a
    rich pending closed thread). Use this when you've seen a skill_nudge
    or skill_hint and want to act without manually picking the thread_id.
    """
    conn = get_db()
    _ensure_session(conn)
    from ..nudges import auto_review_should_fire
    tid = auto_review_should_fire(conn, identity._session_id, force=force)
    if not tid:
        return "no_pending (no rich closed thread, or thresholds not met)"
    from .skills import review_thread
    result = review_thread(thread_id=tid, focus=focus, mode='auto')
    return f"triggered for {tid}: {result}"
