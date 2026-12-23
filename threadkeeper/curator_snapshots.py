"""Recoverable snapshots for destructive curator passes.

The autonomous curator runs as a spawned child and, in destructive mode, calls
the normal lesson/skill mutators itself. This module gives the parent a
fail-closed pre-mutation archive and lets those mutators add per-pass
tombstones/telemetry when they are running inside that curator child.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import identity, lessons
from .config import (
    CLAUDE_SKILLS_DIR,
    CURATOR_MAX_DESTRUCTIVE_PER_PASS,
    CURATOR_REPORTS_DIR,
    CURATOR_SNAPSHOT_RETENTION,
    WRITE_ORIGIN,
)
from .identity import _ensure_session


PASS_ID_ENV = "THREADKEEPER_CURATOR_PASS_ID"
SNAPSHOT_DIR_ENV = "THREADKEEPER_CURATOR_SNAPSHOT_DIR"
# Which half of a curator batch a child runs: the evaluator proposes, the
# verifier independently tries to refute each proposal and applies survivors.
PHASE_ENV = "THREADKEEPER_CURATOR_PHASE"
VERIFY_PHASE = "verify"
EVALUATE_PHASE = "evaluate"
# The verifier may only touch the lessons and skills its batch's proposals
# name; the parent writes that scope next to the pass snapshot.
VERIFY_BATCH_ENV = "THREADKEEPER_CURATOR_VERIFY_BATCH"
VERIFY_SCOPE_DIR = "verify_scope"
_SCOPE_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.:-]{2,}")
# Curator identity reaches a child through the process environment, which is
# shared by every thread. Hold this lock while it is set for one launch so a
# concurrent launch (for example a watchdog continuation) cannot inherit it.
CHILD_ENV_LOCK = threading.Lock()
ACTION_EVENT = "curator_destructive_action"
SNAPSHOT_EVENT = "curator_snapshot"
CAP_EVENT = "curator_destructive_cap"

_SAFE_PASS_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")


def snapshots_root(reports_dir: Path | None = None) -> Path:
    return (reports_dir or CURATOR_REPORTS_DIR) / "snapshots"


def current_pass_id() -> str:
    return os.environ.get(PASS_ID_ENV, "").strip()


def is_curator_evaluator() -> bool:
    """A curator child that may only propose destructive changes."""
    return (
        WRITE_ORIGIN == "curator"
        and os.environ.get(PHASE_ENV, "").strip() != VERIFY_PHASE
    )


def is_curator_verifier() -> bool:
    """A curator verifier inside a snapshotted pass.

    This is the agent that applies destructive and protected-entry changes,
    after it has failed to refute them.
    """
    return bool(
        WRITE_ORIGIN == "curator"
        and os.environ.get(PHASE_ENV, "").strip() == VERIFY_PHASE
        and current_pass_id()
        and os.environ.get(SNAPSHOT_DIR_ENV, "").strip()
    )


def _verify_scope_path(snapshot_dir: Path, batch_index: int) -> Path:
    return snapshot_dir / VERIFY_SCOPE_DIR / f"batch-{int(batch_index):03d}.json"


def write_verify_scope(
    snapshot_dir: Path,
    batch_index: int,
    pass_id: str,
    proposals: str,
) -> None:
    """Record every name a batch's proposals mention as the verifier's scope.

    Tokens rather than parsed fields keep this robust to how the evaluator
    formatted its proposals; an extra word cannot widen the scope to a real
    lesson or skill that the proposals do not name.
    """
    path = _verify_scope_path(Path(snapshot_dir), batch_index)
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = sorted(set(_SCOPE_TOKEN_RE.findall(proposals.lower())))
    _write_json(path, {"pass_id": pass_id, "batch_index": int(batch_index), "keys": keys})


def verifier_scope_refusal(key: str) -> str:
    """Error when the verifier would touch an entry its proposals do not name.

    Fails closed: a missing or unreadable scope refuses every mutation.
    """
    if not is_curator_verifier():
        return ""
    try:
        batch_index = int(os.environ.get(VERIFY_BATCH_ENV, "").strip())
        data = json.loads(
            _verify_scope_path(current_snapshot_dir(), batch_index).read_text(
                encoding="utf-8",
            )
        )
    except (OSError, TypeError, ValueError):
        return f"ERR verify_scope_unavailable key={key}"
    if data.get("pass_id") != current_pass_id():
        return f"ERR verify_scope_unavailable key={key}"
    if key.strip().lower() not in set(data.get("keys") or ()):
        return (
            f"ERR outside_verify_scope key={key}; the verifier may only change "
            "entries its proposals name"
        )
    return ""


def verification_required_error(action: str, key: str) -> str:
    return (
        f"ERR verification_required action={action} key={key}; list it under "
        "VERIFY PROPOSALS in the report so the curator verifier can check "
        "and apply it"
    )


def current_snapshot_dir() -> Path | None:
    raw = os.environ.get(SNAPSHOT_DIR_ENV, "").strip()
    return Path(raw).expanduser() if raw else None


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]+", "_", value.strip())[:160] or "item"


def _validate_pass_id(pass_id: str) -> str:
    pass_id = pass_id.strip()
    if not pass_id or not _SAFE_PASS_RE.match(pass_id):
        raise ValueError("invalid pass_id")
    return pass_id


def _snapshot_dir(pass_id: str,
                  reports_dir: Path | None = None) -> Path:
    return snapshots_root(reports_dir) / _validate_pass_id(pass_id)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def _iter_skill_dirs() -> list[tuple[Path, list[Path]]]:
    """Return every configured skills root with direct child skill dirs."""
    try:
        from .tools import skills as skill_tools

        roots = skill_tools._skill_roots()
    except Exception:
        roots = [CLAUDE_SKILLS_DIR]

    out: list[tuple[Path, list[Path]]] = []
    seen_roots: set[Path] = set()
    for root in roots:
        root = root.expanduser()
        key = root.resolve(strict=False)
        if key in seen_roots:
            continue
        seen_roots.add(key)
        dirs: list[Path] = []
        if root.exists():
            for child in sorted(root.iterdir(), key=lambda p: p.name):
                if child.name.startswith("."):
                    continue
                if child.is_dir() and (child / "SKILL.md").is_file():
                    dirs.append(child)
        out.append((root, dirs))
    return out


def _snapshot_has_live_recovery(
    conn: sqlite3.Connection | None,
    pass_id: str,
) -> bool:
    """Keep active and unapplied workflow recovery material regardless of count."""
    if conn is None:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM curator_passes WHERE pass_id=?", (pass_id,)
        ).fetchone()
        if row is None:
            return False
        # A lifecycle-ledger row makes this snapshot part of the coordinated
        # workflow policy. Its own retention pass, not this legacy snapshot
        # count cap, owns eventual deletion so reports/manifests/snapshots do
        # not age out on different schedules.
        return True
    except sqlite3.Error:
        # Fail closed: if the workflow ledger cannot be read, do not delete a
        # recovery archive merely to satisfy the older count cap.
        return True


def _prune_old_snapshots(retention: int,
                         reports_dir: Path | None = None,
                         conn: sqlite3.Connection | None = None) -> None:
    keep = max(1, int(retention))
    root = snapshots_root(reports_dir)
    if not root.exists():
        return
    dirs = [p for p in root.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: (p.name, p.stat().st_mtime), reverse=True)
    for old in dirs[keep:]:
        if _snapshot_has_live_recovery(conn, old.name):
            continue
        if conn is None:
            # Legacy direct callers do not have a durable operation journal;
            # still refuse links rather than recursively following one.
            if old.is_symlink():
                continue
            shutil.rmtree(old, ignore_errors=True)
            continue
        from .workflow_artifacts import _journal_delete

        _journal_delete(
            conn,
            path=str(old),
            root=root,
            now=int(time.time()),
        )


def create_curator_snapshot(
    pass_id: str,
    *,
    conn: sqlite3.Connection | None = None,
    reports_dir: Path | None = None,
    retention: int = CURATOR_SNAPSHOT_RETENTION,
) -> Path:
    """Archive lessons.md plus all in-scope skill dirs before mutation."""
    pass_id = _validate_pass_id(pass_id)
    reports_dir = reports_dir or CURATOR_REPORTS_DIR
    snap = _snapshot_dir(pass_id, reports_dir)
    if snap.exists():
        shutil.rmtree(snap)
    snap.mkdir(parents=True, exist_ok=False)

    now = int(time.time())
    lesson_path = lessons.get_path()
    lesson_meta: dict[str, Any] = {
        "path": str(lesson_path),
        "snapshot": "lessons.md",
        "exists": lesson_path.exists(),
        "count": lessons.count_lessons(lesson_path) if lesson_path.exists() else 0,
    }
    if lesson_path.exists():
        shutil.copy2(lesson_path, snap / "lessons.md")

    skill_roots: list[dict[str, Any]] = []
    for idx, (root, dirs) in enumerate(_iter_skill_dirs()):
        root_id = f"root-{idx}"
        root_entry: dict[str, Any] = {
            "id": root_id,
            "path": str(root),
            "skills": [],
        }
        for sdir in dirs:
            rel = Path("skills") / root_id / sdir.name
            shutil.copytree(sdir, snap / rel)
            root_entry["skills"].append({
                "name": sdir.name,
                "snapshot": rel.as_posix(),
            })
        skill_roots.append(root_entry)

    manifest = {
        "pass_id": pass_id,
        "created_at": now,
        "lessons": lesson_meta,
        "skill_roots": skill_roots,
    }
    _write_json(snap / "manifest.json", manifest)
    _prune_old_snapshots(retention, reports_dir, conn)

    if conn is not None:
        _ensure_session(conn)
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                identity._session_id or "",
                SNAPSHOT_EVENT,
                pass_id,
                f"path={snap} lessons={lesson_meta['count']} "
                f"skills={sum(len(r['skills']) for r in skill_roots)}",
                now,
            ),
        )
        conn.commit()
    return snap


def _write_text_tombstone(
    snapshot_dir: Path,
    artifact: str,
    action: str,
    key: str,
    body: str,
) -> str:
    rel = Path("tombstones") / artifact / action / f"{_safe_name(key)}.md"
    path = snapshot_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return rel.as_posix()


def capture_skill_tombstone(action: str, name: str, skill_dir: Path) -> str:
    snap = current_snapshot_dir()
    if not current_pass_id() or snap is None or not skill_dir.exists():
        return ""
    rel = Path("tombstones") / "skills" / action / _safe_name(name)
    dst = snap / rel
    try:
        if dst.exists():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(skill_dir, dst)
    except OSError:
        return ""
    return rel.as_posix()


def record_curator_action(
    conn: sqlite3.Connection,
    *,
    action: str,
    artifact: str,
    key: str,
    body: str = "",
    snapshot_rel: str = "",
) -> str:
    """Record one curator mutation and optional tombstone body.

    No-ops unless the current process is a curator child with a pass id.
    """
    pass_id = current_pass_id()
    if not pass_id:
        return ""
    snap = current_snapshot_dir()
    body_rel = snapshot_rel
    if body and snap is not None:
        try:
            body_rel = _write_text_tombstone(snap, artifact, action, key, body)
        except OSError:
            body_rel = snapshot_rel

    summary = (
        f"action={action} artifact={artifact} key={_safe_name(key)} "
        f"snapshot={body_rel or '-'}"
    )
    try:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, ?, ?, ?, strftime('%s','now'))",
            (identity._session_id or "", ACTION_EVENT, pass_id, summary),
        )
    except sqlite3.OperationalError:
        return body_rel
    return body_rel


def admit_curator_destructive_action(
    conn: sqlite3.Connection,
    *,
    action: str,
    artifact: str,
    key: str,
    transaction_open: bool = False,
) -> str | None:
    """Reserve one destructive curator operation for the current pass.

    Every bounded-inventory child spawned for a pass inherits the same pass
    identifier.  The ``BEGIN IMMEDIATE`` reservation serializes those children
    across MCP server processes, so a prompt cannot race several deletes past
    the configured total.  The admission row remains even if a later file
    operation fails; failing closed is preferable to restoring deletion
    authority after an uncertain partial mutation.

    Returns an error reason when the caller must not mutate, otherwise ``None``.
    Foreground and other non-curator writers deliberately bypass this guard.
    ``transaction_open=True`` lets a caller reserve the action beside another
    transaction-safe check; that caller owns the enclosing commit or rollback.
    """
    if WRITE_ORIGIN != "curator":
        return None

    _ensure_session(conn)
    pass_id = current_pass_id()
    limit = max(0, int(CURATOR_MAX_DESTRUCTIVE_PER_PASS))
    if not pass_id:
        return (
            "curator_destructive_cap_missing_pass_id "
            f"action={action} limit={limit}"
        )

    def record(outcome: str, used: int) -> None:
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, ?, ?, ?, strftime('%s','now'))",
            (
                identity._session_id or "",
                CAP_EVENT,
                pass_id,
                (
                    f"outcome={outcome} action={action} artifact={artifact} "
                    f"key={_safe_name(key)} limit={limit} used={used}"
                ),
            ),
        )

    owns_transaction = not transaction_open
    if transaction_open and not conn.in_transaction:
        return f"curator_destructive_cap_unavailable action={action}: transaction_required"
    try:
        if owns_transaction:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM events "
            "WHERE kind=? AND target=? AND summary LIKE 'outcome=admitted %'",
            (CAP_EVENT, pass_id),
        ).fetchone()
        used = int(row["n"] if row else 0)
        if used >= limit:
            record("refused", used)
            if owns_transaction:
                conn.commit()
            return (
                "curator_destructive_cap_exceeded "
                f"action={action} limit={limit} used={used}"
            )
        record("admitted", used)
        if owns_transaction:
            conn.commit()
        return None
    except sqlite3.Error as e:
        if owns_transaction and conn.in_transaction:
            conn.rollback()
        # A server-side safety guard must fail closed when accounting cannot
        # be persisted, rather than silently allowing an unbounded delete.
        return f"curator_destructive_cap_unavailable action={action}: {e}"


def _load_manifest(snapshot_dir: Path) -> dict[str, Any]:
    return json.loads((snapshot_dir / "manifest.json").read_text(encoding="utf-8"))


def _find_lesson_block(snapshot_lessons: Path, slug: str) -> tuple[str, dict] | None:
    if not snapshot_lessons.exists():
        return None
    text = snapshot_lessons.read_text(encoding="utf-8")
    items = {item["slug"]: item for item in lessons.iter_lessons(snapshot_lessons)}
    for match in lessons._BLOCK_RE.finditer(text):
        if match.group("slug") != slug:
            continue
        block = match.group(0).rstrip() + "\n\n"
        return block, items.get(slug, {})
    return None


def restore_lesson(pass_id: str, slug: str, conn: sqlite3.Connection) -> str:
    pass_id = _validate_pass_id(pass_id)
    slug = lessons._slugify(slug)
    snap = _snapshot_dir(pass_id)
    found = _find_lesson_block(snap / "lessons.md", slug)
    if found is None:
        return f"ERR lesson_not_in_snapshot slug={slug} pass_id={pass_id}"
    block, item = found

    target = lessons.get_path()
    with lessons._lessons_file_lock(target):
        lessons._ensure_file(target)
        text = target.read_text(encoding="utf-8")
        begin = f"<!-- LESSON:BEGIN slug={slug} "
        end = f"<!-- LESSON:END slug={slug} -->"
        if begin in text and end in text:
            head, _, rest = text.partition(begin)
            end_idx = rest.find(end)
            if end_idx < 0:
                return f"ERR current_lesson_malformed slug={slug}"
            tail = rest[end_idx + len(end):]
            text = head.rstrip() + "\n\n" + block + tail.lstrip("\n")
        else:
            text = text.rstrip() + "\n\n" + block
        target.write_text(text.rstrip() + "\n", encoding="utf-8")

    _ensure_session(conn)
    lessons.ensure_lesson_usage(conn, item)
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'curator_restore', ?, ?, strftime('%s','now'))",
        (identity._session_id or "", pass_id, f"artifact=lesson key={slug}"),
    )
    conn.commit()
    return f"ok restored_lesson={slug} from={snap}"


def restore_skill(pass_id: str, name: str, conn: sqlite3.Connection) -> str:
    pass_id = _validate_pass_id(pass_id)
    name = name.strip()
    try:
        from .tools import skills as skill_tools
    except Exception as e:
        return f"ERR skill_restore_unavailable={e}"
    if err := skill_tools._validate_name(name):
        return f"ERR {err}"

    snap = _snapshot_dir(pass_id)
    manifest = _load_manifest(snap)
    src: Path | None = None
    for root in manifest.get("skill_roots", []):
        for skill in root.get("skills", []):
            if skill.get("name") == name:
                src = snap / str(skill.get("snapshot", ""))
                break
        if src is not None:
            break
    if src is None or not src.is_dir():
        return f"ERR skill_not_in_snapshot name={name} pass_id={pass_id}"

    if refusal := skill_tools.publication_refusal(conn, name, src):
        return refusal
    dst = skill_tools._skill_dir(name)
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)
    skill_tools._mirror_skill_dir(name)
    skill_tools._record_event(name, "patch")

    _ensure_session(conn)
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'curator_restore', ?, ?, strftime('%s','now'))",
        (identity._session_id or "", pass_id, f"artifact=skill key={name}"),
    )
    conn.commit()
    return f"ok restored_skill={name} from={snap}"
