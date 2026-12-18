"""Extract daemon — periodic auto-harvest of decision-shaped utterances
from dialog_messages into the extract_candidates queue.

Architecture mirror of shadow_review:

  1. Daemon thread wakes every EXTRACT_INTERVAL_S seconds (0 = off).
  2. Runs the same heuristics as extract_recent(), but walks the node-local
     ingest journal (`local_ingest`, same scheme as shadow_review and
     dialectic_miner) from its stored position: only dialog this node
     ingested is read, nothing falls between ticks, a capped batch drains on
     the next pass, and a late/out-of-order ingested message (old created_at,
     fresh journal seq) is harvested exactly once.
  3. Records events.kind='extract_pass' with the per-pass counters so
     `extract_review_status()` can show health at a glance. The event is
     telemetry; the position itself lives in `learning_positions`.

Where shadow_review extracts CLASS-LEVEL durable RULES (skills, lessons),
extract harvests PER-INCIDENT DECISION-SHAPED utterances and adds them
to the agent's review queue. The agent then materializes the survivors
via review_candidates() + accept_candidate().

Designed around the empirical finding (audit log, 2026-05-16): no
parallel session calls `note()` / `verbatim_user()` / `open_thread()`
on its own. Memory bookkeeping fights against the agent's primary task
focus. This daemon side-steps the incentive problem by harvesting from
what the agent ALREADY said out loud — no agent-side action required.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time

from .config import EXTRACT_INTERVAL_S, EXTRACT_WINDOW_MIN
from .db import get_db
from .helpers import daemon_sleep
from . import daemon_state, identity, local_ingest

logger = logging.getLogger(__name__)

_started = False
# Bounded wait for a postponed journal install at the start of a pass.
_JOURNAL_WAIT_S = 5.0


def _last_extract_position(conn: sqlite3.Connection) -> int:
    """Local-ingest journal position the extract daemon has consumed.

    A `dialog_local_ingest.seq`: monotonic, untouched by VACUUM and row
    deletion, and counting only dialog ingested on this node. Stored in the
    node-local `learning_positions` table rather than in `events`, which
    retention prunes."""
    return local_ingest.position(conn, local_ingest.ROLE_EXTRACT)


def _write_extract_pass(conn: sqlite3.Connection,
                        position: int,
                        outcome: str) -> None:
    """Position + `extract_pass` telemetry event, without committing.

    `events.target` carries the dialog rowid behind the position (0 when that
    row is gone), never the position itself."""
    local_ingest.set_position(conn, local_ingest.ROLE_EXTRACT, position)
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, "
        "created_at) VALUES (?, 'extract_pass', ?, ?, ?)",
        (identity._session_id or "",
         str(local_ingest.rowid_of(conn, position)), outcome[:300],
         int(time.time())),
    )


def _record_extract_pass(conn: sqlite3.Connection,
                         position: int,
                         outcome: str) -> None:
    """Store the position and log the pass as one committed transaction."""
    try:
        _write_extract_pass(conn, position, outcome)
        conn.commit()
    except sqlite3.OperationalError:
        conn.rollback()
        logger.debug("extract_daemon: failed to record pass", exc_info=True)


def run_extract_pass(force: bool = False, *, scheduled: bool = False) -> str:
    """Execute one extract pass synchronously. Used by the daemon AND by
    the MCP tool for manual triggering.

    Returns the same status string `extract_recent` returns ("ok
    window=… scanned=… verbatim=… distill=… concept=… note=…
    skipped_existing=…" or "no_dialog window=…m"), 'not_due' for a
    scheduled tick when another server already ran this loop within the
    interval, or 'journal_not_ready' while the local-ingest journal is not
    installed. Plus advances the extract position.

    The pass reads only dialog ingested on this node. Its candidates and its
    new position are one transaction: either both are stored or neither is.
    """
    if EXTRACT_INTERVAL_S <= 0 and not force:
        return "disabled"
    if not daemon_state.claim_pass(
        "extract", EXTRACT_INTERVAL_S, scheduled=scheduled,
    ):
        return "not_due"
    conn = get_db()
    # Both of these commit on their own, so they run before the pass
    # transaction: nothing inside it may end it early.
    identity._ensure_session(conn)
    if not local_ingest.ensure(conn, wait_s=_JOURNAL_WAIT_S):
        return "journal_not_ready"
    # Late import — tools.extract registers MCP tools at import time, and
    # the daemon module loads before all tools are registered.
    from .tools.extract import _extract_from_seq
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as e:
        return f"error: {e}"
    try:
        floor = _last_extract_position(conn)
        result, high_water = _extract_from_seq(
            conn, floor, window_min=EXTRACT_WINDOW_MIN,
        )
        _write_extract_pass(conn, high_water, str(result)[:200])
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.debug("extract_daemon: pass failed", exc_info=True)
        _record_extract_pass(
            conn, _last_extract_position(conn), f"error: {e}")
        return f"error: {e}"
    return str(result)


def _serve_loop() -> None:
    """Daemon body. Sleep → tick → sleep, until process dies."""
    while True:
        try:
            run_extract_pass(scheduled=True)
        except Exception:
            logger.debug("extract_daemon tick failed", exc_info=True)
        daemon_sleep(EXTRACT_INTERVAL_S)


def start_extract_daemon() -> None:
    """Idempotent daemon starter. Honors env: no-op when
    EXTRACT_INTERVAL_S<=0. Same cascade-prevention as shadow_review:
    spawned/background children refuse to start the daemon so spawn()
    doesn't recurse."""
    global _started
    from .daemon_liveness import daemon_thread_alive, start_daemon_thread
    if _started and daemon_thread_alive("extract_daemon"):
        return
    if EXTRACT_INTERVAL_S <= 0:
        return
    from .config import BACKGROUND_DAEMONS_ALLOWED, SEMANTIC_AVAILABLE
    if not BACKGROUND_DAEMONS_ALLOWED:
        return
    if not SEMANTIC_AVAILABLE:
        return  # slim child: don't fire extract from here
    start_daemon_thread("extract_daemon", _serve_loop)
    _started = True
