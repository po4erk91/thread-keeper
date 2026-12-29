"""MCP tools for the shadow-review machinery.

  shadow_review_run(force=False, dry_run=False)
    Trigger one shadow pass NOW. `force=True` overrides the
    SHADOW_REVIEW_INTERVAL_S=0 disable. `dry_run=True` returns the prompt
    that WOULD be spawned (no actual spawn) — useful for inspecting
    candidate windows or building tests.

  shadow_review_status()
    Diagnostic snapshot: env config, cursor position, last 5 passes, and
    aggregated production telemetry (24h / 7d tick counts, outcome mix,
    MATERIALIZED-vs-SKIP hit rate, shadow-origin skill writes, spawn-time
    cost).

  shadow_review_snapshot(snapshot_path)
    Explicitly write a markdown telemetry report for human review.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from .._mcp import read_tool, write_tool
from .. import local_ingest
from ..db import get_db
from ..helpers import fmt_age
from ..identity import _ensure_session
from ..shadow_review import (
    SHADOW_REVIEW_PROMPT,
    _collect_window,
    _last_shadow_position,
    _record_shadow_pass,
    _window_skip_reason,
    run_shadow_pass,
    shadow_telemetry,
)
from ..config import (
    SHADOW_REVIEW_INTERVAL_S,
    SHADOW_REVIEW_MIN_CHARS,
    SHADOW_REVIEW_WINDOW_S,
)


@write_tool()
def shadow_review_run(force: bool = False, dry_run: bool = False) -> str:
    """Fire one shadow-review pass.

    `force=True` runs even when the daemon is disabled (interval=0). Used
    by tests and one-shot triage.

    `dry_run=True` short-circuits before the spawn — returns the dialog
    dump that WOULD be evaluated, plus n_chars and high-water cursor. No
    spawn. No position advance. It reads the same locally ingested window and
    applies the same skip rules as a real pass. Use this to inspect candidate
    windows before paying for an evaluator child.
    """
    conn = get_db()
    _ensure_session(conn)
    if dry_run:
        if not local_ingest.ensure(conn):
            return "dry_run: journal_not_ready would_spawn=no"
        floor = _last_shadow_position(conn)
        user_turns: list[str] = []
        dump, high_water, n_chars, oldest_ts = _collect_window(
            conn, floor, user_turns=user_turns,
        )
        skip = _window_skip_reason(user_turns, n_chars, oldest_ts)
        if skip.startswith(("no_window", "low_signal")):
            return f"dry_run: {skip} high_water_seq={high_water} would_spawn=no"
        head = dump[:2000]
        suffix = "…(truncated for display)" if len(dump) > 2000 else ""
        return (
            f"dry_run: n_chars={n_chars} high_water_seq={high_water} "
            f"min_chars={SHADOW_REVIEW_MIN_CHARS} "
            f"would_spawn={'no' if skip else 'yes'}\n\n"
            f"--- prompt preview ---\n"
            f"{SHADOW_REVIEW_PROMPT[:400]}…\n\n"
            f"--- dialog window head ---\n{head}{suffix}"
        )
    return run_shadow_pass(force=force)


def _fmt_hit_rate(hit_rate: Optional[float]) -> str:
    return f"{hit_rate:.0%}" if hit_rate is not None else "n/a"


def _telemetry_lines(tel: dict) -> list[str]:
    """Render shadow_telemetry() output as compact human-readable lines."""
    lines = ["", "telemetry (production validation — spawn cost vs hit rate)"]
    for w in tel["windows"]:
        oc = w["outcomes"]
        vd = w["verdicts"]
        avg = fmt_age(int(w["avg_spawn_s"])) if w["avg_spawn_s"] else "-"
        lines.append(
            f"  {w['label']:<4} ticks={w['ticks']}  "
            f"no_window={oc['no_window']} low_signal={oc['low_signal']} "
            f"too_short={oc['too_short']} "
            f"spawned={oc['spawned']} deferred={oc['deferred']} "
            f"error={oc['error']}"
        )
        lines.append(
            f"       children={w['children']}  "
            f"materialized={vd['materialized']} skip={vd['skip']} "
            f"unknown={vd['unknown']}  hit_rate={_fmt_hit_rate(w['hit_rate'])}"
        )
        lines.append(
            f"       skill_writes(shadow)={w['skill_writes']}  "
            f"spawn_time={fmt_age(w['spawn_seconds'])} "
            f"(avg {avg}, ended {w['ended']})"
        )
    if tel.get("logs_unread"):
        lines.append(
            f"  note: {tel['logs_unread']} child verdict log(s) skipped past "
            f"the read cap (counted as unknown)"
        )
    return lines


def _telemetry_markdown(tel: dict, now: int) -> str:
    """Side-channel markdown snapshot of the telemetry for human review."""
    when = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(now))
    out = [
        "# Shadow-review telemetry",
        "",
        f"_snapshot {when} — read-only; reads only the trail each pass "
        f"already leaves (events, tasks, child logs, skill_usage)._",
        "",
        f"config: interval_s={SHADOW_REVIEW_INTERVAL_S:.0f} "
        f"window_s={SHADOW_REVIEW_WINDOW_S} min_chars={SHADOW_REVIEW_MIN_CHARS}",
        "",
        "| window | ticks | no_window | low_signal | too_short | spawned | deferred | "
        "error | children | materialized | skip | unknown | hit_rate | "
        "skill_writes | spawn_time | avg |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for w in tel["windows"]:
        oc, vd = w["outcomes"], w["verdicts"]
        avg = fmt_age(int(w["avg_spawn_s"])) if w["avg_spawn_s"] else "-"
        out.append(
            f"| {w['label']} | {w['ticks']} | {oc['no_window']} | "
            f"{oc['low_signal']} | {oc['too_short']} | {oc['spawned']} | {oc['deferred']} | "
            f"{oc['error']} | {w['children']} | {vd['materialized']} | "
            f"{vd['skip']} | {vd['unknown']} | {_fmt_hit_rate(w['hit_rate'])} "
            f"| {w['skill_writes']} | {fmt_age(w['spawn_seconds'])} | {avg} |"
        )
    if tel.get("logs_unread"):
        out += ["", f"> {tel['logs_unread']} child verdict log(s) skipped "
                f"past the read cap (counted as unknown)."]
    out += ["", f"task log dir: `{tel['log_dir']}`", ""]
    return "\n".join(out)


@read_tool()
def shadow_review_status(snapshot_path: str = "") -> str:
    """Show shadow-review config, recent passes, and production telemetry.

    Snapshot for sanity-checking that the daemon is alive and advancing
    its cursor, PLUS the production-validation rollup (issue #6): for the
    24h and 7d windows it aggregates how often the daemon fired, the
    outcome mix (no_window / too_short / spawned / deferred / error), the
    MATERIALIZED-vs-SKIP hit rate of spawned evaluator children, durable
    skill writes attributable to shadow_review, and the total Claude-spawn
    time spent — so you can tell whether the loop earns its Opus minutes or
    just emits SKIPs.

    Use ``shadow_review_snapshot(snapshot_path)`` to write a markdown report;
    this read-only status call never writes it."""
    conn = get_db()
    _ensure_session(conn)
    floor = _last_shadow_position(conn)
    now = int(time.time())
    # The position is a local-ingest journal seq; derive a human age from the
    # transcript timestamp of the row behind it, if that row still exists.
    age_s = None
    created_at = local_ingest.created_at_of(conn, floor)
    if created_at:
        age_s = now - created_at
    lines = [
        f"interval_s={SHADOW_REVIEW_INTERVAL_S:.0f} "
        f"window_s={SHADOW_REVIEW_WINDOW_S} "
        f"min_chars={SHADOW_REVIEW_MIN_CHARS}",
        f"cursor_seq={floor}" + (f" (watermark age={age_s}s)"
                                 if age_s is not None else "") if floor
        else "cursor_seq=0 (no prior pass)",
        "",
        "recent passes (newest first):",
    ]
    try:
        rows = conn.execute(
            "SELECT created_at, summary FROM events "
            "WHERE kind='shadow_review_pass' "
            "ORDER BY id DESC LIMIT 5"
        ).fetchall()
    except Exception:
        rows = []
    if not rows:
        lines.append("  (none)")
    else:
        for r in rows:
            ts = r["created_at"]
            age = now - int(ts) if ts else 0
            snip = (r["summary"] or "")[:120]
            lines.append(f"  {age}s_ago  {snip}")

    tel = shadow_telemetry(conn, now=now)
    lines += _telemetry_lines(tel)

    if snapshot_path:
        lines.append(
            "\nsnapshot_path ignored: call shadow_review_snapshot(snapshot_path)"
        )
    return "\n".join(lines)


@write_tool(idempotent=True)
def shadow_review_snapshot(snapshot_path: str) -> str:
    """Write the current shadow-review telemetry as a markdown snapshot."""
    if not snapshot_path.strip():
        return "ERR snapshot_path_required"
    conn = get_db()
    _ensure_session(conn)
    now = int(time.time())
    try:
        p = Path(snapshot_path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_telemetry_markdown(shadow_telemetry(conn, now=now), now),
                     encoding="utf-8")
    except OSError as e:
        return f"ERR snapshot_write_failed={e}"
    return f"ok wrote_markdown_snapshot={p}"
