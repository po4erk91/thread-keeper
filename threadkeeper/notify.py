"""Notifier daemon — surfaces silent background-loop degradation + materialization.

thread-keeper's learning loops spawn paid children. When a loop can't do its
work — a CLI subscription runs out of credits/limits, auth expires, the binary
is missing, a spawn times out, or (the common one) the spawned child dies
mid-run — TK quietly stops learning. For a memory system that silent
degradation is the worst failure mode: you keep trusting it while it has
stopped. This daemon watches the already-emitted signals and tells the user.

Three detection sources, read-only (no LLM spawn, no credit cost):

  1. Admission failures / terminal timeouts — `<loop>_pass` events whose summary
     is a spawn/budget failure (classify_summary), plus terminal retry events.
  2. Dead children — `tasks` rows that ended with a non-zero, non-timeout
     return_code. This is what catches "subscription ran out mid-run": spawn()
     returns `ok task=…` at LAUNCH, so the *_pass summary is a false success; the
     real outcome only lands in tasks.return_code.
  3. Positive materialization — `skill_materialized`/`skill_create`/`lesson_append`.

`events`, `tasks` and `daemon_state` are node-local (never synced), so each
machine notifies about its own loops and keeps its own per-loop cooldown.

All off by default (NOTIFY_POLL_S=0). Categories individually toggleable. Channels
macOS (osascript) + log now; webhook is a follow-up.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time

from .config import (
    CLAUDE_SKILLS_DIR,
    NOTIFY_POLL_S,
    NOTIFY_LOOP_FAILURE,
    NOTIFY_SKILL_MATERIALIZED,
    NOTIFY_LESSON,
    NOTIFY_CHANNEL,
    NOTIFY_FAILURE_COOLDOWN_S,
)
from .db import get_db, rollback_quietly
from .github_safety import sanitize_presentation_text
from . import daemon_state, identity
from .helpers import daemon_sleep, single_flight_lock

logger = logging.getLogger(__name__)

_started = False

# SOURCE 1 — loop-pass kinds whose failure summaries we surface. Their pass
# summaries embed the spawn/budget outcome. Terminal retry events are included;
# transient timeouts and self-managed retry skips are excluded.
_LOOP_PASS_KINDS = (
    "shadow_review_pass", "candidate_review_pass", "proposal_review_pass",
    "curator_pass",
    "probe_pass", "extract_pass", "dialectic_validate_pass",
    "model_router_pass",
    "evolve_review_pass", "evolve_audit_incomplete", "evolve_apply_pass", "auto_update_pass",
    "skill_update_pass", "spawn_timeout_retry_failed", "spawn_timeout_retry_stopped",
)
# SOURCE 3 — positive materialization event kinds, split by toggle.
_SKILL_KINDS = ("skill_materialized", "skill_create")
_LESSON_KINDS = ("lesson_append",)

# Failure tokens shared with shadow_review._classify_pass / agent_status._human_summary.
_FAIL_TOKENS = (
    "spawn_error", "spawn_failed", ":: err", "budget_exceeded",
    "token_budget_exceeded", "cost_budget_exceeded",
)
_SPAWN_TIMEOUT_RETURN_CODE = 124  # spawn_budget.SPAWN_TIMEOUT_RETURN_CODE

# A child can end with return_code=NULL when its exit code was never captured —
# the parent reaper's waitpid can't see a cross-session child, and a child
# reaped AFTER the DB writer wedged closes its row (ended_at set) with the code
# lost. A NULL code is otherwise indistinguishable from a clean completion, so
# such rows are surfaced ONLY when the captured log carries one of these fatal
# degradation signatures. This is the case that first exposed the gap: a
# spawned child hit "exceeded your monthly quota", died, and — because the same
# exhaustion had wedged the writer — its row closed with no return_code, so the
# return_code!=0 branch never saw it and no alert fired.
_CHILD_FATAL_LOG_TOKENS = (
    "exceeded your monthly quota", "monthly quota", "quota exceeded",
    "credit balance is too low", "insufficient credits", "out of credits",
    "usage limit", "invalid api key", "authentication_error",
    "unauthorized", "login expired", "please run /login",
)


# ── classification ──────────────────────────────────────────────────────────

def classify_summary(summary: str | None) -> str:
    """Bucket a `*_pass` event summary: 'failure' | 'neutral'.

    Failure = a spawn/budget rejection or embedded ERR. Everything else
    (not_due / no_window / too_short / below_threshold / *_skip / *_child_running
    / no_apply_work / claim_lost / unchanged_inventory / `ok task=…`) is neutral.
    Mirrors shadow_review._classify_pass and agent_status._human_summary.
    """
    s = (summary or "").strip()
    if not s:
        return "neutral"
    if s.startswith("ERR") or s.startswith("spawn_error"):
        return "failure"
    low = s.lower()
    if any(tok in low for tok in _FAIL_TOKENS):
        return "failure"
    return "neutral"


def budget_refusal_kind(summary: str | None) -> str:
    """Which local spawn cap refused a child: 'memory' | 'tokens' | 'cost' | ''.

    All three are thread-keeper's own admission caps (spawn_budget.check_budget),
    not the CLI subscription: `budget_exceeded` is the RAM cap on concurrently
    running children, `token_budget_exceeded` / `cost_budget_exceeded` are the
    rolling 24h spend caps. The spend markers contain the RAM marker as a
    substring, so they are tested first.
    """
    low = (summary or "").lower()
    if "token_budget" in low:
        return "tokens"
    if "cost_budget" in low:
        return "cost"
    if "budget_exceeded" in low:
        return "memory"
    return ""


def _reason_from_summary(summary: str) -> str:
    """Human, actionable reason from a failure summary."""
    s = summary or ""
    low = s.lower()
    budget = budget_refusal_kind(s)
    if budget == "memory":
        m = re.search(r"running_subagents=(\d+)MB.*?limit=(\d+)MB", s)
        held = (f": running children hold {m.group(1)}MB of {m.group(2)}MB"
                if m else "")
        return f"spawn memory budget full{held} (THREADKEEPER_SPAWN_BUDGET_MB)"
    if budget == "tokens":
        return "daily spawn token budget reached (THREADKEEPER_SPAWN_TOKEN_BUDGET)"
    if budget == "cost":
        return "daily spawn cost budget reached (THREADKEEPER_SPAWN_COST_BUDGET_USD)"
    if "binary_not_found" in low or "cli_not_found" in low:
        return "CLI binary missing / not installed"
    if "argument list too long" in low:
        return "prompt too large"
    idx = s.find("ERR")
    tail = (s[idx:] if idx >= 0 else s).strip()
    # Spawn errors can quote cwd paths or CLI output; they reach the same
    # status list and banners as child-log excerpts.
    return (sanitize_presentation_text(tail)[:120] or "spawn failed")


def _child_log_tail(task_id: str) -> str:
    """Tail of a spawned child's captured log ('' when unavailable)."""
    try:
        from .tools.spawn import task_logs  # lazy: spawn imports identity/config
        return task_logs(task_id, tail_lines=12)
    except Exception:
        return ""


def _reason_from_task_log(task_id: str, tail: str | None = None) -> str:
    """Sanitized last meaningful line of a dead child's captured log."""
    txt = _child_log_tail(task_id) if tail is None else tail
    lines = [ln for ln in txt.splitlines() if ln.strip()]
    if not lines:
        return "no_log"
    return sanitize_presentation_text(_readable_log_line(lines[-1]))[:180]


def _readable_log_line(line: str) -> str:
    """A Claude CLI stream ends with a JSON result object whose `result` field
    is the human message, for example a subscription limit notice."""
    stripped = line.strip()
    if not stripped.startswith("{"):
        return line
    try:
        data = json.loads(stripped)
    except ValueError:
        return line
    result = data.get("result") if isinstance(data, dict) else None
    if isinstance(result, str) and result.strip():
        return result
    return line


# ── watermark (dual cursor in one notify_pass row) ──────────────────────────

def _read_watermark(conn: sqlite3.Connection) -> tuple[int, int]:
    """Parse `ev=<events.id>;tk=<tasks.ended_at>` from the latest notify_pass
    event. Returns (0, 0) when there is no prior pass."""
    try:
        row = conn.execute(
            "SELECT target FROM events WHERE kind='notify_pass' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:
        return 0, 0
    if not row or not row["target"]:
        return 0, 0
    ev = tk = 0
    for part in str(row["target"]).split(";"):
        k, _, v = part.partition("=")
        try:
            if k == "ev":
                ev = int(v)
            elif k == "tk":
                tk = int(v)
        except (ValueError, TypeError):
            pass
    return ev, tk


def _has_prior_notify_pass(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute(
            "SELECT 1 FROM events WHERE kind='notify_pass' LIMIT 1"
        ).fetchone() is not None
    except sqlite3.OperationalError:
        return False


def _max_event_id(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(id) FROM events").fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0]) if row and row[0] is not None else 0


def _max_task_ended(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(ended_at) FROM tasks").fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0]) if row and row[0] is not None else 0


def _record_notify_pass(conn: sqlite3.Connection, ev_id: int, tk_ended: int,
                        outcome: str) -> None:
    try:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, 'notify_pass', ?, ?, ?)",
            (identity._session_id or "", f"ev={ev_id};tk={tk_ended}",
             outcome[:300], int(time.time())),
        )
        conn.commit()
    except sqlite3.OperationalError:
        rollback_quietly(conn)
        logger.debug("notify: failed to record pass", exc_info=True)


def _dispatch_recorded(conn: sqlite3.Connection, source: str,
                       payload: tuple[str, str]) -> None:
    title, body = (sanitize_presentation_text(text) for text in payload)
    try:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, 'notification', ?, ?, ?)",
            (identity._session_id or "", source,
             json.dumps({"title": title, "body": body}, ensure_ascii=False),
             int(time.time())),
        )
        conn.commit()
    except sqlite3.OperationalError:
        rollback_quietly(conn)
        logger.warning("notify: failed to save notification details", exc_info=True)
    _dispatch(title, body)


# ── scans ───────────────────────────────────────────────────────────────────

_TERMINAL_TIMEOUT_KINDS = frozenset({
    "spawn_timeout_retry_failed", "spawn_timeout_retry_stopped",
})


def _failure_event(row) -> dict | None:
    """Classify an event once for both the notifier and status history."""
    kind = row["kind"]
    summary = row["summary"] or ""
    if kind in _TERMINAL_TIMEOUT_KINDS:
        from .agent_status import _task_classification
        role, loop_id, label = _task_classification(row["role"], row["prompt"])
        if kind == "spawn_timeout_retry_stopped":
            reason = ("timeout retry disabled" if summary.startswith("disabled ")
                      else "timeout retries exhausted")
        else:
            reason = _reason_from_summary(summary)
        return {"kind": f"child:{label}", "role": role,
                "loop_id": loop_id, "label": label, "task_id": row["target"] or "",
                "reason": reason, "source": f"event:{row['id']}"}
    if classify_summary(summary) != "failure":
        return None
    loop = kind[:-5] if kind.endswith("_pass") else kind
    return {"kind": loop, "label": loop.replace("_", " "),
            "reason": _reason_from_summary(summary), "source": f"event:{row['id']}"}


def _scan_failures(conn: sqlite3.Connection, ev_floor: int,
                   ev_ceil: int) -> list[dict]:
    """SOURCE 1: loop-pass failures in (ev_floor, ev_ceil]."""
    out: list[dict] = []
    ph = ",".join("?" for _ in _LOOP_PASS_KINDS)
    try:
        rows = conn.execute(
            f"SELECT e.id, e.kind, e.summary, e.target, t.role, t.prompt "
            f"FROM events e LEFT JOIN tasks t ON t.id=e.target "
            f"WHERE e.id > ? AND e.id <= ? AND e.kind IN ({ph}) ORDER BY e.id",
            (ev_floor, ev_ceil, *_LOOP_PASS_KINDS),
        ).fetchall()
    except sqlite3.OperationalError:
        return out
    for row in rows:
        failure = _failure_event(row)
        if failure is not None:
            out.append(failure)
    return out


def _scan_dead_children(conn: sqlite3.Connection, tk_floor: int,
                        tk_ceil: int) -> list[dict]:
    """SOURCE 2: spawned children that ended badly (excluding timeouts and
    children superseded by a retry). Catches subscription-exhausted-mid-run.

    Two shapes qualify:
      * return_code present and non-zero (and not the timeout code) — an
        outright failed child; always surfaced.
      * return_code NULL — the exit code was never captured (cross-session
        reap, or a child reaped after the writer wedged). Indistinguishable
        from a clean completion on its own, so surfaced ONLY when the captured
        log carries a fatal degradation signature (_CHILD_FATAL_LOG_TOKENS).
        This is the branch that catches quota/credit exhaustion whose very
        failure mode also stalled the DB writer that would have stamped rc.
    """
    out: list[dict] = []
    try:
        rows = conn.execute(
            "SELECT id, role, prompt, chosen_cli, return_code FROM tasks "
            "WHERE ended_at IS NOT NULL AND ended_at > ? AND ended_at <= ? "
            "AND (return_code IS NULL "
            "     OR (return_code != 0 AND return_code != ?)) "
            "AND timeout_respawned_as IS NULL ORDER BY ended_at",
            (tk_floor, tk_ceil, _SPAWN_TIMEOUT_RETURN_CODE),
        ).fetchall()
    except sqlite3.OperationalError:
        return out
    from .agent_status import _task_classification

    for r in rows:
        role, loop_id, label = _task_classification(r["role"], r["prompt"])
        if not role:
            label = r["chosen_cli"] or "child"
        rc = r["return_code"]
        tail = _child_log_tail(r["id"])
        if rc is None:
            low = tail.lower()
            if not any(tok in low for tok in _CHILD_FATAL_LOG_TOKENS):
                continue  # code lost but no failure evidence — likely clean.
            rc_disp: object = "unknown"
        else:
            rc_disp = rc
        out.append({
            "kind": f"child:{label}",
            "source": f"task:{r['id']}",
            "label": label,
            "role": role,
            "loop_id": loop_id,
            "rc": rc_disp,
            "reason": _reason_from_task_log(r["id"], tail=tail),
        })
    return out


def _scan_positive(conn: sqlite3.Connection, ev_floor: int, ev_ceil: int,
                   kinds: tuple[str, ...]) -> list[dict]:
    """SOURCE 3: positive materialization events in (ev_floor, ev_ceil]."""
    out: list[dict] = []
    ph = ",".join("?" for _ in kinds)
    try:
        rows = conn.execute(
            f"SELECT id, kind, target, summary FROM events "
            f"WHERE id > ? AND id <= ? AND kind IN ({ph}) "
            "AND NOT EXISTS (SELECT 1 FROM skill_usage s WHERE s.name=events.target "
            "AND s.classification='fixture' AND events.kind LIKE 'skill_%') ORDER BY id",
            (ev_floor, ev_ceil, *kinds),
        ).fetchall()
    except sqlite3.OperationalError:
        return out
    for r in rows:
        out.append({"kind": r["kind"], "source": f"event:{r['id']}",
                    "target": r["target"] or "",
                    "summary": r["summary"] or ""})
    return out


def _cooldown_ok(kind: str, now: float, conn: sqlite3.Connection) -> bool:
    """One failure notification per loop-kind per NOTIFY_FAILURE_COOLDOWN_S,
    de-duped cross-process via daemon_state (a lapsed subscription emits a
    failure every tick — this suppresses the storm)."""
    return daemon_state.claim_pass(
        f"notify_fail_{kind}", NOTIFY_FAILURE_COOLDOWN_S,
        scheduled=True, conn=conn, now=now,
    )


# ── channels ────────────────────────────────────────────────────────────────

def _notify_log(title: str, body: str) -> None:
    logger.warning("[notify] %s | %s", title, body)


def _notify_macos(title: str, body: str) -> bool:
    """Best-effort macOS banner (mirrors memory_guard._notify_user)."""
    if os.uname().sysname != "Darwin":
        return False
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{safe_body}" with title "{safe_title}"'
    try:
        subprocess.run(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
        )
        return True
    except (subprocess.SubprocessError, OSError):
        logger.debug("notify: osascript failed", exc_info=True)
        return False


def _dispatch(title: str, body: str) -> None:
    """Fan out to the configured channels (comma list: macos,log[,webhook])."""
    channels = {c.strip().lower() for c in (NOTIFY_CHANNEL or "").split(",") if c.strip()}
    if "log" in channels:
        _notify_log(title, body)
    if "macos" in channels:
        _notify_macos(title, body)
    # "webhook" — follow-up (urllib POST, see sync/daemon._post).


def _fmt_failure(f: dict) -> tuple[str, str]:
    label = f["label"] if "role" in f else f["kind"]
    return (f"Thread-keeper: {label} loop failed", f["reason"][:200])


def _fmt_child(c: dict) -> tuple[str, str]:
    return (f"Thread-keeper: {c['label']} child died (rc={c['rc']})",
            c["reason"][:200])


def _fmt_skill(s: dict) -> tuple[str, str]:
    path = (s.get("summary") or "").strip()
    name = s.get("target", "") if s.get("kind") == "skill_create" else ""
    if path == "file=SKILL.md" and name:
        md = CLAUDE_SKILLS_DIR / name / "SKILL.md"
    elif path and path != "(no path recorded)":
        md = Path(path).expanduser()
        if md.name == "SKILL.md":
            name = md.parent.name
        else:
            name = md.name
            md = md / "SKILL.md"
    else:
        md = None
    if md is not None:
        try:
            # A title is near the top. Never load an entire skill (or follow
            # paths mentioned in its body) just to render a notification.
            body = ""
            if md.is_file():
                with md.open(encoding="utf-8") as stream:
                    body = stream.read(8192)
            if body.startswith("---\n"):
                body = body.split("\n---", 1)[-1]
            heading = re.search(r"^#\s+(.+?)(?:\s+#+)?\s*$", body, re.MULTILINE)
            if heading:
                name = heading.group(1)
        except (OSError, ValueError):
            pass
    return ("Thread-keeper: skill materialized", _artifact_name(name))


def _artifact_name(name: str) -> str:
    """One readable name, without slug separators or Markdown decoration."""
    name = " ".join((name or "").replace("`", "").split())
    if " " not in name:
        name = re.sub(r"[-_]+", " ", name)
        name = name[:1].upper() + name[1:]
    return name[:200]


def _fmt_lesson(l: dict) -> tuple[str, str]:
    return ("Thread-keeper: lesson added", _artifact_name(l["target"]))


# ── pass + daemon lifecycle ─────────────────────────────────────────────────

def run_notify_pass(force: bool = False, *, scheduled: bool = False) -> str:
    """One notifier tick. Returns a short outcome string.

    Reads new signals since the watermark, dispatches notifications for enabled
    categories, advances the watermark. The dispatch (a non-idempotent side
    effect) happens under single_flight_lock and strictly between the read and
    the watermark write, so a SQLite lock-retry can never double-fire.
    """
    if NOTIFY_POLL_S <= 0 and not force:
        return "disabled"
    conn = get_db()
    if not daemon_state.claim_pass("notify", NOTIFY_POLL_S,
                                   scheduled=scheduled, conn=conn):
        return "not_due"

    ev_floor, tk_floor = _read_watermark(conn)
    ev_ceil = _max_event_id(conn)
    tk_ceil = _max_task_ended(conn)

    # First run: seed to current position so historical backlog never fires.
    if not _has_prior_notify_pass(conn):
        _record_notify_pass(conn, ev_ceil, tk_ceil, "seed")
        return "seed"

    fails = _scan_failures(conn, ev_floor, ev_ceil) if NOTIFY_LOOP_FAILURE else []
    children = _scan_dead_children(conn, tk_floor, tk_ceil) if NOTIFY_LOOP_FAILURE else []
    skills = _scan_positive(conn, ev_floor, ev_ceil, _SKILL_KINDS) if NOTIFY_SKILL_MATERIALIZED else []
    lessons = _scan_positive(conn, ev_floor, ev_ceil, _LESSON_KINDS) if NOTIFY_LESSON else []

    fired = 0
    with single_flight_lock("notify-daemon") as locked:
        if not locked:
            return "notify_child_running"
        now = time.time()
        for f in fails:
            if _cooldown_ok(f["kind"], now, conn):
                _dispatch_recorded(conn, f["source"], _fmt_failure(f))
                fired += 1
        for c in children:
            if _cooldown_ok(c["kind"], now, conn):
                _dispatch_recorded(conn, c["source"], _fmt_child(c))
                fired += 1
        for s in skills:
            title, body = _fmt_skill(s)
            if body:  # A pathless mark only silences a nudge; no named artifact.
                _dispatch_recorded(conn, s["source"], (title, body))
                fired += 1
        for l in lessons:
            _dispatch_recorded(conn, l["source"], _fmt_lesson(l))
            fired += 1

    # Advance to the ceilings we scanned (disabled categories are skipped, never
    # replayed — matching the no-backlog principle).
    _record_notify_pass(
        conn, ev_ceil, tk_ceil,
        f"fired={fired} fails={len(fails)} children={len(children)} "
        f"skills={len(skills)} lessons={len(lessons)}",
    )
    return f"ok fired={fired}"


def _serve_loop() -> None:
    while True:
        try:
            run_notify_pass(scheduled=True)
        except Exception:
            logger.debug("notify_daemon tick failed", exc_info=True)
        daemon_sleep(NOTIFY_POLL_S)


def start_notify_daemon() -> None:
    """Idempotent starter. No-op when NOTIFY_POLL_S<=0 (feature off by default)."""
    global _started
    if _started:
        return
    if NOTIFY_POLL_S <= 0:
        return
    from .config import BACKGROUND_DAEMONS_ALLOWED
    if not BACKGROUND_DAEMONS_ALLOWED:
        return
    t = threading.Thread(target=_serve_loop, name="notify_daemon", daemon=True)
    t.start()
    _started = True
