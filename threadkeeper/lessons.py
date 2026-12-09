"""CLI-agnostic procedural-knowledge store at ~/.threadkeeper/lessons.md.

The learning loop (auto-review on close_thread + shadow_review daemon)
materializes lessons here. Every supported CLI's per-user instructions
file references this path so the lessons take effect in any of them.

Format on disk:

    # thread-keeper lessons

    Procedural knowledge accumulated across sessions. Auto-managed by
    the learning loop — do not edit by hand; new entries are appended.

    <!-- LESSON:BEGIN slug=<slug> ts=<unix> source=<thread_id|shadow> origin=<write_origin> -->
    ## <slug>
    > <one-line summary>

    <body of the lesson>
    <!-- LESSON:END slug=<slug> -->

    <!-- LESSON:BEGIN ... -->
    ...

The sentinel-bracketed sections make per-entry diffs cheap and let us
update or de-duplicate without rewriting the whole file. New entries
land at the bottom (chronological).
"""
from __future__ import annotations

from contextlib import contextmanager
import math
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Callable, Iterator, Optional

from . import config
from .config import WRITE_ORIGIN


_LESSONS_PATH = Path(
    os.environ.get("THREADKEEPER_LESSONS", "~/.threadkeeper/lessons.md")
).expanduser()


_HEADER = """\
# thread-keeper lessons

Procedural knowledge accumulated across sessions. Auto-managed by the
learning loop — do not edit by hand; new entries are appended.

"""


_SLUG_RE = re.compile(r"[^a-z0-9-]+")

FOREGROUND_LESSON_ORIGINS = {"foreground", "user"}
CURATABLE_LESSON_ORIGINS = {
    "background_review",
    "candidate_review",
    "curator",
    "evolve",
    "evolve_apply",
    "panel_vote",
    "probe",
    "shadow",
    "shadow_review",
    "spawned",
}


def _slugify(title: str) -> str:
    """Produce a safe filesystem/url slug from a lesson title."""
    s = title.strip().lower().replace(" ", "-")
    s = _SLUG_RE.sub("-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s or "untitled"


def _ensure_file(path: Path) -> None:
    """Create the lessons file with the standard header if absent."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEADER)


def _normalize_origin(origin: str | None) -> str:
    return (origin or "").strip().lower()


def _current_origin() -> str:
    from .memory_access import effective_origin
    return _normalize_origin(effective_origin(WRITE_ORIGIN)) or "unknown"


def _creator_marker(file_body: str, target_begin: str) -> tuple[str, str] | None:
    """(source, origin) of an existing section's BEGIN marker, or None."""
    start = file_body.find(target_begin)
    if start < 0:
        return None
    begin_line = file_body[start:file_body.find("-->", start)]
    source = re.search(r"\bsource=([^\s>]*)", begin_line)
    origin = re.search(r"\sorigin=([^\s>]+)", begin_line)
    return (
        source.group(1) if source else "",
        _normalize_origin(origin.group(1)) if origin else "",
    )


def _replacement_marker(
    file_body: str, target_begin: str, source: str,
) -> tuple[str, str]:
    """(source, origin) a write should stamp on its section.

    A replacement keeps the creator's origin (a legacy marker without one gets
    the origin the backfill would give it). A human-authored lesson also keeps
    its source, so a loop rewrite never looks like a mislabeled loop lesson to
    the backfill.
    """
    marker = _creator_marker(file_body, target_begin)
    if marker is None:
        return source, _current_origin()
    creator_source, creator_origin = marker
    origin = creator_origin or backfilled_origin(creator_source, "")
    if origin in FOREGROUND_LESSON_ORIGINS:
        return creator_source, origin
    return source, origin


def _format_section(slug: str, summary: str, body: str,
                    source: str, ts: int, origin: str) -> str:
    """One LESSON-BEGIN…LESSON-END block with the sentinel markers."""
    summary_line = f"> {summary.strip()}" if summary.strip() else ""
    body_text = body.strip()
    return (
        f"<!-- LESSON:BEGIN slug={slug} ts={ts} source={source} "
        f"origin={origin} -->\n"
        f"## {slug}\n"
        + (f"{summary_line}\n\n" if summary_line else "\n")
        + body_text + "\n"
        f"<!-- LESSON:END slug={slug} -->\n\n"
    )


_BLOCK_RE = re.compile(
    r"<!-- LESSON:BEGIN slug=(?P<slug>[^\s]+)[^>]*-->"
    r"(?P<body>.*?)"
    r"<!-- LESSON:END slug=(?P=slug) -->",
    re.DOTALL,
)


@contextmanager
def _lessons_file_lock(path: Path) -> Iterator[None]:
    """Serialize read-modify-write access to one lessons.md file."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - thread-keeper runs on Unix CLIs.
        yield
        return

    lock_path = path.with_name(f"{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
            # Under the lock, so a slower writer never replaces the index
            # with an older rendering.
            refresh_lesson_index(path)
        finally:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


LESSON_INDEX_NAME = "lesson-index.md"
LESSON_INDEX_NEW_DAYS = 30
_DAY_S = 86400

_INDEX_HEADER = """\
# thread-keeper lessons ({count})

Each title is a stored rule. Before acting on a task, open the lessons whose
title applies with lesson_get(slug); usually none, sometimes one or two.

"""

_INDEX_UNLISTED_NOTE = """\
This list holds the lessons that are new or were opened in the last {days}
days. The other {unlisted} are stored too: when a task is in an area this list
does not cover, find them with lesson_list(query=...).

"""


def lesson_index_path(path: Optional[Path] = None) -> Path:
    """The lesson index file that sits next to lessons.md."""
    return (path or _LESSONS_PATH).with_name(LESSON_INDEX_NAME)


def lesson_is_listed(item: dict, usage: dict, *, now: int, idle_days: int) -> bool:
    """Whether the index shows this lesson: pinned, new, or opened recently."""
    if int(usage.get("pinned") or 0):
        return True
    written_at = max(int(item.get("ts") or 0), int(usage.get("created_at") or 0)) or now
    is_new = now - written_at < LESSON_INDEX_NEW_DAYS * _DAY_S
    was_opened_recently = now - int(usage.get("last_used_at") or 0) < idle_days * _DAY_S
    return is_new or was_opened_recently


def _opens_span_window(usage: dict[str, dict], now: int, idle_days: int) -> bool:
    """True when recorded opens go back far enough to tell an idle lesson."""
    opens = [int(row["last_used_at"]) for row in usage.values() if row.get("last_used_at")]
    return bool(opens) and now - min(opens) >= idle_days * _DAY_S


def listed_lessons(
    items: list[dict], usage: dict[str, dict], *, now: int, idle_days: int,
) -> list[dict]:
    """The lessons the index shows; every lesson while use cannot be judged."""
    if idle_days <= 0 or not _opens_span_window(usage, now, idle_days):
        return list(items)
    return [
        item for item in items
        if lesson_is_listed(item, usage.get(item["slug"], {}), now=now, idle_days=idle_days)
    ]


def render_lesson_index(listed: list[str], total: int, idle_days: int) -> str:
    unlisted = total - len(listed)
    count = f"{len(listed)} of {total}" if unlisted else str(total)
    note = _INDEX_UNLISTED_NOTE.format(days=idle_days, unlisted=unlisted) if unlisted else ""
    titles = "".join(f"{slug}\n" for slug in sorted(listed))
    return _INDEX_HEADER.format(count=count) + note + titles


def _recorded_usage() -> dict[str, dict]:
    """Lesson use counters; empty when the database cannot be read."""
    from .db import read_db

    try:
        with read_db() as conn:
            return lesson_usage_map(conn)
    except sqlite3.Error:
        return {}


def _index_text(path: Path) -> str:
    items = list(iter_lessons(path))
    idle_days = int(config.LESSON_INDEX_IDLE_DAYS)
    listed = listed_lessons(
        items, _recorded_usage(), now=int(time.time()), idle_days=idle_days,
    )
    return render_lesson_index([item["slug"] for item in listed], len(items), idle_days)


def refresh_lesson_index(path: Optional[Path] = None) -> bool:
    """Rewrite the lesson index when it is out of date; True when written.

    The managed instructions import the index, so every session sees the
    listed rules by title and opens the ones that apply. Agents rarely search
    lessons on their own, and a ranked search by the prompt's embedding was
    measured too noisy to inject automatically. The index costs context in
    every session, so it lists the lessons that are new or in use and leaves
    the rest to lesson_list.
    """
    fp = path or _LESSONS_PATH
    index = lesson_index_path(fp)
    try:
        if not fp.exists():
            return False
        text = _index_text(fp)
        if index.exists() and index.read_text() == text:
            return False
        staged = index.with_name(f"{index.name}.{os.getpid()}.tmp")
        staged.write_text(text)
        os.replace(staged, index)
    except OSError:
        return False
    return True


def _lesson_is_in_index(slug: str, path: Path) -> bool:
    try:
        return slug in lesson_index_path(path).read_text().splitlines()
    except OSError:
        return False


def relist_opened_lesson(slug: str, path: Optional[Path] = None) -> None:
    """Put a lesson that was just opened back in the index."""
    fp = path or _LESSONS_PATH
    if _lesson_is_in_index(slug, fp):
        return
    # Leaving the lock refreshes the index.
    with _lessons_file_lock(fp):
        pass


LESSON_DECAY_TAU_DAYS = 45
LESSON_STALE_AFTER_DAYS = 30
LESSON_STALE_MAX_PULLS = 1
LESSON_STALE_REPORT_LIMIT = 20


def _row_dict(row) -> dict:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        return {k: row[k] for k in row.keys()}
    return dict(row)


def append_lesson(
    title: str,
    body: str,
    summary: str = "",
    source: str = "",
    path: Optional[Path] = None,
) -> str:
    """Append a new lesson section, or replace an existing one with the
    same slug. Returns the slug.

    `title` becomes the section header (sluggified for the sentinel).
    `body` is markdown; `summary` is a one-liner shown right after the
    header. `source` is a free-text provenance tag — typically a thread
    id ("Tabc123") or "shadow" for shadow_review writes. `origin` is
    stamped from THREADKEEPER_WRITE_ORIGIN and is the protection boundary.
    A replacement keeps the creator's origin, so rewriting a lesson never
    moves it across that boundary.
    """
    from .memory_access import require_write
    require_write()
    fp = path or _LESSONS_PATH
    slug = _slugify(title)
    ts = int(time.time())

    with _lessons_file_lock(fp):
        _ensure_file(fp)
        body_existing = fp.read_text()
        # If a section with this slug already exists, replace it in-place
        # (idempotent re-materialization of the same lesson).
        target_begin = f"<!-- LESSON:BEGIN slug={slug} "
        target_end = f"<!-- LESSON:END slug={slug} -->"
        marker_source, marker_origin = _replacement_marker(
            body_existing, target_begin, source or "",
        )
        new_section = _format_section(
            slug, summary, body, marker_source, ts, marker_origin,
        )
        if target_begin in body_existing and target_end in body_existing:
            head, _, rest = body_existing.partition(target_begin)
            # Find the matching END after the BEGIN.
            end_marker = target_end
            end_idx = rest.find(end_marker)
            if end_idx >= 0:
                tail = rest[end_idx + len(end_marker):]
                body_existing = (
                    head + new_section.rstrip() + "\n" + tail.lstrip("\n")
                )
            else:
                # Malformed file (BEGIN without END) — just append at end.
                body_existing = body_existing.rstrip() + "\n\n" + new_section
        else:
            body_existing = body_existing.rstrip() + "\n\n" + new_section
        fp.write_text(body_existing)
    return slug


def patch_lesson(
    slug: str,
    old_string: str,
    new_string: str,
    path: Optional[Path] = None,
) -> str:
    """Replace one unique literal within a lesson's markdown body.

    The section heading, summary, sentinel markers, and per-section metadata
    remain untouched. Returns a short status code so the MCP wrapper can map
    predictable conflicts to its public error strings.
    """
    from .memory_access import require_write
    require_write()
    if not old_string:
        return "old_string_required"
    fp = path or _LESSONS_PATH
    with _lessons_file_lock(fp):
        if not fp.exists():
            return "not_found"
        file_body = fp.read_text()
        for match in _BLOCK_RE.finditer(file_body):
            if match.group("slug") != slug:
                continue
            lesson_body = match.group("body")
            body_start = 0
            heading = re.match(r"\n?## [^\n]*\n", lesson_body)
            if heading:
                body_start = heading.end()
                if lesson_body[body_start:].startswith(">"):
                    summary_end = lesson_body.find("\n", body_start)
                    body_start = (
                        len(lesson_body)
                        if summary_end < 0 else summary_end + 1
                    )
                while (
                    body_start < len(lesson_body)
                    and lesson_body[body_start] == "\n"
                ):
                    body_start += 1
            editable_body = lesson_body[body_start:]
            occurrences = editable_body.count(old_string)
            if not occurrences:
                return "old_string_not_found"
            if occurrences > 1:
                return "old_string_ambiguous"
            patched_body = (
                lesson_body[:body_start]
                + editable_body.replace(old_string, new_string, 1)
            )
            fp.write_text(
                file_body[:match.start("body")]
                + patched_body
                + file_body[match.end("body"):]
            )
            return "ok"
    return "not_found"


def valid_lesson_summary(summary: str) -> bool:
    """A summary occupies one nonempty line and cannot contain sentinels."""
    line_breaks = "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"
    upper = summary.upper()
    return bool(
        summary and summary == summary.strip()
        and not any(c in summary for c in line_breaks)
        and "<!--" not in summary and "-->" not in summary
        and "LESSON:BEGIN" not in upper and "LESSON:END" not in upper
    )


def patch_lesson_summary(
    slug: str,
    expected_summary: str,
    new_summary: str,
    expected_section: str,
    save_preimage: Callable[[dict], None],
    path: Optional[Path] = None,
) -> str:
    """Replace the exact summary after checking the reviewed section under lock."""
    from .memory_access import require_write
    require_write()
    if not valid_lesson_summary(new_summary):
        return "invalid_summary"
    fp = path or _LESSONS_PATH
    with _lessons_file_lock(fp):
        snapshot = lesson_section(slug, path=fp)
        if not snapshot:
            return "not_found"
        if snapshot["section"] != expected_section:
            return "stale_lesson"
        match = re.match(
            r"(<!-- LESSON:BEGIN [^\n]*-->\n## [^\n]*\n> )([^\n]*)(\n)",
            snapshot["section"],
        )
        if not match or match.group(2) != expected_summary:
            return "stale_summary"
        save_preimage(snapshot)
        section = snapshot["section"]
        updated = section[:match.start(2)] + new_summary + section[match.end(2):]
        file_body = snapshot["file_body"]
        fp.write_text(
            file_body[:snapshot["start"]] + updated + file_body[snapshot["end"]:]
        )
        return "ok"


def remove_lesson(slug: str, path: Optional[Path] = None) -> bool:
    """Remove one lesson section by exact slug. Returns True when removed."""
    from .memory_access import require_write
    require_write()
    fp = path or _LESSONS_PATH
    with _lessons_file_lock(fp):
        found = lesson_section(slug, path=fp)
        if not found:
            return False
        body_existing = found["file_body"]
        new_body = body_existing[:found["start"]] + body_existing[found["end"]:]
        fp.write_text(new_body)
    return True


def lesson_section(slug: str, path: Optional[Path] = None) -> Optional[dict]:
    """Return the exact sentinel section and character offsets for one lesson.

    The returned ``section`` includes the BEGIN/END markers and any immediate
    trailing newlines. This is the recovery pre-image used by destructive
    removal and restore.
    """
    fp = path or _LESSONS_PATH
    if not fp.exists():
        return None
    body_existing = fp.read_text()
    target_begin = f"<!-- LESSON:BEGIN slug={slug} "
    target_end = f"<!-- LESSON:END slug={slug} -->"
    start = body_existing.find(target_begin)
    if start < 0:
        return None
    end_idx = body_existing.find(target_end, start)
    if end_idx < 0:
        return None
    marker_end = end_idx + len(target_end)
    end = marker_end
    while end < len(body_existing) and body_existing[end] == "\n":
        end += 1
    begin_line = body_existing[start:marker_end].split("\n", 1)[0]
    ts_match = re.search(r"ts=(\d+)", begin_line)
    source_match = re.search(r"source=([^\s>]+)", begin_line)
    origin_match = re.search(r"origin=([^\s>]+)", begin_line)
    return {
        "slug": slug,
        "section": body_existing[start:end],
        "start": start,
        "end": end,
        "ts": int(ts_match.group(1)) if ts_match else 0,
        "source": source_match.group(1) if source_match else "",
        "origin": origin_match.group(1) if origin_match else "",
        "file_body": body_existing,
    }


def restore_lesson_section(
    slug: str,
    section: str,
    *,
    char_start: Optional[int] = None,
    path: Optional[Path] = None,
) -> bool:
    """Restore an exact lesson section. Refuses to overwrite an existing slug."""
    from .memory_access import require_write
    require_write()
    fp = path or _LESSONS_PATH
    with _lessons_file_lock(fp):
        _ensure_file(fp)
        if lesson_section(slug, path=fp):
            return False
        body_existing = fp.read_text()
        insert_at = len(body_existing)
        if char_start is not None and 0 <= char_start <= len(body_existing):
            insert_at = char_start
        new_body = body_existing[:insert_at] + section + body_existing[insert_at:]
        fp.write_text(new_body)
    return True


def iter_lessons(path: Optional[Path] = None) -> Iterator[dict]:
    """Yield every lesson section as a dict with keys:
       slug, body (raw markdown between BEGIN/END), ts, source, origin.

    Order is file-order (chronological if writes are append-only)."""
    fp = path or _LESSONS_PATH
    if not fp.exists():
        return
    body = fp.read_text()
    for m in _BLOCK_RE.finditer(body):
        slug = m.group("slug")
        block_body = m.group("body").strip()
        # Parse ts, source and origin out of the whole BEGIN marker: a long
        # slug can push origin= far past any fixed-width window.
        begin_line = body[m.start():body.find("-->", m.start())]
        ts_match = re.search(r"ts=(\d+)", begin_line)
        source_match = re.search(r"source=([^\s>]+)", begin_line)
        origin_match = re.search(r"origin=([^\s>]+)", begin_line)
        yield {
            "slug": slug,
            "body": block_body,
            "ts": int(ts_match.group(1)) if ts_match else 0,
            "source": source_match.group(1) if source_match else "",
            "origin": origin_match.group(1) if origin_match else "",
        }


_BEGIN_MARKER_RE = re.compile(r"<!-- LESSON:BEGIN [^>]*?-->")
_MARKER_SOURCE_RE = re.compile(r"\bsource=([^\s>]*)")
_MARKER_ORIGIN_RE = re.compile(r"\sorigin=([^\s>]+)")
# Sources only the learning loop writes. Their lessons were sometimes stamped
# without an origin (before origin markers existed) or with a scrubbed
# environment's default "foreground", which wrongly made them human-authored.
LOOP_SOURCE_ORIGINS = {
    "shadow": "shadow_review",
    "curator": "curator",
    "curator-consolidate": "curator",
}
ORIGIN_BACKFILL_BACKUP_SUFFIX = ".pre-origin-backfill"


def backfilled_origin(source: str, origin: str) -> str:
    """The origin a marker should carry, or '' when it is already right.

    A loop source always wins over a foreground stamp. A marker with no
    origin and no loop source keeps the fail-closed foreground default.
    """
    loop_origin = LOOP_SOURCE_ORIGINS.get(source.strip().lower(), "")
    origin_norm = _normalize_origin(origin)
    if loop_origin and origin_norm in ("", "foreground"):
        return loop_origin
    if origin_norm:
        return ""
    return "foreground"


def _backfill_marker(marker: str) -> tuple[str, str]:
    """(rewritten marker, new origin) — the origin is '' when unchanged."""
    source_match = _MARKER_SOURCE_RE.search(marker)
    if source_match is None:
        return marker, ""
    origin_match = _MARKER_ORIGIN_RE.search(marker)
    current = origin_match.group(1) if origin_match else ""
    new_origin = backfilled_origin(source_match.group(1), current)
    if not new_origin:
        return marker, ""
    if origin_match:
        start, end = origin_match.span(1)
        return marker[:start] + new_origin + marker[end:], new_origin
    return marker[:-len("-->")].rstrip() + f" origin={new_origin} -->", new_origin


def backfill_lesson_origins(
    path: Optional[Path] = None,
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Correct legacy and mislabeled origin markers in place.

    Idempotent: a second run finds nothing to change. Before the first real
    rewrite the original file is kept next to it with
    ORIGIN_BACKFILL_BACKUP_SUFFIX. Returns the count per new origin.
    """
    fp = path or _LESSONS_PATH
    counts: dict[str, int] = {}

    def rewrite(match: re.Match) -> str:
        marker, new_origin = _backfill_marker(match.group(0))
        if new_origin:
            counts[new_origin] = counts.get(new_origin, 0) + 1
        return marker

    with _lessons_file_lock(fp):
        if not fp.exists():
            return counts
        original = fp.read_text()
        updated = _BEGIN_MARKER_RE.sub(rewrite, original)
        if dry_run or updated == original:
            return counts
        backup = fp.with_name(fp.name + ORIGIN_BACKFILL_BACKUP_SUFFIX)
        if not backup.exists():
            backup.write_text(original)
        fp.write_text(updated)
    return counts


def count_lessons(path: Optional[Path] = None) -> int:
    """Cheap count for diagnostic surfaces (brief, shadow_review_status)."""
    fp = path or _LESSONS_PATH
    if not fp.exists():
        return 0
    return len(_BLOCK_RE.findall(fp.read_text()))


def ensure_lesson_usage(
    conn: sqlite3.Connection,
    item: dict,
    *,
    now: Optional[int] = None,
) -> None:
    """Ensure a lesson_usage row exists for a lessons.md item.

    The filesystem store remains canonical for lesson body/source/ts. This
    side table is telemetry only: access counters, optional pin/tier fields,
    and timestamps used by decay scoring.
    """
    slug = item.get("slug") or ""
    if not slug:
        return
    now_t = int(now or time.time())
    created = int(item.get("ts") or now_t)
    source = item.get("source") or ""
    conn.execute(
        "INSERT INTO lesson_usage (slug, created_at, source) "
        "VALUES (?, ?, ?) "
        "ON CONFLICT(slug) DO UPDATE SET "
        "source=CASE "
        "  WHEN excluded.source IS NOT NULL AND excluded.source != '' "
        "  THEN excluded.source ELSE lesson_usage.source END",
        (slug, created, source),
    )


def record_lesson_access(
    conn: sqlite3.Connection,
    item: dict,
    *,
    kind: str,
    now: Optional[int] = None,
) -> bool:
    """Bump access telemetry for a lesson; True when the access was counted.

    kind='view' records that the lesson appeared in lesson_list output.
    kind='use' records that lesson_get returned the lesson body.

    Server-authorized Curator evaluators and verifiers read neutrally. All
    other reads count, including ordinary tasks with a maintenance-looking
    origin label; callers cannot opt out of consultation telemetry.
    """
    if kind not in {"view", "use"}:
        raise ValueError(f"unknown lesson access kind: {kind}")
    slug = item.get("slug") or ""
    if not slug:
        return False
    from .curator import is_curator_audit_reader

    if is_curator_audit_reader(conn):
        return False
    now_t = int(now or time.time())
    from .memory_access import resolve_access
    if resolve_access(conn).access != "write":
        return False
    ensure_lesson_usage(conn, item, now=now_t)
    if kind == "view":
        conn.execute(
            "UPDATE lesson_usage "
            "SET last_viewed_at=?, view_count=view_count + 1 "
            "WHERE slug=?",
            (now_t, slug),
        )
    else:
        conn.execute(
            "UPDATE lesson_usage "
            "SET last_used_at=?, use_count=use_count + 1 "
            "WHERE slug=?",
            (now_t, slug),
        )
    return True


def lesson_usage_map(conn: sqlite3.Connection) -> dict[str, dict]:
    """Return lesson_usage rows keyed by slug, or {} when the table is absent."""
    try:
        rows = conn.execute("SELECT * FROM lesson_usage").fetchall()
    except sqlite3.OperationalError:
        return {}
    return {r["slug"]: _row_dict(r) for r in rows}


def lesson_protection(item: dict, usage: Optional[dict] = None) -> tuple[bool, str]:
    """Return (protected, reason) for curator decay/destructive handling.

    The explicit lesson ``origin`` marker is the trust boundary. Missing or
    unknown origins are protected so legacy lessons fail closed.
    """
    usage = usage or {}
    if int(usage.get("pinned") or 0):
        return True, "pinned"
    if (usage.get("tier") or "hypothesis") == "validated":
        return True, "validated"
    origin = _normalize_origin(usage.get("origin") or item.get("origin"))
    if origin in FOREGROUND_LESSON_ORIGINS:
        return True, origin
    if not origin:
        source = (usage.get("source") or item.get("source") or "").strip().lower()
        if source in FOREGROUND_LESSON_ORIGINS:
            return True, source
        return True, "unknown_origin"
    if origin not in CURATABLE_LESSON_ORIGINS:
        return True, f"unknown_origin:{origin}"
    return False, ""


def lesson_retention_score(
    item: dict,
    usage: Optional[dict] = None,
    *,
    now: Optional[int] = None,
    tau_days: float = LESSON_DECAY_TAU_DAYS,
) -> dict:
    """Compute recency/frequency retention metadata for one lesson.

    score = access_frequency * exp(-days_since_access / tau)
    where access_frequency is pull_count per day since lesson creation.
    """
    usage = usage or {}
    now_t = int(now or time.time())
    created = int(usage.get("created_at") or item.get("ts") or now_t)
    lesson_ts = int(item.get("ts") or created)
    last_used = int(usage.get("last_used_at") or 0)
    last_viewed = int(usage.get("last_viewed_at") or 0)
    # A freshly written/replaced lesson should not be considered stale before
    # anyone has had a chance to read it, so the file timestamp is a freshness
    # baseline when no access timestamp exists.
    last_access = max(last_used, last_viewed, lesson_ts, created)
    use_count = int(usage.get("use_count") or 0)
    view_count = int(usage.get("view_count") or 0)
    pull_count = use_count + view_count
    age_days = max(0.0, (now_t - last_access) / 86400.0)
    lifetime_days = max(1.0, (now_t - min(created, lesson_ts)) / 86400.0)
    access_frequency = pull_count / lifetime_days
    tau = max(1.0, float(tau_days))
    score = access_frequency * math.exp(-age_days / tau)
    protected, reason = lesson_protection(item, usage)
    return {
        "slug": item.get("slug") or usage.get("slug") or "",
        "source": usage.get("source") or item.get("source") or "",
        "origin": usage.get("origin") or item.get("origin") or "",
        "created_at": created,
        "lesson_ts": lesson_ts,
        "last_used_at": last_used or None,
        "last_viewed_at": last_viewed or None,
        "last_access_at": last_access,
        "use_count": use_count,
        "view_count": view_count,
        "pull_count": pull_count,
        "pinned": int(usage.get("pinned") or 0),
        "tier": usage.get("tier") or "hypothesis",
        "protected": protected,
        "protected_reason": reason,
        "age_days": age_days,
        "access_frequency": access_frequency,
        "decay_score": score,
    }


def rank_stale_lessons(
    conn: sqlite3.Connection,
    *,
    now: Optional[int] = None,
    stale_after_days: int = LESSON_STALE_AFTER_DAYS,
    low_pull_count: int = LESSON_STALE_MAX_PULLS,
    tau_days: float = LESSON_DECAY_TAU_DAYS,
    limit: int = LESSON_STALE_REPORT_LIMIT,
) -> list[dict]:
    """Rank advisory stale-lesson candidates by increasing retention score.

    This function never mutates lessons.md and never returns protected lessons.
    It is the dry-run signal the curator can surface before any human decides
    whether an old lesson should be composted.
    """
    now_t = int(now or time.time())
    usage = lesson_usage_map(conn)
    ranked: list[dict] = []
    for item in iter_lessons():
        score = lesson_retention_score(
            item, usage.get(item["slug"]), now=now_t, tau_days=tau_days,
        )
        if score["protected"]:
            continue
        if score["age_days"] < stale_after_days:
            continue
        if score["pull_count"] > low_pull_count:
            continue
        ranked.append(score)
    ranked.sort(
        key=lambda s: (
            s["decay_score"],
            s["pull_count"],
            -s["age_days"],
            s["slug"],
        )
    )
    return ranked[:max(1, int(limit))]


def get_path() -> Path:
    """Public accessor — used by _setup to reference the file in the
    managed-instructions block."""
    return _LESSONS_PATH
