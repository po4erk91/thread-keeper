"""Replication of ``lessons.md`` through the ordinary sync tables.

``lessons.md`` stays the file every hook, CLI and lesson tool reads and
writes. On a sync-enabled database its sections are mirrored into the
replicated ``lessons`` table (one row per slug), and :func:`reconcile` keeps
the two equal in both directions. The lesson tools do not know about any of
this: their writes, a text editor and a nightly script are all the same thing
here, a file that no longer matches what was last seen.

It is a three-way comparison per slug. ``lesson_file_state`` remembers which
row version and which text the file held when both sides last agreed, so a
difference always has an owner:

* only the file moved: a local edit, written to the table with a new HLC;
* only the row moved: a peer's change, rendered into the file;
* both moved: concurrent edits, the later one wins and the other text goes to
  the recovery trash.

Applying a peer's row therefore can never look like a local edit, and a crash
at any point is finished by the next call, because nothing is remembered that
is not already true of the file.

HLCs carry the time of the *edit* (the file's mtime; on first contact the
lesson's own timestamp), not the time this code noticed it: a node that was
off for a day must not beat an edit made elsewhere in the meantime.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
import stat as stat_module
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import lessons
from .capture import is_migrated
from .identity import _fmt, parse_hlc, read_node_id

logger = logging.getLogger(__name__)

# A file that lost more than this many lessons at once was damaged or
# truncated, not edited: nothing is deleted and the lessons are written back.
_MASS_REMOVAL_MIN = 20
_MASS_REMOVAL_SHARE = 10  # percent of the lessons the file held
# A file that looks damaged may be a save still in progress. Wait until it has
# been quiet for this long before judging it.
_SETTLE_S = 5.0
_WARN_EVERY_S = 900.0

_BEGIN_RE = re.compile(r"<!-- LESSON:BEGIN slug=(\S+)")
_TS_RE = re.compile(r"\sts=(\d+)")


class FileUnsettled(RuntimeError):
    """The file is being written right now; try again on the next call."""


@dataclass
class _File:
    head: str = ""
    sections: dict[str, str] = field(default_factory=dict)
    # Earlier copies of a slug that occurs more than once.
    duplicates: list[tuple[str, str]] = field(default_factory=list)
    # Text between lessons; a slug marks a BEGIN marker without its END.
    fragments: list[tuple[str | None, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _Row:
    section: str
    added_at: int
    hlc: str
    origin: str


@dataclass
class _Plan:
    puts: dict[str, _Row] = field(default_factory=dict)
    deletes: dict[str, str] = field(default_factory=dict)  # slug -> hlc
    superseded: set[str] = field(default_factory=set)
    archive: list[tuple[str, str, str]] = field(default_factory=list)


def _sha(section: str) -> str:
    return hashlib.sha256(section.encode("utf-8")).hexdigest() if section else ""


def _marker_ts(section: str) -> int:
    match = _TS_RE.search(section.split("-->", 1)[0])
    return int(match.group(1)) if match else 0


def _text_of(section: str) -> str:
    """The lesson without its BEGIN marker (timestamps and provenance)."""
    return section.split("-->", 1)[-1].strip()


# ── reading and rendering the file ──────────────────────────────────────────

def _token(st: os.stat_result) -> str:
    return f"{st.st_mtime_ns}:{st.st_size}:{st.st_ino}"


def _stat(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except FileNotFoundError:
        return None


def _read(path: Path) -> tuple[str, os.stat_result | None]:
    try:
        with path.open("rb") as handle:
            before = os.fstat(handle.fileno())
            data = handle.read()
            after = os.fstat(handle.fileno())
    except FileNotFoundError:
        return "", None
    if _token(before) != _token(after):
        raise FileUnsettled("lessons file changed while it was read")
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"), after


def _parse(text: str) -> _File:
    out = _File()
    gaps: list[str] = []
    pos = 0
    for match in lessons._BLOCK_RE.finditer(text):
        gaps.append(text[pos:match.start()])
        pos = match.end()
        slug, section = match.group("slug"), match.group(0)
        kept = out.sections.get(slug)
        if kept is None:
            out.sections[slug] = section
        elif _marker_ts(section) > _marker_ts(kept):
            out.duplicates.append((slug, kept))
            out.sections[slug] = section
        else:
            out.duplicates.append((slug, section))
    gaps.append(text[pos:])
    # A dangling BEGIN marker must not stay ahead of the lessons: it would
    # swallow them as soon as a matching END appeared further down.
    first = _BEGIN_RE.search(gaps[0])
    if first:
        out.head = gaps[0][:first.start()]
        gaps[0] = gaps[0][first.start():]
    else:
        out.head = gaps[0]
        gaps[0] = ""
    for gap in gaps:
        for piece in re.split(r"(?=<!-- LESSON:BEGIN slug=)", gap):
            if piece.strip():
                marker = _BEGIN_RE.match(piece)
                out.fragments.append(
                    (marker.group(1) if marker else None, piece.strip()))
    return out


def _valid(slug: str, section: str) -> bool:
    match = lessons._BLOCK_RE.fullmatch(section)
    return bool(match) and match.group("slug") == slug


def _render(head: str, rows: dict[str, _Row], fragments: list[str]) -> str:
    """The canonical file: same rows, same bytes on every node.

    Only the text above the first lesson and stray text between lessons are
    this node's own; the latter is kept after the last lesson.
    """
    ordered = sorted(rows.items(), key=lambda item: (item[1].added_at, item[0]))
    blocks = [row.section for _slug, row in ordered] + fragments
    return ((head.rstrip() or lessons._HEADER.rstrip()) + "\n\n"
            + "".join(block + "\n\n" for block in blocks))


def _write(path: Path, text: str, seen: os.stat_result | None) -> os.stat_result:
    """Replace the file atomically, unless somebody changed it since ``seen``."""
    target = Path(os.path.realpath(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name(f"{target.name}.{os.getpid()}.sync.tmp")
    try:
        with staged.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if seen is not None:
            os.chmod(staged, stat_module.S_IMODE(seen.st_mode))
        now = _stat(target)
        if (now and _token(now)) != (seen and _token(seen)):
            raise FileUnsettled("lessons file changed while it was rendered")
        written = staged.stat()
        os.replace(staged, target)
        return written
    finally:
        staged.unlink(missing_ok=True)


# ── database side ───────────────────────────────────────────────────────────

def _load_rows(conn) -> dict[str, _Row]:
    return {r[0]: _Row(r[1], int(r[2] or 0), r[3] or "", r[4] or "")
            for r in conn.execute(
                "SELECT slug,section,added_at,hlc,origin_node FROM lessons")}


def _load_tombstones(conn) -> dict[str, tuple[str, str]]:
    """slug -> (hlc, origin) of its newest delete."""
    out: dict[str, tuple[str, str]] = {}
    # `+op` keeps the planner on the (tbl, gid, …) index: deletes of all other
    # tables share the (op, …) one.
    for slug, hlc, origin in conn.execute(
        "SELECT gid,hlc,origin_node FROM sync_oplog "
        "WHERE tbl='lessons' AND +op='del'"
    ):
        if slug not in out or hlc > out[slug][0]:
            out[slug] = (hlc, origin)
    return out


def _load_meta(conn) -> tuple | None:
    return conn.execute(
        "SELECT path,node_id,file_token,high_water FROM lesson_file_meta "
        "WHERE id=1").fetchone()


def _idle(conn, path: Path, node: str) -> bool:
    """Neither side moved since they last agreed. Reads no file content."""
    meta = _load_meta(conn)
    st = _stat(path)
    if meta is None or st is None:
        return False
    if (meta[0], meta[1], meta[2]) != (str(path), node, _token(st)):
        return False
    return conn.execute(
        "SELECT EXISTS(SELECT 1 FROM lessons l LEFT JOIN lesson_file_state s "
        "ON s.slug=l.slug WHERE s.hlc IS NOT l.hlc) OR "
        "EXISTS(SELECT 1 FROM lesson_file_state s WHERE NOT EXISTS "
        "(SELECT 1 FROM lessons l WHERE l.slug=s.slug))"
    ).fetchone()[0] == 0


def _recorded_edit_times(conn) -> dict[str, int]:
    """slug -> last write this node recorded; a patch leaves ``ts`` alone."""
    return {r[0]: int(r[1] or 0) for r in conn.execute(
        "SELECT target, MAX(created_at) FROM events "
        "WHERE kind IN ('lesson_append','lesson_restore') GROUP BY target")
        if r[0]}


class _Clock:
    """HLCs for local lesson writes: the edit's own time, never reused.

    Peers ask for "lessons of origin N above h", so a new write must sort
    above everything this node stamped before (``floor``), however old the
    edit is. Writes of one call commit together and need no order among
    themselves.
    """

    def __init__(self, node: str, floor: str):
        self.node, self.floor, self.high_water = node, floor, floor
        self.now_ms = int(time.time() * 1000)

    def at(self, edited: tuple[int, int]) -> str:
        """HLC of an edit given as (milliseconds, tie-break counter)."""
        ms, counter = edited
        return _fmt(max(0, min(ms, self.now_ms)), min(counter, 999_999), self.node)

    def stamp(self, edited: tuple[int, int], *above: str) -> str:
        hlc, floor = self.at(edited), max(self.floor, *above, "")
        if hlc <= floor:
            phys, counter, _node = parse_hlc(floor)
            hlc = _fmt(phys, counter + 1, self.node)
        self.high_water = max(self.high_water, hlc)
        return hlc


def _merge(parsed: _File, rows: dict[str, _Row], base: dict[str, tuple[str, str]],
           tombstones: dict[str, tuple[str, str]], clock: _Clock,
           edited, first_contact: bool, keep_missing: bool) -> _Plan:
    """Decide, per slug, which side moved and who wins. No side effects."""
    plan = _Plan()
    for slug in sorted(parsed.sections.keys() | rows.keys() | base.keys()):
        in_file = parsed.sections.get(slug, "")
        row = rows.get(slug)
        seen_hlc, seen_sha = base.get(slug, ("", ""))
        if row is not None and row.section == in_file:
            continue
        if _sha(in_file) == seen_sha:
            if in_file:  # the row moved, or is gone
                _displace(plan, slug, in_file, row.section if row else "")
            continue
        if not in_file and keep_missing:
            continue
        row_hlc = row.hlc if row else ""
        deleted_hlc = tombstones.get(slug, ("", ""))[0]
        other = max(row_hlc, deleted_hlc)
        if first_contact:
            contested = bool(other)
        else:
            contested = (row_hlc != seen_hlc) if row else slug in base
        when = edited(slug, in_file)
        if contested and clock.at(when) <= other:
            if in_file:
                _displace(plan, slug, in_file, row.section if row else "")
                plan.superseded.add(slug)
            continue
        if in_file:
            if contested and row is not None:
                _displace(plan, slug, row.section, in_file)
            plan.puts[slug] = _Row(
                in_file, row.added_at if row else _marker_ts(in_file)
                or clock.now_ms // 1000,
                clock.stamp(when, other), clock.node)
        elif row is not None:
            plan.deletes[slug] = clock.stamp(when, other)
            plan.archive.append(("lesson", slug, row.section))
    return plan


def _displace(plan: _Plan, slug: str, loser: str, winner: str) -> None:
    """Keep ``loser`` recoverable; an empty ``winner`` means a deletion."""
    if _text_of(loser) != _text_of(winner):
        plan.archive.append(
            ("lesson_replaced" if winner else "lesson", slug, loser))


def _archive(conn, path: Path, items: list[tuple[str, str, str]]) -> None:
    """Save texts this call is about to drop where lesson_restore looks."""
    from ..trash import (
        capture_removed_lesson, latest_lesson_artifact, read_lesson_artifact,
    )

    for kind, slug, section in items:
        usage = None
        if kind == "lesson":
            latest = latest_lesson_artifact(slug)
            if latest is not None:
                try:
                    if read_lesson_artifact(latest)[0].strip() == section.strip():
                        continue  # lesson_remove already saved it
                except (OSError, ValueError):
                    pass
            row = conn.execute(
                "SELECT * FROM lesson_usage WHERE slug=?", (slug,)).fetchone()
            usage = lessons._row_dict(row) if hasattr(row, "keys") else None
        capture_removed_lesson(
            slug=slug, section=section + "\n\n", source="", lessons_path=path,
            char_start=0, char_end=0, post_remove_sha256="", usage_row=usage,
            kind=kind,
        )


def _looks_damaged(parsed: _File, text: str, base: dict) -> bool:
    """Lessons are missing in a way no editor or tool would leave behind."""
    if not base:
        return False
    if not text.strip():
        return True
    missing = sum(1 for slug, (_hlc, sha) in base.items()
                  if sha and slug not in parsed.sections)
    return missing > max(_MASS_REMOVAL_MIN,
                         len(base) * _MASS_REMOVAL_SHARE // 100)


def _save_state(conn, rows: dict[str, _Row]) -> None:
    conn.execute("DELETE FROM lesson_file_state")
    conn.executemany(
        "INSERT INTO lesson_file_state(slug,hlc,sha) VALUES(?,?,?)",
        [(slug, row.hlc, _sha(row.section) if _valid(slug, row.section) else "")
         for slug, row in rows.items()])


def _save_meta(conn, path: Path, node: str, token: str, high_water: str) -> None:
    conn.execute(
        "INSERT INTO lesson_file_meta(id,path,node_id,file_token,high_water) "
        "VALUES(1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET path=excluded.path, "
        "node_id=excluded.node_id, file_token=excluded.file_token, "
        "high_water=excluded.high_water", (str(path), node, token, high_water))


def reconcile(conn: sqlite3.Connection, path: Path | None = None) -> bool:
    """Make ``lessons.md`` and the ``lessons`` table agree.

    Returns False when there was nothing to do; that costs one ``stat`` and
    two indexed lookups. Raises when the file is being written, or when the
    database or the disk refuses; the next call then starts over.
    """
    if not is_migrated(conn):
        return False
    path = path or lessons.get_path()
    node = read_node_id(conn)
    if not node or _idle(conn, path, node):
        return False
    with lessons._lessons_file_lock(path):
        _reconcile_locked(conn, path, node)
    return True


def _reconcile_locked(conn, path: Path, node: str) -> None:
    from . import protocol

    text, seen = _read(path)
    parsed = _parse(text)
    # A table with no usable record of this file (first run after the upgrade,
    # another path, a copied database) must not read absence as deletion.
    conn.execute("BEGIN IMMEDIATE")
    try:
        meta = _load_meta(conn)
        first_contact = (
            meta is None or (meta[0], meta[1]) != (str(path), node) or seen is None)
        base = {} if first_contact else {
            r[0]: (r[1], r[2]) for r in conn.execute(
                "SELECT slug,hlc,sha FROM lesson_file_state")}
        rows, tombstones = _load_rows(conn), _load_tombstones(conn)

        keep_missing = _looks_damaged(parsed, text, base)
        broken = {slug for slug, _piece in parsed.fragments if slug in rows}
        if (keep_missing or broken) and time.time() - seen.st_mtime < _SETTLE_S:
            raise FileUnsettled("lessons file looks incomplete")
        if keep_missing:
            logger.warning(
                "lessons file lost %d of %d lessons at once; restoring them "
                "from the database (use lesson_remove to delete lessons)",
                len(base.keys() - parsed.sections.keys()), len(base))
        fragments = []
        for slug, piece in parsed.fragments:
            if slug in broken:  # the stored lesson replaces its torn copy
                parsed.sections.setdefault(slug, rows[slug].section)
            else:
                fragments.append(piece)

        clock = _Clock(node, max(
            [meta[3] if meta and meta[1] == node else ""]
            + [r.hlc for r in rows.values() if r.origin == node]
            + [hlc for hlc, origin in tombstones.values() if origin == node]))
        recorded = _recorded_edit_times(conn) if first_contact else {}
        mtime_ms = seen.st_mtime_ns // 1_000_000 if seen else 0

        def edited(slug: str, section: str) -> tuple[int, int]:
            if not first_contact:
                return mtime_ms, 0
            # Different texts with one timestamp are an original and a patched
            # version without a recorded patch event. Patches mostly add to a
            # lesson, so every node takes the longer text for the later one.
            return (1000 * max(_marker_ts(section), recorded.get(slug, 0)),
                    len(section))

        plan = _merge(parsed, rows, base, tombstones, clock, edited,
                      first_contact, keep_missing)
        plan.archive += [("lesson_replaced", slug, section)
                         for slug, section in parsed.duplicates
                         if _text_of(section) != _text_of(parsed.sections[slug])]
        torn = [(slug, piece) for slug, piece in parsed.fragments if slug in broken]
        plan.archive += [("lesson_replaced", slug, piece) for slug, piece in torn]

        for slug, row in plan.puts.items():
            rows[slug] = row
        for slug in plan.deletes:
            del rows[slug]
        rendered = {s: r for s, r in rows.items() if _valid(s, r.section)}
        for slug in rows.keys() - rendered.keys():
            logger.warning("lesson %r received in an unusable form; not "
                           "written to the lessons file", slug[:80])
        new_text = _render(parsed.head, rendered, fragments)
        if _parse(new_text).sections != {
                s: r.section for s, r in rendered.items()}:
            # Stray text that pairs up with a marker. It cannot stay.
            plan.archive += [("lesson_replaced", "stray-text", piece)
                             for piece in fragments]
            new_text = _render(parsed.head, rendered, [])
            if _parse(new_text).sections != {
                    s: r.section for s, r in rendered.items()}:
                raise ValueError("lessons cannot be rendered consistently")

        _archive(conn, path, plan.archive)
        for slug, row in plan.puts.items():
            conn.execute(
                "INSERT INTO lessons(slug,section,added_at,hlc,origin_node) "
                "VALUES(?,?,?,?,?) ON CONFLICT(slug) DO UPDATE SET "
                "section=excluded.section, added_at=excluded.added_at, "
                "hlc=excluded.hlc, origin_node=excluded.origin_node",
                (slug, row.section, row.added_at, row.hlc, row.origin))
        for slug, hlc in plan.deletes.items():
            conn.execute("DELETE FROM lessons WHERE slug=?", (slug,))
            protocol._record_tombstone(conn, "lessons", slug, hlc, node)
        for slug in parsed.sections.keys() - rows.keys():
            conn.execute("DELETE FROM lesson_usage WHERE slug=?", (slug,))

        if new_text == text and seen is not None:
            _save_state(conn, rows)
            _save_meta(conn, path, node, _token(seen), clock.high_water)
            conn.commit()
            return
        # The file is replaced only after the edits read from it are durable.
        # Until then the record says what the file still holds.
        for slug, row in plan.puts.items():
            _remember(conn, slug, row.hlc, _sha(row.section))
        for slug in plan.deletes:
            conn.execute("DELETE FROM lesson_file_state WHERE slug=?", (slug,))
        if first_contact:
            conn.execute("DELETE FROM lesson_file_state")
            for slug, section in parsed.sections.items():
                known = rows.get(slug)
                same = known is not None and known.section == section
                _remember(conn, slug, known.hlc if same else "", _sha(section))
        for slug in plan.superseded:
            _remember(conn, slug, "", _sha(parsed.sections[slug]))
        _save_meta(conn, path, node, "", clock.high_water)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise

    written = _write(path, new_text, seen)
    conn.execute("BEGIN IMMEDIATE")
    try:
        _save_state(conn, rows)
        _save_meta(conn, path, node, _token(written), clock.high_water)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _remember(conn, slug: str, hlc: str, sha: str) -> None:
    conn.execute(
        "INSERT INTO lesson_file_state(slug,hlc,sha) VALUES(?,?,?) "
        "ON CONFLICT(slug) DO UPDATE SET hlc=excluded.hlc, sha=excluded.sha",
        (slug, hlc, sha))


_last_warning: tuple[str, float] = ("", 0.0)


def refresh(conn: sqlite3.Connection) -> None:
    """:func:`reconcile` for the sync loops: a lessons problem is logged and
    retried on the next tick, and never holds up the other tables."""
    global _last_warning
    try:
        reconcile(conn)
    except FileUnsettled as exc:
        logger.debug("lesson sync postponed: %s", exc)
    except Exception as exc:
        kind, now = f"{type(exc).__name__}: {exc}", time.monotonic()
        if _last_warning[0] != kind or now - _last_warning[1] >= _WARN_EVERY_S:
            _last_warning = (kind, now)
            logger.warning("lesson sync failed, will retry: %s", kind)


def peer_written(conn: sqlite3.Connection) -> dict[str, str]:
    """slug -> body of the lessons whose current text came from a peer.

    The writing node reviews its own lessons; reviewing them again here would
    pay for the same model work once per machine.
    """
    if not is_migrated(conn):
        return {}
    out = {}
    for slug, section in conn.execute(
        "SELECT slug, section FROM lessons WHERE origin_node IS NOT ?",
        (read_node_id(conn),),
    ):
        match = lessons._BLOCK_RE.fullmatch(section)
        if match:
            out[slug] = match.group("body").strip()
    return out
