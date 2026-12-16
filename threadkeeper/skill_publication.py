"""Require a positive historical comparison before publishing a skill revision."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid

from . import caliper_client, config, curator_skill_eval as ce
from .helpers import single_flight_lock
from .history_caliper import Replay
from .skill_audit import _frontmatter, _tree_hash
from .skill_history import candidate_turns, digest


def _stage(base, name, source_dir, change):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", name):
        raise ValueError("invalid skill name")
    staged = base / "input" / "frozen" / name
    staged.parent.mkdir(parents=True)
    if source_dir.is_dir():
        ce._copy_skill(source_dir, staged)
    else:
        staged.mkdir()
    if change:
        relative, content = change
        if Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise ValueError("invalid skill path")
        target = staged / relative
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    fields, _, error = _frontmatter((staged / "SKILL.md").read_text(encoding="utf-8"))
    if error or fields.get("name") != name or not fields.get("description"):
        raise ValueError("invalid staged skill")
    return staged, str(fields["description"])[:800]


def _revision(folder):
    if folder.is_symlink():
        raise ValueError("invalid skill root")
    if not folder.exists():
        return "absent"
    result = _tree_hash(folder)
    if not result:
        raise ValueError("incomplete skill revision")
    return result


def improved(results):
    return bool(results) and all(r["with"] >= r["without"] for r in results) and any(
        r["with"] > r["without"] for r in results
    )


def _compare(conn, name, folder, change, source, sessions, root):
    from .caliper_runner import skill_text

    client = caliper_client.select_client(config.CURATOR_CALIPER_MODEL)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    original = _revision(folder)
    with tempfile.TemporaryDirectory(dir=root, prefix="assessment-") as work:
        base = Path(work)
        staged, trigger = _stage(base, name, folder, change)
        revision = _revision(staged)
        skill_text(staged)
        turns = candidate_turns(conn, trigger, source, sessions, client.cli)
        if not turns:
            return "ERR skill_history_gate no_eligible_history"
        replay = Replay(base, client, name)
        cases = replay.plan(turns, trigger)
        if not cases:
            return "ERR skill_history_gate no_relevant_task"
        results = replay.compare(cases)
        if len(results) != len(cases) or _revision(staged) != revision or _revision(folder) != original:
            return "ERR skill_history_gate stale_or_incomplete"
        passed = improved(results)
        proof = {
            "skill": name, "tree": revision, "runtime": replay.identity, "passed": passed,
            "created": int(time.time()), "attempts_per_arm": ce.ATTEMPTS,
            "cases": [
                {"turn_hash": case.turn.digest, "rubric_hash": digest(json.dumps(case.criteria)), **score}
                for case, score in zip(cases, results, strict=True)
            ],
        }
        receipt = root / "publication" / f"{uuid.uuid4().hex}.json"
        ce._save_private_bytes(receipt, json.dumps(proof).encode())
        from .db import run_write

        outcome = "improved" if passed else "no_improvement"
        run_write("caliper-comparison", lambda db: db.execute(
            "INSERT INTO events(session_id,kind,target,created_at) VALUES "
            "('','caliper_comparison',?,?)", (outcome, proof["created"]),
        ))
        if not passed:
            return f"ERR skill_history_gate no_improvement receipt={receipt.stem}"
    return ""


def publication_refusal(
    conn: sqlite3.Connection, name: str, folder: Path, *,
    change: tuple[str, str | None] | None = None,
    source: str = "", sessions: str = "", classification: str = "production",
) -> str:
    """Evaluate the exact resulting tree. No verdict is reusable by a later write."""
    if not config.SKILL_HISTORY_GATE or classification == "fixture":
        return ""
    root = config.CURATOR_CALIPER_DIR or config.DB_PATH.parent / "caliper"
    try:
        with single_flight_lock("curator-caliper") as acquired:
            if not acquired:
                return "ERR skill_history_gate evaluation_running"
            return _compare(conn, name, folder, change, source, sessions, root)
    except caliper_client.ClientUnavailable as exc:
        return f"ERR skill_history_gate {exc}"
    except Exception as exc:
        # Never put dialog excerpts, provider errors or model output in a tool result.
        return f"ERR skill_history_gate evaluation_failed type={type(exc).__name__}"
