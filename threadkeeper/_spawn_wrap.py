"""Spawn exit-code recorder.

Wraps a spawned child process so its real exit code reliably lands in
``tasks.return_code`` — regardless of which session (if any) is still alive
when the child finishes.

Why this exists
---------------
Spawned children are launched detached (``start_new_session=True``) and the
shared SQLite ``tasks`` table outlives the MCP process that launched them.
The parent-side reaper (``_reap_finished_tasks`` in ``tools/spawn.py``) is
built on ``os.waitpid``, which can only reap a process's *own live*
children. Cross-session — i.e. almost always — the process that later tries
to reap is no longer the spawning parent, so ``waitpid`` raises
``ChildProcessError`` and the exit code is lost (``return_code`` stays
NULL). Measured: 0 of 900+ ended tasks ever had a code.

This module is *our* code sitting between the launcher and the real CLI
child. It runs the child, waits for it, and writes the exit code itself —
no waitpid race, no dependency on the parent staying alive. It is the
single reliable writer of ``return_code``; the parent reaper remains as a
harmless fallback.

Invocation (from ``tools/spawn.py``)::

    <python> <this file> <db_path> <task_id> -- <child argv...>

Run by file *path* (not ``python -m``) on purpose: recording an exit stays
available even when the server process that launched the child is gone.  The
optional trace-finisher import happens only after the SQLite update commits.
"""

import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass


_TAIL_LIMIT = 256 * 1024

# spawn_budget.SPAWN_TIMEOUT_RETURN_CODE. The watchdog records it before it
# signals the child, so the signal exit this wrapper sees must not replace it.
_WATCHDOG_TIMEOUT_RETURN_CODE = 124
_RETURN_CODE_SQL = (
    f"return_code=CASE WHEN return_code={_WATCHDOG_TIMEOUT_RETURN_CODE} "
    "THEN return_code ELSE ? END"
)

# Usage trailers print at the very END of a run, but the captured tail also
# contains the child's own narrative output. Scanning all of it invites false
# positives — a child that merely DISCUSSED ad spend once recorded "$4,445"
# as its own cost_usd. So the JSON scan is bounded to the final result lines
# and the loose regex fallbacks to the last few lines only.
_JSON_SCAN_LINES = 120
_REGEX_SCAN_LINES = 40
# Parse-garbage bounds: one child cannot plausibly exceed these; a match
# beyond them is a mis-parse, not a measurement — better NULL than noise
# (budget admission sums these columns over a 24h window).
_MAX_PLAUSIBLE_COST_USD = 500.0
_MAX_PLAUSIBLE_TOKENS = 200_000_000


@dataclass
class Usage:
    tokens_in: int | None = None
    tokens_out: int | None = None
    tokens_total: int | None = None
    cost_usd: float | None = None
    cache_reads: int | None = None


def _intish(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if not s:
        return None
    s = s.replace(",", "").replace("_", "")
    try:
        return int(float(s))
    except ValueError:
        return None


def _floatish(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("$", "").replace(",", "").replace("_", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _first_not_none(*values):
    for v in values:
        if v is not None:
            return v
    return None


def _walk_dicts(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk_dicts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_dicts(v)


def _parse_json_usage(text: str) -> Usage:
    found = Usage()
    for line in text.splitlines():
        s = line.strip()
        if not s or "{" not in s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        for d in _walk_dicts(obj):
            if found.tokens_in is None:
                found.tokens_in = _first_not_none(
                    _intish(d.get("tokens_in")),
                    _intish(d.get("input_tokens")),
                    _intish(d.get("prompt_tokens")),
                )
            if found.tokens_out is None:
                found.tokens_out = _first_not_none(
                    _intish(d.get("tokens_out")),
                    _intish(d.get("output_tokens")),
                    _intish(d.get("completion_tokens")),
                )
            if found.tokens_total is None:
                found.tokens_total = _first_not_none(
                    _intish(d.get("tokens_total")),
                    _intish(d.get("total_tokens")),
                    _intish(d.get("tokens_used")),
                )
            if found.cost_usd is None:
                found.cost_usd = _first_not_none(
                    _floatish(d.get("cost_usd")),
                    _floatish(d.get("total_cost_usd")),
                    _floatish(d.get("total_cost")),
                    _floatish(d.get("cost")),
                )
    return found


_NUM = r"([0-9][0-9,_]*(?:\.[0-9]+)?)"


def _last_int(pattern: str, text: str) -> int | None:
    vals = [_intish(m.group(1)) for m in re.finditer(pattern, text, re.I)]
    vals = [v for v in vals if v is not None]
    return vals[-1] if vals else None


def _last_float(pattern: str, text: str) -> float | None:
    vals = [_floatish(m.group(1)) for m in re.finditer(pattern, text, re.I)]
    vals = [v for v in vals if v is not None]
    return vals[-1] if vals else None


def parse_usage(text: str) -> Usage:
    """Extract token/cost totals from common CLI trailers.

    Claude/Codex output formats are not a stable API, so this intentionally
    accepts both JSON result lines and human-readable summaries such as
    ``tokens used`` followed by a number. Missing fields remain ``None``.

    Scanning is scoped to the END of the output (where trailers live): JSON
    over the last ``_JSON_SCAN_LINES``, regex fallbacks over the last
    ``_REGEX_SCAN_LINES``. Cost matches require an explicit ``cost`` label —
    a bare dollar amount in the child's prose is not a spend record — and
    implausibly large values are dropped as mis-parses.
    """
    text = text or ""
    all_lines = text.splitlines()
    json_text = "\n".join(all_lines[-_JSON_SCAN_LINES:])
    tail = "\n".join(all_lines[-_REGEX_SCAN_LINES:])
    usage = _parse_json_usage(json_text)
    if usage.tokens_in is None:
        usage.tokens_in = _first_not_none(
            _last_int(rf"\binput(?:\s+tokens?)?\s*[:=]\s*{_NUM}", tail),
            _last_int(rf"{_NUM}[ \t]+input(?:\s+tokens?)?\b", tail),
        )
    if usage.tokens_out is None:
        usage.tokens_out = _first_not_none(
            _last_int(rf"\boutput(?:\s+tokens?)?\s*[:=]\s*{_NUM}", tail),
            _last_int(rf"{_NUM}[ \t]+output(?:\s+tokens?)?\b", tail),
        )
    if usage.tokens_total is None:
        usage.tokens_total = _first_not_none(
            _last_int(rf"(?m)^\s*total\s+tokens?\s*[:=]\s*{_NUM}", tail),
            _last_int(rf"(?m)^\s*tokens(?:\s+used)?\s*[:=]\s*{_NUM}", tail),
            # Same-line only: a number ending one line followed by a
            # "tokens used" heading on the next is NOT a trailer pair.
            _last_int(rf"{_NUM}[ \t]+tokens[ \t]+used\b", tail),
        )
    if usage.tokens_total is None:
        lines = [ln.strip() for ln in tail.splitlines()]
        for i, line in enumerate(lines[:-1]):
            if line.lower() == "tokens used":
                usage.tokens_total = _intish(lines[i + 1])
    if usage.cost_usd is None:
        usage.cost_usd = _last_float(
            rf"\b(?:total[_\s-]*)?cost(?:[_\s-]*usd)?\s*[:=]\s*\$?\s*{_NUM}",
            tail,
        )
    for attr in ("tokens_in", "tokens_out", "tokens_total"):
        v = getattr(usage, attr)
        if v is not None and not (0 <= v <= _MAX_PLAUSIBLE_TOKENS):
            setattr(usage, attr, None)
    if usage.cost_usd is not None and not (
        0 <= usage.cost_usd <= _MAX_PLAUSIBLE_COST_USD
    ):
        usage.cost_usd = None
    if usage.tokens_total is None and (
        usage.tokens_in is not None or usage.tokens_out is not None
    ):
        usage.tokens_total = (usage.tokens_in or 0) + (usage.tokens_out or 0)
    return usage


def _result_event(output):
    for line in reversed(output.splitlines()):
        if not line.startswith("{") or '"result"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return event
    return None


def _review_text(output):
    event = _result_event(output)
    if event is None:
        return output
    result = event.get("result")
    return result if isinstance(result, str) and not event.get("is_error") else ""


def _claude_totals(output):
    event = _result_event(output) or {}
    data = event.get("usage")
    cost = event.get("total_cost_usd")
    if type(cost) not in (int, float) or not 0 <= cost <= _MAX_PLAUSIBLE_COST_USD:
        cost = None
    if not isinstance(data, dict):
        return Usage(cost_usd=cost)
    counts = (data.get("input_tokens"), data.get("cache_creation_input_tokens", 0),
              data.get("output_tokens"), data.get("cache_read_input_tokens", 0))
    if not all(type(v) is int and 0 <= v <= _MAX_PLAUSIBLE_TOKENS for v in counts):
        return Usage(cost_usd=cost)
    fresh, writes, generated, reads = counts
    total = fresh + writes + generated
    if total > _MAX_PLAUSIBLE_TOKENS:
        return Usage(cost_usd=cost)
    return Usage(fresh + writes, generated, total, cost, reads)


def _worker_usage(conn, task_id, output):
    row = conn.execute("SELECT chosen_cli FROM tasks WHERE id=?", (task_id,)).fetchone()
    cli = row[0] if row else None
    if cli == "claude":
        return _claude_totals(output)
    if cli != "codex":
        return parse_usage(output)
    trailers = re.findall(r"(?m)^tokens used[ \t]*\r?\n([0-9][0-9,]{0,15})[ \t]*\r?$", output)
    total = int(trailers[-1].replace(",", "")) if trailers else None
    if total is None or total > _MAX_PLAUSIBLE_TOKENS:
        return Usage()
    return Usage(tokens_total=total)


def _record_reviewer_outcome(conn, task_id, output, ended_at):
    task = conn.execute(
        "SELECT return_code, COALESCE(NULLIF(retry_root,''), id) "
        "FROM tasks WHERE id=? AND role='evolve_reviewer' "
        "AND instr(prompt,'EVOLVE_CHECKS <checks>')>0", (task_id,),
    ).fetchone()
    if task is None:
        return
    from threadkeeper.evolve_checks import valid_checks

    tail = _review_text(output).rsplit("EVOLVE_CHECKS ", 1)
    lines = tail[-1].strip().splitlines() if len(tail) == 2 else []
    complete = (
        task[0] == 0 and len(lines) >= 2 and valid_checks(lines[0])
        and re.fullmatch(r"EVOLVE_REVIEW_COMPLETE created=\d+ updated=\d+ roadmap_pr=\S+",
                         lines[1].strip())
        and "EVOLVE_REVIEW_ABORTED" not in tail[-1]
    )
    kind = "evolve_audit_complete" if complete else "evolve_audit_incomplete"
    summary = " ".join(lines[0].split()) if complete else "ERR incomplete five-check audit"
    conn.execute(
        "INSERT INTO events(session_id,kind,target,summary,created_at) "
        "SELECT '',?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM events WHERE target=? "
        "AND kind IN ('evolve_audit_complete','evolve_audit_incomplete'))",
        (kind, task_id, summary, ended_at, task_id),
    )
    if complete:
        conn.execute(
            "UPDATE evolve_audit_checkpoint SET complete=1 WHERE task_id=? "
            "AND EXISTS (SELECT 1 FROM events WHERE kind='evolve_audit_complete' AND target=?)",
            (task[1], task_id),
        )


def _record(db_path: str, task_id: str, rc: int, usage_text: str = "") -> None:
    """Best-effort persist of the child's exit code. Never raises.

    ``return_code`` is written unless the watchdog already recorded its
    timeout code; ``ended_at`` is filled only if no one set it first, so a
    value already written by the parent reaper's liveness path is preserved.
    """
    if not db_path or not task_id:
        return
    ended_at = int(time.time())
    try:
        package_root = str(Path(__file__).resolve().parents[1])
        if package_root not in sys.path:
            sys.path.insert(0, package_root)
        from threadkeeper.source_guard import guard_shared_database

        guard_shared_database(Path(db_path), __file__)
        if os.environ.get("THREADKEEPER_STORAGE_PROFILE", "sqlite").lower() == "sqlcipher":
            # SQLCipher retrieves its key from the OS secret store.
            from threadkeeper.storage import connect

            conn = connect(db_path, profile="sqlcipher", create=False, timeout=30)
        else:
            conn = sqlite3.connect(db_path, timeout=30)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            try:
                usage = _worker_usage(conn, task_id, usage_text)
                conn.execute(
                    f"UPDATE tasks SET {_RETURN_CODE_SQL}, "
                    "ended_at=COALESCE(ended_at, ?), "
                    "duration_s=CASE "
                    "  WHEN started_at IS NULL THEN duration_s "
                    "  ELSE MAX(0, COALESCE(ended_at, ?) - started_at) "
                    "END, "
                    "tokens_in=COALESCE(?, tokens_in), "
                    "tokens_out=COALESCE(?, tokens_out), "
                    "tokens_total=COALESCE(?, tokens_total), "
                    "cost_usd=COALESCE(?, cost_usd) "
                    "WHERE id=?",
                    (
                        rc,
                        ended_at,
                        ended_at,
                        usage.tokens_in,
                        usage.tokens_out,
                        usage.tokens_total,
                        usage.cost_usd,
                        task_id,
                    ),
                )
            except sqlite3.OperationalError:
                usage = Usage()
                conn.execute(
                    f"UPDATE tasks SET {_RETURN_CODE_SQL}, "
                    "ended_at=COALESCE(ended_at, ?) WHERE id=?",
                    (rc, ended_at, task_id),
                )
            try:
                _record_reviewer_outcome(conn, task_id, usage_text, ended_at)
            except sqlite3.Error:
                # The exit code must survive an optional telemetry failure.
                pass
            conn.commit()
            if usage.cache_reads is not None:
                conn.execute(
                    "INSERT INTO events(session_id,kind,target,summary,created_at) "
                    "SELECT '', 'claude_cache_read', ?, ?, ? WHERE NOT EXISTS "
                    "(SELECT 1 FROM events WHERE kind='claude_cache_read' AND target=?)",
                    (task_id, str(usage.cache_reads), ended_at, task_id),
                )
            conn.commit()
        finally:
            conn.close()
        try:
            from threadkeeper.tracing import finish_task_from_path
            finish_task_from_path(db_path, task_id)
        except Exception:
            # Tracing is optional and must never affect the exit recorder.
            pass
    except Exception:
        # The recorder must never take the child's exit status hostage.
        pass


def _append_tail(tail: str, chunk: str) -> str:
    tail += chunk
    if len(tail) > _TAIL_LIMIT:
        tail = tail[-_TAIL_LIMIT:]
    return tail


def main(argv: list) -> int:
    # Record-only mode for the visible/Terminal launch path, which runs the
    # child itself in a shell and only needs the exit code persisted:
    #   <python> <this> --record <db_path> <task_id> <rc>
    if argv and argv[0] == "--record":
        if len(argv) >= 4:
            try:
                rc = int(argv[3])
            except (ValueError, TypeError):
                rc = 1
            _record(argv[1], argv[2], rc)
        return 0
    # Run-and-record mode. argv layout: [db_path, task_id, '--', *child_cmd]
    if len(argv) < 4 or argv[2] != "--":
        sys.stderr.write(
            "spawn_wrap: usage: <db_path> <task_id> -- <cmd...>\n"
        )
        return 2
    db_path, task_id = argv[0], argv[1]
    child_cmd = argv[3:]
    if not child_cmd:
        return 2

    try:
        # Inherit cwd / env / stdin from this wrapper (set by the launcher).
        # Tee stdout/stderr through us so we can parse the final usage trailer
        # while preserving the exact log stream the caller expects.
        proc = subprocess.Popen(
            child_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
        )
    except (FileNotFoundError, OSError) as e:
        sys.stderr.write(f"spawn_wrap: launch failed: {e}\n")
        _record(db_path, task_id, 127)
        return 127

    # The wrapper is now the tracked pid, so forward the termination signals
    # task_kill might send on to the real child — otherwise a kill would hit
    # the wrapper and leave the child orphaned.
    def _forward(signum, _frame):
        try:
            proc.send_signal(signum)
        except Exception:
            pass

    for _s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(_s, _forward)
        except (ValueError, OSError):
            pass

    tail = ""
    if proc.stdout is not None:
        try:
            for chunk in proc.stdout:
                sys.stdout.write(chunk)
                sys.stdout.flush()
                tail = _append_tail(tail, chunk)
        except Exception:
            pass
    rc = proc.wait()
    _record(db_path, task_id, rc, tail)

    # Mirror the child's disposition in our own exit status so the parent's
    # waitpid fallback (if it does reap us) reads the same outcome. Exit
    # codes can't be negative, so encode signal-kills shell-style (128+N).
    if rc is None:
        return 1
    if rc < 0:
        return 128 + (-rc)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
