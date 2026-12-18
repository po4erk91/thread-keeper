"""Live cross-session dialog log tail window.

Opens a Terminal window that follows the shared dialog log so the user can
watch broadcast/whisper/question/answer traffic between concurrent claude
sessions in real time.
"""

import shlex
import sqlite3
import subprocess
import time
from pathlib import Path

from mcp.server.mcpserver import Context

from .._mcp import read_tool, write_tool
from ..config import TASK_LOG_DIR, DIALOG_LOG, SEMANTIC_AVAILABLE
from ..db import get_db, read_db
from ..helpers import fmt_age, q
from .. import identity
from ..identity import _ensure_session
from ..task_spool import (
    TASK_SPOOL_EXEC_MODE,
    ensure_task_spool_dir,
    touch_spool_file,
    write_spool_text,
)
from ..retrieval import Candidate, retrieve_dialogs
from ..retrieval_text import dialogs_allowed, candidate_where, recall_scope
from ..evidence import search_result
from ..tool_schemas import SearchResults
from ..ingest import _ingest_all
from ..project_scope import format_provenance, recall_where
from .threads import _audit_cross_project_recall


@write_tool()
def open_dialog_window() -> str:
    """Open a Terminal window that tails the live cross-session signal log.

    Every broadcast/whisper/question/answer is appended to the log in real
    time; this lets the user see the dialog between concurrent claude
    sessions as it happens. The window stays open until you close it (it's
    a `tail -F`, no exit). Title: 'thread-keeper-dialog'."""
    try:
        ensure_task_spool_dir(TASK_LOG_DIR)
        touch_spool_file(DIALOG_LOG)
    except OSError as e:
        return f"ERR task_spool_unavailable={e}"
    script_path = TASK_LOG_DIR / "dialog-tail.command"
    tag = "thread-keeper-dialog"
    script = (
        "#!/bin/bash\n"
        f"printf '\\033]0;{tag}\\007'\n"
        "echo '── thread-keeper: live cross-session dialog ──'\n"
        f"echo '  log: {DIALOG_LOG}'\n"
        "echo '  ctrl+c or close window to stop'\n"
        "echo\n"
        f"exec tail -n 50 -F {shlex.quote(str(DIALOG_LOG))}\n"
    )
    try:
        write_spool_text(
            script_path,
            script,
            file_mode=TASK_SPOOL_EXEC_MODE,
        )
    except OSError as e:
        return f"ERR write_failed={e}"
    try:
        subprocess.Popen(["open", "-a", "Terminal", str(script_path)])
    except (FileNotFoundError, OSError) as e:
        return f"ERR open_failed={e}"
    return f"opened tailing {DIALOG_LOG}"


@read_tool()
def dialog_search(query: str, k: int = 5, role: str = "",
                  mode: str = "hybrid", cross_project: bool = False,
                  ctx: Context = None) -> SearchResults:
    """Search ingested Claude Code transcripts.

    mode='hybrid' (default) combines semantic and FTS5 keyword via RRF.
    mode='semantic' is pure cosine. mode='fts' is pure FTS5 keyword.
    Returns unchanged text, structured hits, and bounded dialog-window links."""
    identity.ensure_session_started()
    with read_db() as conn:
        result = _dialog_search_conn(
            conn, query=query, k=k, role=role, mode=mode,
            cross_project=cross_project, context=ctx,
        )
    if cross_project:
        _audit_cross_project_recall("dialog_search", query)
    return result


def _dialog_search_conn(conn: sqlite3.Connection, *, query: str, k: int,
                        role: str, mode: str,
                        cross_project: bool = False, context=None):
    """Connection-scoped implementation used by the read-only MCP wrapper."""
    role = role.strip().lower()
    mode = mode.strip().lower()
    if not dialogs_allowed():
        return search_result(conn, "no_matches (provider_egress)")
    if mode not in ("hybrid", "semantic", "fts"):
        return search_result(conn, f"ERR bad_mode={mode} (use hybrid|semantic|fts)")
    hits = retrieve_dialogs(conn, query, k=k, role=role, mode=mode,
                            cross_project=cross_project)
    if not hits:
        if not SEMANTIC_AVAILABLE and mode != "semantic":
            return _legacy_like_fallback(conn, query, k, role, cross_project, context)
        return search_result(conn, f"no_matches (mode={mode})")
    now = int(time.time())
    lines = []
    for hit in hits:
        snip = hit.content[:240].replace("\n", " ⏎ ")
        ago = fmt_age(now - hit.created_at)
        sess = (hit.session_id or "-")[:8]
        score = hit.display_score
        score_part = f"s={score:.2f} " if score is not None else ""
        lines.append(
            f"{hit.role}@{sess} {score_part}{ago}_ago "
            f"{format_provenance(hit.memory_scope, hit.project_id)} {q(snip)}"
        )
    return search_result(conn, "\n".join(lines), hits, context=context,
                         cross_project=cross_project)


def _legacy_like_fallback(conn: sqlite3.Connection, query: str,
                          k: int, role: str, cross_project: bool = False, context=None):
    pattern = f"%{query}%"
    where = "content LIKE ?"
    params: list = [pattern]
    if role:
        where += " AND role = ?"
        params.append(role)
    with recall_scope(cross_project):
        scope_where, scope_params = candidate_where(conn, "dialog", "dialog_messages")
    where += f" AND {scope_where}"
    params.extend(scope_params)
    params.append(k)
    rows = conn.execute(
        f"SELECT * FROM dialog_messages WHERE {where} "
        f"ORDER BY created_at DESC LIMIT ?", params,
    ).fetchall()
    if not rows:
        return search_result(conn, "no_matches (no_embeddings, used LIKE)")
    now = int(time.time())
    text = "\n".join(
        f"{r['role']}@{(r['session_id'] or '-')[:8]} "
        f"{fmt_age(now - r['created_at'])}_ago "
        f"{format_provenance(r['memory_scope'], r['project_id'])} "
        f"{q(r['content'][:240].replace(chr(10), ' '))}"
        for r in rows
    )
    hits = [Candidate(
        id=str(row["uuid"]), source="dialog", content=row["content"],
        created_at=row["created_at"], session_id=row["session_id"],
        role=row["role"], project_id=row["project_id"],
        memory_scope=row["memory_scope"], matched_by={"like"},
    ) for row in rows]
    return search_result(conn, text, hits, context=context, cross_project=cross_project)


@write_tool()
def ingest(max_msgs: int = 5000) -> str:
    """Ingest new transcripts. Initial and periodic passes run asynchronously
    in the daemon host; call manually for backfill or after a long absence.
    `max_msgs` bounds the new messages taken from each CLI."""
    conn = get_db()
    _ensure_session(conn)
    from .. import local_ingest
    if not local_ingest.ensure(conn, wait_s=5.0):
        return ("ERR: ingest deferred — the local-ingest journal is not "
                "installed yet (database busy); nothing was written, retry")
    new_msgs, files = _ingest_all(conn, max_msgs=max_msgs)
    total = conn.execute(
        "SELECT COUNT(*) c FROM dialog_messages"
    ).fetchone()["c"]
    return f"ingested new={new_msgs} files_seen={files} total_indexed={total}"
