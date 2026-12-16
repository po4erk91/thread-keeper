"""Autonomous Curator — periodic library audit.

The Curator inspection is LLM-driven, so we don't fork a real Claude
in unit tests. We exercise the pure scaffolding:

  * cursor advances on each pass
  * empty inventory → below_threshold (skip spawn)
  * inventory ≥ CURATOR_MIN_LESSONS → spawn() invoked with right args
  * dry_run returns inventory without spawning
  * REPORTS_DIR created on first spawn so the child has a place to write
  * daemon does NOT start in slim children (cascade prevention, same
    pattern as shadow_review)
"""

from __future__ import annotations

from contextlib import closing
import json
import pytest
import os
import re
import shutil
import sys
import time
from pathlib import Path


_FAKE_CID = "aaaa1111-2222-3333-4444-555566667777"


def _write_bulk_lessons(path: Path, count: int) -> None:
    now = int(time.time()) - 90 * 86400
    sections = [
        "# thread-keeper lessons\n\n"
        "Procedural knowledge accumulated across sessions.\n\n"
    ]
    for i in range(count):
        slug = f"bulk-lesson-{i:04d}"
        body = "body " + ("x" * 240)
        sections.append(
            f"<!-- LESSON:BEGIN slug={slug} ts={now + i} "
            "source=shadow origin=shadow_review -->\n"
            f"## {slug}\n"
            f"> summary {i}\n\n"
            f"{body}\n"
            f"<!-- LESSON:END slug={slug} -->\n\n"
        )
    path.write_text("".join(sections), encoding="utf-8")


def _bootstrap(
    tmp_path,
    monkeypatch,
    interval="0",
    min_lessons="3",
    promotion_min_lessons="3",
    destructive=None,
    retention=None,
    max_destructive=None,
    max_concurrent=None,
    write_origin="foreground",
    spawned_child="0",
    web_research="0",
):
    env = {
        "THREADKEEPER_DB": str(tmp_path / "db.sqlite"),
        "CLAUDE_SKILLS_DIR": str(tmp_path / "skills"),
        "CLAUDE_PROJECTS_DIR": str(tmp_path / "fake_claude_projects"),
        "THREADKEEPER_INGEST_INTERVAL_S": "0",
        "THREADKEEPER_INGEST_CAP": "0",
        "THREADKEEPER_SKILL_WATCH_INTERVAL_S": "0",
        "THREADKEEPER_SPAWN_BUDGET_POLL_S": "0",
        "THREADKEEPER_SEARCH_PROXY_POLL_S": "0",
        "THREADKEEPER_SHADOW_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_CURATOR_INTERVAL_S": interval,
        "THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS": "0",
        "THREADKEEPER_CURATOR_MIN_LESSONS": min_lessons,
        "THREADKEEPER_CURATOR_PROMOTION_MIN_LESSONS": promotion_min_lessons,
        "THREADKEEPER_CURATOR_REPORTS_DIR": str(tmp_path / "curator"),
        "THREADKEEPER_LESSONS": str(tmp_path / "lessons.md"),
        "THREADKEEPER_TASK_LOG_DIR": str(tmp_path / "tasks"),
        "THREADKEEPER_CLIENT": "pytest",
        "THREADKEEPER_FORCE_CID": _FAKE_CID,
        "THREADKEEPER_WRITE_ORIGIN": write_origin,
        "THREADKEEPER_SPAWNED_CHILD": spawned_child,
        # Most tests exercise the evaluator path directly; the two-phase
        # research flow has its own tests below with web_research="1".
        "THREADKEEPER_CURATOR_WEB_RESEARCH": web_research,
    }
    if destructive is not None:
        env["THREADKEEPER_CURATOR_DESTRUCTIVE"] = destructive
    if retention is not None:
        env["THREADKEEPER_CURATOR_SNAPSHOT_RETENTION"] = retention
    if max_destructive is not None:
        env["THREADKEEPER_CURATOR_MAX_DESTRUCTIVE_PER_PASS"] = max_destructive
    if max_concurrent is not None:
        env["THREADKEEPER_CURATOR_MAX_CONCURRENT_BATCHES"] = max_concurrent
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    Path(env["CLAUDE_PROJECTS_DIR"]).mkdir(parents=True, exist_ok=True)
    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]
    import threadkeeper.server  # noqa: F401
    from threadkeeper import db, curator, identity, lessons
    return {
        "db": db,
        "curator": curator,
        "identity": identity,
        "lessons": lessons,
        "reports_dir": Path(env["THREADKEEPER_CURATOR_REPORTS_DIR"]),
        "lessons_path": Path(env["THREADKEEPER_LESSONS"]),
        "skills_dir": Path(env["CLAUDE_SKILLS_DIR"]),
        "task_log_dir": Path(env["THREADKEEPER_TASK_LOG_DIR"]),
    }


def _add_skill(
    pkg,
    name: str = "research-topic-skill",
    *,
    origin: str | None = "background_review",
    pinned: int = 0,
    use_count: int = 0,
) -> None:
    """A primary-store skill, so a batch has something the research covers.

    `origin=None` leaves the folder untracked, like a hand-copied skill.
    """
    skill_dir = pkg["skills_dir"] / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Use when testing curator research.\n"
        "---\n\n# Research topic\n",
        encoding="utf-8",
    )
    if origin is None:
        return
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, state, pinned, use_count) "
        "VALUES (?, ?, ?, 'active', ?, ?)",
        (name, int(time.time()), origin, pinned, use_count),
    )
    conn.commit()


def _complete_manifest_batch(pkg, *, pass_id: str | None = None) -> str:
    """Give one fake spawned Curator task a valid terminal report."""
    conn = pkg["db"].get_db()
    if pass_id is None:
        pass_id = conn.execute(
            "SELECT pass_id FROM curator_passes ORDER BY created_at DESC LIMIT 1"
        ).fetchone()["pass_id"]
    batch = conn.execute(
        "SELECT * FROM curator_batches WHERE pass_id=? ORDER BY batch_index LIMIT 1",
        (pass_id,),
    ).fetchone()
    report = pkg["reports_dir"] / batch["report_name"]
    report.parent.mkdir(parents=True, exist_ok=True)
    header, error = pkg["curator"].curator_report_audit_header(conn, pass_id, batch["report_name"])
    assert error is None
    report.write_text(header + "# report\n\nCURATOR_PASS_COMPLETE\n", encoding="utf-8")
    digest = pkg["curator"].curator_report_sha256(report.read_text())
    now = int(time.time())
    conn.execute(
        "INSERT OR REPLACE INTO tasks "
        "(id, pid, cwd, prompt, started_at, ended_at, return_code) "
        "VALUES (?, 0, '/tmp', 'curator', ?, ?, 0)",
        (batch["task_id"], now - 1, now),
    )
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            _FAKE_CID, pkg["curator"].CURATOR_REPORT_PROVENANCE_KIND,
            str(report.resolve()), f"pass_id={pass_id} sha256={digest}", now,
        ),
    )
    pkg["curator"]._record_batch_report_provenance(
        conn, pass_id=pass_id, report_name=batch["report_name"],
        digest=digest, complete=True, now=now,
    )
    conn.commit()
    return pass_id


def _finish_research(pkg, *, evidence: str = "evidence\nCURATOR_RESEARCH_COMPLETE",
                     write: bool = True) -> None:
    """Simulate every running researcher finishing (optionally with a valid
    handoff) without launching a real child CLI."""
    curator = pkg["curator"]
    conn = pkg["db"].get_db()
    now = int(time.time())
    for row in conn.execute(
        "SELECT b.pass_id, b.batch_index, b.research_task_id, p.expected_batches "
        "FROM curator_batches b JOIN curator_passes p USING(pass_id) "
        "WHERE b.research_state='running'"
    ).fetchall():
        authorization = curator.curator_research_authorization(
            conn, row["pass_id"], row["batch_index"], row["expected_batches"],
        )
        assert authorization is not None
        if write:
            target = pkg["reports_dir"] / authorization["research_name"]
            persisted = curator.curator_research_payload(authorization, evidence)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(persisted, encoding="utf-8")
            conn.execute(
                "INSERT INTO events (session_id, kind, target, summary, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    "test", curator.CURATOR_RESEARCH_PROVENANCE_KIND,
                    str(target.resolve()),
                    json.dumps(
                        {
                            "pass_id": row["pass_id"],
                            "batch_index": row["batch_index"],
                            "batch_total": row["expected_batches"],
                            "sha256": curator.curator_report_sha256(persisted),
                        },
                        sort_keys=True, separators=(",", ":"),
                    ),
                    now,
                ),
            )
        conn.execute(
            "INSERT OR REPLACE INTO tasks "
            "(id, pid, cwd, prompt, started_at, ended_at, return_code) "
            "VALUES (?, 0, '/tmp', 'research', ?, ?, 0)",
            (row["research_task_id"], now - 1, now),
        )
    conn.commit()


def _bind_curator_writer(
    pkg,
    pass_id,
    *,
    batch_index=0,
    batch_total=0,
    phase="evaluate",
    verify_batch=0,
    snapshot_dir=None,
):
    """Create the task-bound authority a real Curator launch records."""
    conn = pkg["db"].get_db()
    task_id = f"tk_curator_{pass_id}_{phase}_{batch_index or 'single'}_{verify_batch}"
    conn.execute(
        "UPDATE tasks SET ended_at=? WHERE spawned_cid=? AND ended_at IS NULL",
        (int(time.time()), _FAKE_CID),
    )
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, role, write_origin) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            task_id, 1, "parent", _FAKE_CID, str(pkg["reports_dir"]),
            "curator assignment", int(time.time()), "curator", "curator",
        ),
    )
    launch = pkg["curator"]._new_curator_launch(
        pass_id,
        snapshot_dir,
        batch_index,
        batch_total,
        phase=phase,
        verify_batch=verify_batch,
    )
    pkg["curator"]._record_curator_child_launch(
        conn, launch, task_id, _FAKE_CID,
    )
    conn.commit()


def _bind_curator_researcher(pkg, pass_id, *, batch_index, batch_total):
    """Create the task-bound authority for a web-only Curator child."""
    conn = pkg["db"].get_db()
    task_id = f"tk_curator_research_{batch_index}"
    conn.execute(
        "UPDATE tasks SET ended_at=? WHERE spawned_cid=? AND ended_at IS NULL",
        (int(time.time()), _FAKE_CID),
    )
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, role, write_origin) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            task_id, 1, "parent", _FAKE_CID, str(pkg["reports_dir"]),
            "curator research", int(time.time()), "curator_researcher",
            "curator_research",
        ),
    )
    launch = pkg["curator"]._new_curator_launch(
        pass_id,
        None,
        batch_index,
        batch_total,
        role="curator_researcher",
        write_origin="curator_research",
        phase="research",
    )
    pkg["curator"]._record_curator_child_launch(
        conn, launch, task_id, _FAKE_CID,
    )
    conn.commit()


@pytest.mark.parametrize("phase", ["evaluate", "verify"])
def test_authorized_curator_reads_preserve_consultation_telemetry(
    tmp_path, monkeypatch, phase,
):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="curator")
    _write_bulk_lessons(pkg["lessons_path"], 3)
    from threadkeeper._mcp import mcp

    conn = pkg["db"].get_db()
    items = list(pkg["lessons"].iter_lessons())
    for item in items[:2]:
        pkg["lessons"].ensure_lesson_usage(conn, item)
    conn.execute(
        "UPDATE lesson_usage SET use_count=3, last_used_at=123, "
        "view_count=2, last_viewed_at=122 WHERE slug=?", (items[1]["slug"],),
    )
    conn.commit()
    before = pkg["lessons"].lesson_usage_map(conn)
    ranking = pkg["lessons"].rank_stale_lessons(conn, now=1_900_000_000)
    for pass_id in ("audit-one", "audit-two"):
        snapshot = None
        if phase == "verify":
            snapshot = pkg["reports_dir"] / "snapshots" / pass_id
            snapshot.mkdir(parents=True)
        for batch_index, item in enumerate(items, 1):
            _bind_curator_writer(
                pkg, pass_id, batch_index=batch_index, batch_total=3,
                phase=phase, verify_batch=batch_index if snapshot else 0,
                snapshot_dir=snapshot,
            )
            for _ in range(2):
                assert "body " in mcp._tool_manager._tools["lesson_get"].fn(
                    slug=item["slug"],
                )
                mcp._tool_manager._tools["lesson_list"].fn(k=3)
            assert pkg["lessons"].lesson_usage_map(conn) == before
    assert pkg["lessons"].rank_stale_lessons(conn, now=1_900_000_000) == ranking


@pytest.mark.parametrize("invalid_authority", ["missing_launch", "ended", "other_child"])
def test_untrusted_curator_reads_still_record_consultations(
    tmp_path, monkeypatch, invalid_authority,
):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="curator")
    _write_bulk_lessons(pkg["lessons_path"], 1)
    from threadkeeper._mcp import mcp

    _bind_curator_writer(pkg, "audit-pass")
    conn = pkg["db"].get_db()
    if invalid_authority == "missing_launch":
        conn.execute(
            "DELETE FROM events WHERE kind=?",
            (pkg["curator"].CURATOR_CHILD_LAUNCH_KIND,),
        )
    elif invalid_authority == "ended":
        conn.execute("UPDATE tasks SET ended_at=?", (int(time.time()),))
    else:
        conn.execute("UPDATE tasks SET spawned_cid='another-child'")
    conn.commit()
    assert "body " in mcp._tool_manager._tools["lesson_get"].fn(slug="bulk-lesson-0000")
    row = conn.execute("SELECT use_count, last_used_at FROM lesson_usage").fetchone()
    assert row["use_count"] == 1
    assert row["last_used_at"] is not None


def test_curator_continuation_reads_remain_telemetry_neutral(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="curator")
    _write_bulk_lessons(pkg["lessons_path"], 1)
    from threadkeeper._mcp import mcp

    _bind_curator_writer(pkg, "continued-pass")
    conn = pkg["db"].get_db()
    task = conn.execute("SELECT id FROM tasks WHERE ended_at IS NULL").fetchone()
    launch = pkg["curator"]._curator_launch_for_continuation(conn, task["id"])
    assert launch is not None
    conn.execute("UPDATE tasks SET ended_at=?", (int(time.time()),))
    retry_cid = "bbbb1111-2222-3333-4444-555566667777"
    conn.execute(
        "INSERT INTO tasks (id, pid, spawned_cid, cwd, prompt, started_at, "
        "role, write_origin) VALUES ('tk_retry', 1, ?, '/tmp', 'curator', ?, "
        "'curator', 'curator')", (retry_cid, int(time.time())),
    )
    pkg["curator"]._record_curator_child_launch(conn, launch, "tk_retry", retry_cid)
    conn.commit()
    monkeypatch.setenv("THREADKEEPER_FORCE_CID", retry_cid)

    assert "body " in mcp._tool_manager._tools["lesson_get"].fn(slug="bulk-lesson-0000")
    assert pkg["lessons"].lesson_usage_map(conn) == {}


# ──────────────────────────────────────────────────────────────────────
# Pure functions
# ──────────────────────────────────────────────────────────────────────

def test_cursor_initial_is_zero(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    assert pkg["curator"]._last_curator_ts(conn) == 0


def test_cursor_reads_latest_event(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    pkg["curator"]._record_curator_pass(conn, 12345, "below_threshold")
    pkg["curator"]._record_curator_pass(conn, 67890, "spawned task=t1")
    assert pkg["curator"]._last_curator_ts(conn) == 67890


def test_collect_inventory_empty(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    dump, n_lessons, n_skills = pkg["curator"]._collect_inventory(conn)
    assert n_lessons == 0
    assert n_skills == 0
    assert "LESSONS (n=0)" in dump
    assert "SKILLS (n=0)" in dump
    assert "(none)" in dump


def test_collect_inventory_counts_lessons_and_skills(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(pkg["lessons"], "WRITE_ORIGIN", "shadow_review")
    pkg["lessons"].append_lesson(
        title="reset wifi proxy before WDA start",
        body="Always read networksetup; if 127.0.0.1, reset.",
        source="shadow",
    )
    monkeypatch.setattr(pkg["lessons"], "WRITE_ORIGIN", "foreground")
    pkg["lessons"].append_lesson(
        title="testID drift detection",
        body="Before chasing logic, check fixture testIDs.",
        source="T123",
    )
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, last_used_at, "
        " use_count, foreground_use_count, view_count, pinned, state) "
        "VALUES (?, ?, 'foreground', ?, 5, 4, 3, 1, 'active')",
        ("pinned-skill", now - 86400, now - 3600),
    )
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, last_used_at, "
        " use_count, foreground_use_count, view_count, state) "
        "VALUES (?, ?, 'background_review', ?, 2, 1, 6, 'active')",
        ("auto-created-skill", now - 172800, now - 7200),
    )
    conn.commit()

    dump, n_lessons, n_skills = pkg["curator"]._collect_inventory(conn)
    assert n_lessons == 2
    assert n_skills == 1
    # foreground-origin lesson is PROTECTED
    assert "testid-drift-detection [PROTECTED]" in dump
    # shadow-origin lesson is NOT protected
    assert "reset-wifi-proxy-before-wda-start [PROTECTED]" not in dump
    # pinned skill is a standing keep decision: no batch reviews it
    assert "pinned-skill" not in dump
    # background_review skill (not pinned) is NOT protected
    assert "SKILL auto-created-skill [PROTECTED]" not in dump
    assert "SKILL auto-created-skill" in dump
    assert "fg_uses=1 uses=2 views=6 maintenance_patches=0" in dump
    assert "STALE LESSONS (dry-run decay ranking)" in dump


def test_dense_lesson_cluster_crosses_promotion_threshold(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title in (
        "curator snapshot protects lesson rollback",
        "curator snapshot keeps lesson evidence",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="snapshot journal procedure", source="shadow",
        )

    conn = pkg["db"].get_db()
    candidates = pkg["curator"]._detect_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )
    assert candidates == []

    pkg["lessons"].append_lesson(
        title="curator snapshot restores lesson recovery",
        body="snapshot journal procedure",
        source="shadow",
    )
    candidates = pkg["curator"]._detect_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.topic_terms == ("curator", "snapshot")
    assert candidate.decision == "PROMOTE_TO_SKILL"
    assert candidate.protected_slugs == ()
    assert candidate.lesson_slugs == (
        "curator-snapshot-keeps-lesson-evidence",
        "curator-snapshot-protects-lesson-rollback",
        "curator-snapshot-restores-lesson-recovery",
    )


def test_protected_dense_cluster_is_still_a_promotion_candidate(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    for title in (
        "curator snapshot protects lesson rollback",
        "curator snapshot keeps lesson evidence",
        "curator snapshot restores lesson recovery",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="snapshot journal procedure", source="T123",
        )

    conn = pkg["db"].get_db()
    candidates = pkg["curator"]._detect_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )
    assert len(candidates) == 1
    assert candidates[0].decision == "PROMOTE_TO_SKILL"
    assert candidates[0].protected_slugs == candidates[0].lesson_slugs


def test_promotion_ignores_generic_title_joiners(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title in (
        "and not one relay",
        "and not one queue",
        "and not one cache",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="separate concrete mechanism", source="shadow",
        )

    conn = pkg["db"].get_db()
    detection = pkg["curator"]._analyze_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )

    assert detection.candidates == ()
    assert dict(detection.rejected_by_reason) == {
        "no_meaningful_title_pair": 1,
    }


def test_promotion_rejects_high_document_frequency_title_term(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title in (
        "deployment rollout admits signed artifacts",
        "deployment rollout restores failed artifacts",
        "deployment rollout records release state",
        "deployment cache isolates workers",
        "deployment quota protects runners",
        "render trace samples requests",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="release journal checkpoint", source="shadow",
        )

    conn = pkg["db"].get_db()
    detection = pkg["curator"]._analyze_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )

    assert detection.candidates == ()
    assert dict(detection.rejected_by_reason) == {
        "high_document_frequency_term": 1,
    }


def test_promotion_requires_shared_body_mechanism(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title, body in (
        ("socket transport rotates certificates", "certificate handshake cipher"),
        ("socket transport serializes writes", "sqlite transaction journal"),
        ("socket transport limits workers", "cgroup runtime quota"),
    ):
        pkg["lessons"].append_lesson(title=title, body=body, source="shadow")

    conn = pkg["db"].get_db()
    detection = pkg["curator"]._analyze_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )

    assert detection.candidates == ()
    assert dict(detection.rejected_by_reason) == {"low_body_cohesion": 1}


def test_promotion_keeps_one_maximal_cohesive_cluster(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title in (
        "alpha beta gamma first",
        "alpha beta gamma second",
        "alpha beta gamma third",
        "alpha beta delta fourth",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="ledger protocol checkpoint", source="shadow",
        )

    conn = pkg["db"].get_db()
    candidates = pkg["curator"]._detect_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )

    assert len(candidates) == 1
    assert candidates[0].topic_terms == ("alpha", "beta")
    assert len(candidates[0].lesson_slugs) == 4
    assert candidates[0].cohesion_terms == ("checkpoint", "ledger", "protocol")


def test_promotion_detector_does_not_require_embeddings(tmp_path, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_NO_EMBEDDINGS", "1")
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title in (
        "lockfile resolver records manifest",
        "lockfile resolver restores checksum",
        "lockfile resolver validates policy",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="manifest checksum ledger", source="shadow",
        )

    conn = pkg["db"].get_db()
    candidates = pkg["curator"]._detect_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )

    assert len(candidates) == 1
    assert candidates[0].topic_terms == ("lockfile", "resolver")


def test_curator_status_reports_promotion_rejections(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title, body in (
        ("socket transport rotates certificates", "certificate handshake cipher"),
        ("socket transport serializes writes", "sqlite transaction journal"),
        ("socket transport limits workers", "cgroup runtime quota"),
    ):
        pkg["lessons"].append_lesson(title=title, body=body, source="shadow")

    from threadkeeper._mcp import mcp
    status = mcp._tool_manager._tools["curator_review_status"].fn()

    assert "promotion_candidates emitted=0 rejected=1" in status
    assert "rejected_by_reason=low_body_cohesion:1" in status


def test_collect_inventory_protects_legacy_lessons_and_skips_unknown_skills(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    pkg["lessons_path"].write_text(
        "# thread-keeper lessons\n\n"
        "<!-- LESSON:BEGIN slug=legacy-empty ts=123 source= -->\n"
        "## legacy-empty\n\n"
        "old body\n"
        "<!-- LESSON:END slug=legacy-empty -->\n",
        encoding="utf-8",
    )
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, state) "
        "VALUES ('unknown-skill', ?, '', 'active')",
        (now,),
    )
    conn.commit()

    dump, n_lessons, n_skills = pkg["curator"]._collect_inventory(conn)

    assert n_lessons == 1
    assert n_skills == 0
    assert "legacy-empty [PROTECTED]" in dump
    assert "unknown-skill" not in dump


def test_collect_inventory_preview_truncates_large_store(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    _write_bulk_lessons(pkg["lessons_path"], 1500)
    conn = pkg["db"].get_db()

    dump, n_lessons, n_skills = pkg["curator"]._collect_inventory(conn)

    assert n_lessons == 1500
    assert n_skills == 0
    assert "INVENTORY TRUNCATED" in dump
    assert "omitted_lessons=" in dump
    assert "live curator pass reviews complete bounded batches" in dump


def test_curator_reuses_merge_verdicts_and_wikilink_adjacency(
    tmp_path, monkeypatch,
):
    """A later pass receives durable keep-both context without body reads."""
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(
        title="general-prevention",
        body="The broad guard points to [[specific-recovery]].",
        source="shadow",
    )
    pkg["lessons"].append_lesson(
        title="specific-recovery",
        body="The repair path points to [[general-prevention]].",
        source="shadow",
    )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return f"spawn task_id=curator-{len(captured)} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    assert "curator-1" in pkg["curator"].run_curator_pass(force=True)

    from threadkeeper._mcp import mcp
    verdict = mcp._tool_manager._tools["curator_merge_verdict"].fn
    out = verdict(
        "specific-recovery",
        "general-prevention",
        "prevention/recovery",
    )
    assert out == (
        "ok merge_verdict=general-prevention,specific-recovery "
        "decision=keep_both"
    )

    # The running pass keeps its frozen batches; the verdict reaches the next
    # pass, which starts once this one is endorsed.
    _complete_manifest_batch(pkg)
    assert pkg["curator"].run_curator_pass(force=True).startswith("endorsed")
    assert "curator-2" in pkg["curator"].run_curator_pass(force=True)
    prompt = captured[-1]["prompt"]
    assert "general-prevention" in prompt
    assert "specific-recovery" in prompt
    assert "links=[specific-recovery]" in prompt
    assert "links=[general-prevention]" in prompt
    assert "## PRIOR MERGE VERDICTS (n=1)" in prompt
    assert "decision=keep_both reason=prevention/recovery" in prompt

    conn = pkg["db"].get_db()
    row = conn.execute(
        "SELECT left_slug, right_slug, decision, reason "
        "FROM curator_merge_verdicts"
    ).fetchone()
    assert tuple(row) == (
        "general-prevention", "specific-recovery", "keep_both",
        "prevention/recovery",
    )


# ──────────────────────────────────────────────────────────────────────
# run_curator_pass — dispatch logic
# ──────────────────────────────────────────────────────────────────────

def test_run_curator_pass_disabled_without_force(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)  # interval=0 → disabled
    assert pkg["curator"].run_curator_pass() == "disabled"


def test_run_curator_pass_below_threshold(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="3")
    pkg["lessons"].append_lesson(
        title="only one lesson", body="not enough", source="shadow"
    )
    out = pkg["curator"].run_curator_pass(force=True)
    assert out.startswith("below_threshold")
    conn = pkg["db"].get_db()
    n = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='curator_pass'"
    ).fetchone()[0]
    assert n == 1  # cursor advanced


def test_run_curator_pass_empty_inventory_is_below_threshold(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="3")

    out = pkg["curator"].run_curator_pass(force=True)

    assert out == "below_threshold lessons=0"


def _assert_inventory_failure_telemetry(pkg, out, source):
    assert out.startswith(f"inventory_error source={source} error=")
    conn = pkg["db"].get_db()
    summary = conn.execute(
        "SELECT summary FROM events WHERE kind='curator_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()["summary"]
    assert summary == out
    assert "inventory_sha256=" not in summary
    assert conn.execute(
        "SELECT 1 FROM events WHERE kind='curator_pass' "
        "AND summary LIKE 'report_authorized%'"
    ).fetchone() is None
    assert not pkg["reports_dir"].exists()


def test_run_curator_pass_fails_closed_when_lessons_cannot_be_read(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    previous_fingerprint = "a" * 64
    # Endorsement is manifest-backed: seed a completed, endorsed prior pass.
    seed = pkg["db"].get_db()
    seed.execute(
        "INSERT INTO curator_passes (pass_id, inventory_fingerprint, "
        "expected_batches, mode, audit_manifest_path, created_at, updated_at, "
        "completed_at, endorsed_at) VALUES "
        "('prior', ?, 1, 'destructive', '/dev/null', 1, 1, 1, 1)",
        (previous_fingerprint,),
    )
    seed.commit()
    captured: list[dict] = []
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(
        pkg["lessons"], "iter_lessons",
        lambda: (_ for _ in ()).throw(OSError("lesson file unreadable")),
    )
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl", lambda **kwargs: captured.append(kwargs),
    )

    out = pkg["curator"].run_curator_pass(force=True)

    _assert_inventory_failure_telemetry(pkg, out, "lessons")
    assert captured == []
    assert pkg["curator"]._last_inventory_fingerprint(
        pkg["db"].get_db()
    )[0] == previous_fingerprint


def test_run_curator_pass_fails_closed_when_skill_audit_fails(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    captured: list[dict] = []
    import threadkeeper.tools.spawn as spawn_mod

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("skill audit unavailable")

    monkeypatch.setattr(pkg["curator"], "build_skill_audit", fail_audit)
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl", lambda **kwargs: captured.append(kwargs),
    )

    out = pkg["curator"].run_curator_pass(force=True)

    _assert_inventory_failure_telemetry(pkg, out, "skill_files")
    assert captured == []

    from threadkeeper._mcp import mcp
    status = mcp._tool_manager._tools["curator_review_status"].fn()
    assert "current_inventory_sha256=(unavailable)" in status
    assert "inventory_error source=skill_files error=RuntimeError" in status


def test_run_curator_pass_fails_closed_when_concepts_cannot_be_read(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    conn = pkg["db"].get_db()
    captured: list[dict] = []
    import threadkeeper.tools.spawn as spawn_mod

    class ConceptReadFailure:
        def __init__(self, wrapped):
            self._wrapped = wrapped

        def execute(self, sql, *args, **kwargs):
            if "FROM concepts" in sql:
                raise RuntimeError("concept query unavailable")
            return self._wrapped.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

    monkeypatch.setattr(
        pkg["curator"], "get_db", lambda: ConceptReadFailure(conn),
    )
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl", lambda **kwargs: captured.append(kwargs),
    )

    out = pkg["curator"].run_curator_pass(force=True)

    _assert_inventory_failure_telemetry(pkg, out, "concepts")
    assert captured == []


def test_run_curator_pass_spawns_when_threshold_met(tmp_path, monkeypatch):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", max_concurrent="999",
    )
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        launch = kwargs["_curator_launch"]
        assert launch.pass_id
        assert launch.snapshot_dir is not None
        snap = launch.snapshot_dir
        assert snap.is_dir()
        assert (snap / "lessons.md").is_file()
        manifest = json.loads((snap / "manifest.json").read_text())
        assert manifest["pass_id"] == launch.pass_id
        assert manifest["lessons"]["count"] == 2
        captured.append(kwargs)
        return "spawn task_id=fake-curator-task pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    out = pkg["curator"].run_curator_pass(force=True)
    assert "fake-curator-task" in out
    assert len(captured) == 1
    kw = captured[0]
    assert kw["slim"] is True
    assert kw["visible"] is False
    assert kw["role"] == "curator"
    assert kw["write_origin"] == "curator"
    # Prompt contains the rubric + the inventory
    assert "KEEP" in kw["prompt"]
    assert "PATCH" in kw["prompt"]
    assert "CONSOLIDATE" in kw["prompt"]
    assert "PRUNE" in kw["prompt"]
    assert "STALE LESSONS DRY-RUN" in kw["prompt"]
    assert "do NOT propose a removal solely" in kw["prompt"]
    assert "<!-- VERIFY_PROPOSALS:BEGIN -->" in kw["prompt"]
    assert "HUMAN_REVIEW" not in kw["prompt"]
    assert "EVOLVE_CANDIDATE" in kw["prompt"]
    assert "evolve_format" in kw["prompt"]
    assert "lesson-one" in kw["prompt"]
    assert "lesson-two" in kw["prompt"]
    # Scoped toolset — the destructive evaluator edits in place
    # (lesson_append / lesson_patch / skill_manage) but removes nothing: every
    # removal is a proposal for the verifier. Never shell or spawn.
    allowed = kw["extra_allowed_tools"]
    assert "lesson_list" in allowed
    assert "lesson_get" in allowed
    assert "lesson_append" in allowed
    assert "lesson_patch" in allowed
    assert "lesson_remove" not in allowed
    assert "skill_manage" in allowed
    assert "evolve_format" in allowed
    assert "Read" in allowed
    assert "curator_report_write" in allowed
    assert "curator_merge_verdict" in allowed
    assert "Write" not in allowed
    # #289: the mutating evaluator never holds web tools; research runs in
    # a separate read-only child.
    assert "WebSearch" not in allowed
    assert "WebFetch" not in allowed
    assert "skill_validate" in allowed
    assert "curator_restore" in allowed
    assert "Bash" not in allowed
    # REPORTS_DIR was created so the child has a place to write
    assert pkg["reports_dir"].is_dir()
    manifests = [
        path for path in pkg["reports_dir"].glob("AUDIT-*.json")
        if not path.name.startswith("AUDIT-SLICE-")
    ]
    assert len(manifests) == 1
    assert json.loads(manifests[0].read_text())["schema_version"] == 3
    slices = list(pkg["reports_dir"].glob("AUDIT-SLICE-*.json"))
    assert len(slices) == 1
    assert f"AUDIT_MANIFEST_SLICE_PATH = {slices[0]}" in kw["prompt"]
    assert str(manifests[0]) not in kw["prompt"]
    assert kw["_curator_launch"].pass_id not in kw["prompt"]
    assert "THREADKEEPER_CURATOR_PASS_ID" not in os.environ
    assert "THREADKEEPER_CURATOR_SNAPSHOT_DIR" not in os.environ
    assert "THREADKEEPER_CURATOR_PHASE" not in os.environ


def test_curator_batch_audit_slices_keep_only_assigned_skill_evidence(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", max_concurrent="999",
    )
    for title in ("first lesson", "second lesson"):
        pkg["lessons"].append_lesson(title=title, body="body", source="shadow")
    for name, body in {
        "alpha-skill": "# Shared body\n\nSame duplicate procedure.\n",
        "beta-skill": "# Shared body\n\nSame duplicate procedure.\n",
        "gamma-skill": "# Gamma\n\n[Missing support](missing.md)\n",
    }.items():
        _add_skill(pkg, name)
        (pkg["skills_dir"] / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Test {name}.\n---\n\n{body}",
            encoding="utf-8",
        )

    import threadkeeper.tools.spawn as spawn_mod

    launches = []
    monkeypatch.setattr(pkg["curator"], "CURATOR_BATCH_MAX_ENTRIES", 3)
    monkeypatch.setattr(
        spawn_mod,
        "_spawn_impl",
        lambda **kwargs: launches.append(kwargs) or "ok task=tk_slice pid=0",
    )

    pkg["curator"].run_curator_pass(force=True)

    conn = pkg["db"].get_db()
    pass_row = conn.execute("SELECT * FROM curator_passes").fetchone()
    rows = conn.execute(
        "SELECT * FROM curator_batches ORDER BY batch_index"
    ).fetchall()
    assert len(rows) == len(launches) == 2
    canonical = json.loads(Path(pass_row["audit_manifest_path"]).read_text())
    slices = [json.loads(Path(row["audit_slice_path"]).read_text()) for row in rows]
    by_names = {tuple(item["assigned_skill_names"]): item for item in slices}

    alpha_slice = by_names[("alpha-skill",)]
    assert [record["name"] for record in alpha_slice["skills"]] == ["alpha-skill"]
    assert alpha_slice["canonical_manifest"]["sha256"] == pass_row[
        "audit_manifest_sha256"
    ]
    assert alpha_slice["exact_duplicate_groups"] == [{
        "normalized_body_sha256": next(
            group["normalized_body_sha256"]
            for group in canonical["exact_duplicate_groups"]
            if group["skills"] == ["alpha-skill", "beta-skill"]
        ),
        "skills": ["alpha-skill", "beta-skill"],
    }]
    gamma_slice = by_names[("beta-skill", "gamma-skill")]
    gamma = next(
        record for record in gamma_slice["skills"]
        if record["name"] == "gamma-skill"
    )
    assert "dangling_relative_link:missing.md" in gamma["findings"]
    assert gamma["source_path"]
    assert gamma["validators"]
    assert gamma["mirrors"]
    assert all(
        record["name"] in item["assigned_skill_names"]
        for item in slices for record in item["skills"]
    )


def test_curator_reuses_verified_audit_slice_and_rejects_tampering(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _add_skill(pkg, "stable-slice-skill")
    _recording_spawn(monkeypatch)

    pkg["curator"].run_curator_pass(force=True)

    conn = pkg["db"].get_db()
    pass_row = conn.execute("SELECT * FROM curator_passes").fetchone()
    batch_row = conn.execute("SELECT * FROM curator_batches").fetchone()
    slice_path = Path(batch_row["audit_slice_path"])
    original = slice_path.read_text()
    first = pkg["curator"]._evaluate_spec(
        conn, pass_row, batch_row, "evaluate", 1,
    )
    second = pkg["curator"]._evaluate_spec(
        conn, pass_row, batch_row, "evaluate", 1,
    )
    assert first.prompt == second.prompt
    assert slice_path.read_text() == original

    altered_batch = dict(batch_row)
    altered_batch["batch_text"] = batch_row["batch_text"].replace(
        "AUDIT_MANIFEST_SCHEMA_VERSION = 3", "AUDIT_MANIFEST_SCHEMA_VERSION = 2",
    )
    assert pkg["curator"]._evaluate_spec(
        conn, pass_row, altered_batch, "evaluate", 1,
    ) == "audit_batch_manifest_binding_mismatch"

    slice_path.write_text("{}\n", encoding="utf-8")
    assert pkg["curator"]._evaluate_spec(
        conn, pass_row, batch_row, "evaluate", 1,
    ) == "audit_slice_sha256_mismatch"


def test_worker_audit_input_scales_with_assigned_skill_records():
    from threadkeeper.skill_audit import build_batch_skill_audit_slice

    records = [
        {
            "name": f"skill-{index:03d}",
            "source_path": f"/skills/skill-{index:03d}/SKILL.md",
            "source_kind": "managed",
            "validators": {"threadkeeper": "PASS"},
            "mirrors": [{"root": "~/skills", "status": "canonical"}],
            "findings": [],
            "detail": "x" * 500,
        }
        for index in range(60)
    ]
    manifest = {
        "schema_version": 1,
        "skills": records,
        "exact_duplicate_groups": [],
        "semantic_candidates": [],
    }
    batches = [records[index:index + 6] for index in range(0, len(records), 6)]
    slices = [
        build_batch_skill_audit_slice(
            manifest,
            pass_id="pass",
            batch_index=index,
            batch_total=len(batches),
            inventory_fingerprint="f" * 64,
            canonical_manifest_sha256="a" * 64,
            assigned_skill_names=[record["name"] for record in batch],
        )
        for index, batch in enumerate(batches, start=1)
    ]
    canonical_size = len(json.dumps(manifest))
    worker_input_size = sum(len(json.dumps(item)) for item in slices)

    assert sum(len(item["skills"]) for item in slices) == len(records)
    assert worker_input_size < canonical_size * len(slices) // 2


def test_lesson_changes_during_a_pass_are_in_prompt_and_final_report(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)
    pkg["curator"].run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    pass_row = conn.execute("SELECT * FROM curator_passes").fetchone()
    batch = conn.execute("SELECT * FROM curator_batches").fetchone()
    frozen_raw = Path(pass_row["audit_manifest_path"]).read_text()
    manifest = json.loads(frozen_raw)
    assert len(manifest["lesson_audit"]["lessons"]) == 2
    assert f"AUDIT_MANIFEST_SHA256 = {pass_row['audit_manifest_sha256']}" in batch["batch_text"]
    original = pkg["lessons_path"].read_text()
    pkg["lessons_path"].write_text(original.replace("body one", "updated body one"))
    spec = pkg["curator"]._evaluate_spec(conn, pass_row, batch, "evaluate", 1)
    assert '"lesson_revision_changes":[{"current_revision":' in spec.prompt
    assert '"slug":"lesson-one"' in spec.prompt
    assert "mark those lessons DEFER" in spec.prompt

    from threadkeeper.tools import curator as tool_mod
    from threadkeeper._mcp import mcp
    from threadkeeper.curator_audit import REPORT_AUDIT_PREFIX
    monkeypatch.setattr(tool_mod, "WRITE_ORIGIN", "curator")
    monkeypatch.setattr(tool_mod, "SPAWNED_CHILD", True)
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", pass_row["pass_id"])
    _bind_curator_writer(pkg, pass_row["pass_id"])
    write = mcp._tool_manager._tools["curator_report_write"].fn
    assert write(content="Changed lesson: DEFER\nCURATOR_PASS_COMPLETE").startswith("ok path=")
    report = (pkg["reports_dir"] / batch["report_name"]).read_text()
    receipt = json.loads(report.splitlines()[0][len(REPORT_AUDIT_PREFIX):-4])
    assert receipt["schema_version"] == 3
    assert receipt["sha256"] == pass_row["audit_manifest_sha256"]
    assert [change["slug"] for change in receipt["lesson_revision_changes"]] == ["lesson-one"]
    assert pkg["curator"]._provenanced_report(
        conn, pass_row["pass_id"], batch["report_name"], "CURATOR_PASS_COMPLETE",
    ) is not None
    assert Path(pass_row["audit_manifest_path"]).read_text() == frozen_raw


@pytest.mark.parametrize("state", ["running", "complete"])
def test_changed_audit_file_blocks_report_write_and_completion(tmp_path, monkeypatch, state):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)
    pkg["curator"].run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    pass_id = _complete_manifest_batch(pkg)
    pass_row = conn.execute("SELECT * FROM curator_passes").fetchone()
    batch = conn.execute("SELECT * FROM curator_batches").fetchone()
    conn.execute("UPDATE curator_batches SET state=?", (state,))
    conn.commit()
    Path(pass_row["audit_manifest_path"]).write_text("{}\n")
    header, error = pkg["curator"].curator_report_audit_header(conn, pass_id, batch["report_name"])
    assert header == ""
    assert error == "canonical_manifest_mismatch"
    from threadkeeper import evolve_applier
    report = pkg["reports_dir"] / batch["report_name"]
    assert not evolve_applier._curator_report_provenanced(conn, report, report.read_text())
    assert not pkg["curator"]._refresh_pass_completion(conn, pass_id, int(time.time()))
    assert conn.execute("SELECT endorsed_at FROM curator_passes").fetchone()[0] is None


def test_report_provenance_requires_the_frozen_lesson_revision_receipt(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)
    pkg["curator"].run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    pass_id = _complete_manifest_batch(pkg)
    batch = conn.execute("SELECT * FROM curator_batches").fetchone()
    report = pkg["reports_dir"] / batch["report_name"]
    content = report.read_text().replace('"schema_version":3', '"schema_version":2', 1)
    report.write_text(content)
    digest = pkg["curator"].curator_report_sha256(content)
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) VALUES (?, ?, ?, ?, ?)",
        (_FAKE_CID, pkg["curator"].CURATOR_REPORT_PROVENANCE_KIND, str(report.resolve()),
         f"pass_id={pass_id} sha256={digest}", int(time.time())),
    )
    conn.commit()
    assert pkg["curator"]._provenanced_report(
        conn, pass_id, batch["report_name"], "CURATOR_PASS_COMPLETE",
    ) is None


def test_web_research_receives_only_public_brief_and_narrow_tools(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2", web_research="1")
    private_body = (
        "TOP_SECRET_ALPHA /Users/alice/private-project token=not-for-web"
    )
    pkg["lessons"].append_lesson(
        title="local deployment lesson", body=private_body, source="shadow",
    )
    pkg["lessons"].append_lesson(
        title="another local lesson", body="also private", source="shadow",
    )
    _add_skill(pkg)

    import threadkeeper.tools.spawn as spawn_mod

    captured: list[dict] = []
    monkeypatch.setattr(
        spawn_mod,
        "_spawn_impl",
        lambda **kwargs: captured.append(kwargs) or "spawn task_id=fake pid=0",
    )

    pkg["curator"].run_curator_pass(force=True)

    assert len(captured) == 1
    researcher = captured[0]
    assert researcher["role"] == "curator_researcher"
    assert private_body not in researcher["prompt"]
    assert str(tmp_path) not in researcher["prompt"]
    assert "AUDIT_MANIFEST_PATH" not in researcher["prompt"]
    assert researcher["extra_allowed_tools"] == "WebSearch,WebFetch"
    assert researcher["base_allowed_tools"] == (
        "mcp__thread-keeper__curator_research_write"
    )
    assert "Read" not in researcher["base_allowed_tools"]
    assert "lesson_get" not in researcher["base_allowed_tools"]
    assert "expand_concept" not in researcher["base_allowed_tools"]

    conn = pkg["db"].get_db()
    event_text = "\n".join(
        f"{row['target'] or ''} {row['summary'] or ''}"
        for row in conn.execute("SELECT target, summary FROM events").fetchall()
    )
    assert private_body not in event_text


def test_returned_spawn_error_does_not_advance_curator_cursor(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="1")
    pkg["lessons"].append_lesson(
        title="one lesson", body="enough to spawn", source="shadow"
    )
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl", lambda **kw: "ERR spawn_reservation_failed=busy",
    )
    conn = pkg["db"].get_db()
    before = pkg["curator"]._last_curator_ts(conn)

    out = pkg["curator"].run_curator_pass(force=True)

    assert out.startswith("spawn_error batch=1/1: spawn_reservation_failed=busy")
    assert pkg["curator"]._last_curator_ts(conn) == before

def test_run_curator_pass_hands_dense_cluster_to_skill_promotion(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path,
        monkeypatch,
        min_lessons="3",
        write_origin="shadow_review",
    )
    for title in (
        "curator snapshot protects lesson rollback",
        "curator snapshot keeps lesson evidence",
        "curator snapshot restores lesson recovery",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="snapshot journal procedure", source="shadow",
        )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=fake-promotion-curator pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    out = pkg["curator"].run_curator_pass(force=True)
    assert "fake-promotion-curator" in out
    assert len(captured) == 1
    prompt = captured[0]["prompt"]
    assert "LESSON CLUSTER PROMOTION CANDIDATES (n=1)" in prompt
    assert "PROMOTE_TO_SKILL: topic=curator snapshot lesson_count=3" in prompt
    assert "Write one PROMOTE proposal" in prompt
    assert "## Retired lessons" in prompt
    assert "only then\n     removes the retired lessons" in prompt


def test_run_curator_pass_batches_large_inventory_without_oversize_prompt(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", max_concurrent="999",
    )
    _write_bulk_lessons(pkg["lessons_path"], 1500)

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return f"ok task=tk_batch_{len(captured)} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    out = pkg["curator"].run_curator_pass(force=True)

    assert out.startswith("dispatch pass_id="), out
    assert f"launched={len(captured)}" in out
    assert len(captured) > 1
    seen: list[str] = []
    for idx, kw in enumerate(captured, start=1):
        prompt = kw["prompt"]
        assert f"CURATOR BATCH {idx}/{len(captured)}" in prompt
        assert (
            len(prompt.encode("utf-8"))
            <= spawn_mod.CLAUDE_PROMPT_ARGV_MAX_BYTES
        )
        seen.extend(re.findall(r"- LESSON (bulk-lesson-\d{4})", prompt))

    assert len(seen) == 1500
    assert len(set(seen)) == 1500

    conn = pkg["db"].get_db()
    row = conn.execute(
        "SELECT summary FROM events WHERE kind='curator_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert "entries=1500" in row["summary"]
    assert f"batches={len(captured)}" in row["summary"]
    assert "batch_entries=" in row["summary"]


def test_skill_batches_include_source_and_support_file_sizes(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    for name in ("audit-one", "audit-two", "audit-three"):
        _add_skill(pkg, name)
        root = pkg["skills_dir"] / name
        with (root / "SKILL.md").open("a") as source:
            source.write("read " * 6_000)
        (root / "reference.md").write_text("evidence " * 8_000)

    batches, _, count, _ = pkg["curator"]._collect_inventory_batches(pkg["db"].get_db())

    assert count == 3
    assert [batch.skill_count for batch in batches] == [1, 1, 1]
    assert {name for batch in batches for name in batch.skill_names} == {
        "audit-one", "audit-two", "audit-three",
    }


@pytest.mark.parametrize(("manage_foreground", "expected"), [
    (False, ["managed-skill", "used-foreground-skill"]),
    (True, ["managed-skill", "unused-foreground-skill", "used-foreground-skill"]),
])
def test_pinned_and_unused_protected_skills_stay_out_of_review_batches(
    tmp_path, monkeypatch, manage_foreground, expected,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    import threadkeeper.skill_audit as skill_audit
    monkeypatch.setattr(
        skill_audit, "CURATOR_MANAGE_FOREGROUND_SKILLS", manage_foreground,
    )
    _add_skill(pkg, "managed-skill")
    _add_skill(pkg, "unused-foreground-skill", origin="foreground")
    _add_skill(pkg, "used-foreground-skill", origin="foreground", use_count=2)
    _add_skill(pkg, "pinned-skill", pinned=1, use_count=5)
    _add_skill(pkg, "untracked-skill", origin=None)

    batches, _, count, _ = pkg["curator"]._collect_inventory_batches(pkg["db"].get_db())

    reviewed = sorted(name for batch in batches for name in batch.skill_names)
    assert reviewed == expected
    assert count == len(expected)


def test_oversized_skill_is_isolated_without_dropping_inventory():
    from threadkeeper.curator import _InventoryEntry, _chunk_inventory_entries

    entries = [
        _InventoryEntry("skill", "large", "large", review_bytes=1_000_000),
        _InventoryEntry("skill", "small-one", "small", review_bytes=100),
        _InventoryEntry("skill", "small-two", "small", review_bytes=100),
    ]

    batches = _chunk_inventory_entries(entries)

    assert [[entry.key for entry in batch] for batch in batches] == [
        ["large"], ["small-one", "small-two"],
    ]


@pytest.mark.parametrize(("body_chars", "expected_entries"), [
    (240, [1, 3]), (60_000, [1, 2, 1]),
])
def test_lesson_clusters_budget_the_full_referenced_bodies(
    tmp_path, monkeypatch, body_chars, expected_entries,
):
    from types import SimpleNamespace

    pkg = _bootstrap(tmp_path, monkeypatch)
    _write_bulk_lessons(pkg["lessons_path"], 3)
    content = pkg["lessons_path"].read_text().replace("x" * 240, "x" * body_chars)
    pkg["lessons_path"].write_text(content)
    curator = pkg["curator"]
    monkeypatch.setattr(curator, "CURATOR_BATCH_MAX_ENTRIES", 3)
    candidate = curator._LessonPromotionCandidate(
        topic_terms=("bulk", "topic"),
        lesson_slugs=tuple(f"bulk-lesson-{index:04d}" for index in range(3)),
        protected_slugs=(), cohesion_terms=("mechanism", "review"),
    )
    monkeypatch.setattr(
        curator, "_analyze_lesson_promotion_candidates",
        lambda *_: SimpleNamespace(candidates=[candidate]),
    )

    batches, count, _, _ = curator._collect_inventory_batches(pkg["db"].get_db())

    assert count == 3
    assert [batch.entry_count for batch in batches] == expected_entries
    assert [batch.lesson_count for batch in batches] == [0, *expected_entries[1:]]


@pytest.mark.parametrize("marker", ["CURATOR_PASS_COMPLETE", "CURATOR_VERIFY_COMPLETE"])
@pytest.mark.parametrize(("template", "expected"), [
    ("# Results\n{marker}\n\n", True),
    ("{marker}", True),
    ("INCOMPLETE: continue before issuing {marker}.\n", False),
    ("# Plan\n{marker}\nStill incomplete.\n", False),
    ("`{marker}`\n", False),
])
def test_report_completion_requires_a_final_literal_line(marker, template, expected):
    from threadkeeper.curator import report_has_completion_footer

    assert report_has_completion_footer(template.format(marker=marker), marker) is expected


def test_partial_report_with_marker_in_prose_cannot_complete_a_batch(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)
    pkg["curator"].run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    batch = conn.execute("SELECT * FROM curator_batches").fetchone()
    from threadkeeper.tools import curator as tool_mod
    from threadkeeper._mcp import mcp

    monkeypatch.setattr(tool_mod, "WRITE_ORIGIN", "curator")
    monkeypatch.setattr(tool_mod, "SPAWNED_CHILD", True)
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", batch["pass_id"])
    _bind_curator_writer(pkg, batch["pass_id"])
    result = mcp._tool_manager._tools["curator_report_write"].fn(
        content="AUDIT_INCOMPLETE: continue before issuing CURATOR_PASS_COMPLETE.",
    )

    assert result.startswith("ok path=")
    assert conn.execute("SELECT provenance_sha256 FROM curator_batches").fetchone()[0] is None
    assert pkg["curator"]._provenanced_report(
        conn, batch["pass_id"], batch["report_name"], "CURATOR_PASS_COMPLETE",
    ) is None


_RAM_REFUSAL = (
    "ERR budget_exceeded: running_subagents=4000MB + new_child=500MB = "
    "4500MB > limit=4096MB. Wait for a child to finish, raise "
    "THREADKEEPER_SPAWN_BUDGET_MB, or use task_kill()."
)


def _batch_spawner(monkeypatch, refuse):
    """Fake spawn() that refuses a batch attempt when refuse(index, attempt)
    returns an error string; records every attempt and every launch."""
    import threadkeeper.tools.spawn as spawn_mod

    attempts: list[int] = []
    launched: list[int] = []

    def fake_spawn(**kwargs):
        launch = kwargs["_curator_launch"]
        idx = launch.batch_index or 1
        attempts.append(idx)
        assert launch.pass_id
        error = refuse(idx, attempts.count(idx))
        if error:
            return error
        launched.append(idx)
        return f"ok task=tk_batch_{idx} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    return attempts, launched


def test_memory_refusal_keeps_batch_pending_without_using_an_attempt(
    tmp_path, monkeypatch,
):
    # A burst of launches is refused while unmeasured children still book the
    # slim estimate. That is back-pressure, not a failure: the batch waits for
    # the next poll with its attempts intact instead of being dropped.
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2", max_concurrent="2")
    _write_bulk_lessons(pkg["lessons_path"], 1500)
    attempts, launched = _batch_spawner(
        monkeypatch,
        lambda idx, attempt: _RAM_REFUSAL if idx == 2 and attempt == 1 else "",
    )

    out = pkg["curator"].run_curator_pass(force=True, scheduled=True)

    assert out.startswith("dispatch pass_id="), out
    assert "waiting_for_memory=1" in out
    assert "spawn_error" not in out
    conn = pkg["db"].get_db()
    second = conn.execute(
        "SELECT state, dispatch_count FROM curator_batches WHERE batch_index=2"
    ).fetchone()
    assert (second["state"], second["dispatch_count"]) == ("pending", 0)

    out = pkg["curator"].run_curator_pass(force=True, scheduled=True)
    assert out.startswith("dispatch pass_id="), out
    assert attempts == [1, 2, 2]
    assert launched == [1, 2]
    assert "THREADKEEPER_CURATOR_PASS_ID" not in os.environ


def test_spend_cap_refusal_alerts_without_using_an_attempt(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _write_bulk_lessons(pkg["lessons_path"], 1500)
    _batch_spawner(
        monkeypatch,
        lambda idx, attempt: "ERR token_budget_exceeded: tokens_24h=9 >= limit=5.",
    )

    out = pkg["curator"].run_curator_pass(force=True)

    assert out.startswith("spawn_error batch=1/"), out
    assert "token_budget_exceeded" in out
    conn = pkg["db"].get_db()
    first = conn.execute(
        "SELECT state, dispatch_count FROM curator_batches WHERE batch_index=1"
    ).fetchone()
    assert (first["state"], first["dispatch_count"]) == ("pending", 0)


def test_missing_required_tool_keeps_batch_pending_without_attempt(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="1")
    pkg["lessons"].append_lesson(title="one", body="body", source="shadow")
    _batch_spawner(monkeypatch, lambda idx, attempt: "ERR required_tools_missing catalog=curator_report_write")
    out = pkg["curator"].run_curator_pass(force=True)
    assert "required_tools_missing catalog=curator_report_write" in out
    conn = pkg["db"].get_db()
    row = conn.execute("SELECT state, dispatch_count FROM curator_batches").fetchone()
    assert (row["state"], row["dispatch_count"]) == ("pending", 0)


def test_batch_that_keeps_failing_abandons_the_pass(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    attempts, _ = _batch_spawner(
        monkeypatch,
        lambda idx, attempt: "ERR spawn_failed cli=codex reason=binary_not_found",
    )
    curator = pkg["curator"]

    outs = [curator.run_curator_pass(force=True) for _ in range(4)]

    assert all(o.startswith("spawn_error batch=1/1") for o in outs[:3]), outs
    assert outs[3].startswith("spawn_failed pass_id="), outs[3]
    assert len(attempts) == curator.CURATOR_BATCH_MAX_ATTEMPTS
    conn = pkg["db"].get_db()
    row = conn.execute(
        "SELECT abandoned_at, abandon_reason FROM curator_passes"
    ).fetchone()
    assert row["abandoned_at"] is not None
    assert row["abandon_reason"] == "batch_attempts_exhausted"
    assert curator._active_pass(conn, int(time.time())) is None


def test_inventory_change_resumes_the_frozen_pass(tmp_path, monkeypatch):
    # The live inventory changes several times a day. A pass must keep
    # reviewing the batches it froze instead of forking a new pass (and a new
    # snapshot) every time the fingerprint moves, which starved late batches.
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _write_bulk_lessons(pkg["lessons_path"], 1500)
    attempts, launched = _batch_spawner(monkeypatch, lambda idx, attempt: "")
    curator = pkg["curator"]

    first = curator.run_curator_pass(force=True, scheduled=True)
    assert first.startswith("dispatch pass_id="), first
    conn = pkg["db"].get_db()
    pass_id = conn.execute("SELECT pass_id FROM curator_passes").fetchone()[0]
    frozen = conn.execute(
        "SELECT batch_text FROM curator_batches WHERE batch_index=2"
    ).fetchone()[0]
    assert "CURATOR BATCH 2/" in frozen

    pkg["lessons"].append_lesson(title="late arrival", body="b", source="shadow")
    monkeypatch.setattr(
        curator, "_current_inventory_fingerprint",
        lambda conn: (_ for _ in ()).throw(
            AssertionError("resume must not re-read the inventory")
        ),
    )
    _complete_manifest_batch(pkg, pass_id=pass_id)
    second = curator.run_curator_pass(force=True, scheduled=True)

    assert second.startswith(f"dispatch pass_id={pass_id}"), second
    assert conn.execute("SELECT COUNT(*) FROM curator_passes").fetchone()[0] == 1
    assert launched == [1, 2]


def test_expired_pass_is_abandoned_and_a_fresh_pass_starts(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    _batch_spawner(monkeypatch, lambda idx, attempt: "")
    curator = pkg["curator"]
    assert curator.run_curator_pass(force=True).startswith("dispatch pass_id=")
    conn = pkg["db"].get_db()
    old = int(time.time()) - curator._pass_max_age_s() - 60
    conn.execute("UPDATE curator_passes SET created_at=?", (old,))
    conn.execute("UPDATE curator_batches SET state='pending', task_id=NULL")
    conn.commit()

    out = curator.run_curator_pass(force=True)

    assert out.startswith("dispatch pass_id="), out
    rows = conn.execute(
        "SELECT abandon_reason FROM curator_passes ORDER BY created_at"
    ).fetchall()
    assert [r["abandon_reason"] for r in rows] == ["expired", None]


def test_run_curator_pass_recent_high_water_is_not_due(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600", min_lessons="2")
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )
    conn = pkg["db"].get_db()
    last = 2_000_000
    pkg["curator"]._record_curator_pass(conn, last, "spawned previous")
    monkeypatch.setattr(pkg["curator"].time, "time", lambda: last + 10)

    import threadkeeper.tools.spawn as spawn_mod

    def fail_spawn(**kwargs):  # pragma: no cover - should not be called
        raise AssertionError("spawn should not run before interval elapses")

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fail_spawn)

    assert pkg["curator"].run_curator_pass() == "not_due"
    rows = conn.execute(
        "SELECT target, summary FROM events WHERE kind='curator_pass' "
        "ORDER BY id ASC"
    ).fetchall()
    assert rows[-1]["summary"] == "not_due"
    assert rows[-1]["target"] == str(last)


def test_run_curator_pass_stale_high_water_spawns(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600", min_lessons="2")
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )
    conn = pkg["db"].get_db()
    now = 2_000_000
    pkg["curator"]._record_curator_pass(
        conn, now - 3601, "spawned previous"
    )
    monkeypatch.setattr(pkg["curator"].time, "time", lambda: now)

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=fake-curator-stale pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    out = pkg["curator"].run_curator_pass()
    assert "fake-curator-stale" in out
    assert len(captured) == 1


def test_run_curator_pass_force_bypasses_recent_high_water(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600", min_lessons="2")
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )
    conn = pkg["db"].get_db()
    now = 2_000_000
    pkg["curator"]._record_curator_pass(
        conn, now - 10, "spawned previous"
    )
    monkeypatch.setattr(pkg["curator"].time, "time", lambda: now)

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=fake-curator-forced pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    out = pkg["curator"].run_curator_pass(force=True)
    assert "fake-curator-forced" in out
    assert len(captured) == 1


def test_run_curator_pass_advisory_writes_no_snapshot(tmp_path, monkeypatch):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", destructive="0",
        max_destructive="0",
    )
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        launch = kwargs["_curator_launch"]
        assert launch.pass_id
        assert launch.snapshot_dir is None
        captured.append(kwargs)
        return "spawn task_id=fake-curator-task pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    out = pkg["curator"].run_curator_pass(force=True)
    assert "fake-curator-task" in out
    assert len(captured) == 1
    assert not (pkg["reports_dir"] / "snapshots").exists()
    allowed = captured[0]["extra_allowed_tools"]
    assert "lesson_remove" not in allowed
    assert "skill_manage" not in allowed


def test_curator_delete_cap_is_shared_across_lesson_and_skill_deletes(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, write_origin="curator", max_destructive="2",
    )
    for name in ("first lesson", "second lesson"):
        pkg["lessons"].append_lesson(
            title=name, body="loop-authored and eligible for curation", source="shadow",
        )

    from threadkeeper._mcp import mcp
    from threadkeeper.curator_snapshots import (
        CAP_EVENT,
        PASS_ID_ENV,
        PHASE_ENV,
        SNAPSHOT_DIR_ENV,
        VERIFY_BATCH_ENV,
        VERIFY_PHASE,
        write_verify_scope,
    )

    remove = mcp._tool_manager._tools["lesson_remove"].fn
    manage = mcp._tool_manager._tools["skill_manage"].fn
    snapshot = tmp_path / "cap-snapshot"
    write_verify_scope(
        snapshot, 1, "cap-pass", "PROPOSAL 1: first-lesson second-lesson cap-target",
    )
    monkeypatch.setenv(PASS_ID_ENV, "cap-pass")
    monkeypatch.setenv(SNAPSHOT_DIR_ENV, str(snapshot))
    monkeypatch.setenv(PHASE_ENV, VERIFY_PHASE)
    monkeypatch.setenv(VERIFY_BATCH_ENV, "1")
    assert manage(
        action="create",
        name="cap-target",
        description="A skill used to verify curator deletion admission.",
        content="# Cap target\n\nThis is safe test content.",
    ).startswith("ok")

    assert remove(slug="first-lesson") == "ok removed=first-lesson"
    assert manage(action="delete", name="cap-target") == "ok"
    blocked = remove(slug="second-lesson")

    assert blocked.startswith("ERR curator_destructive_cap_exceeded"), blocked
    assert "limit=2" in blocked
    assert (pkg["skills_dir"] / "cap-target").exists() is False
    assert "second-lesson" in pkg["lessons_path"].read_text()
    conn = pkg["db"].get_db()
    rows = conn.execute(
        "SELECT summary FROM events WHERE kind=? AND target='cap-pass' "
        "ORDER BY id",
        (CAP_EVENT,),
    ).fetchall()
    assert ["outcome=admitted" in r["summary"] for r in rows] == [True, True, False]
    assert "outcome=refused" in rows[-1]["summary"]


def test_foreground_deletes_bypass_curator_delete_cap(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, max_destructive="0")
    pkg["lessons"].append_lesson(
        title="foreground deletion", body="human-owned content", source="user",
    )
    from threadkeeper._mcp import mcp
    from threadkeeper.curator_snapshots import CAP_EVENT

    remove = mcp._tool_manager._tools["lesson_remove"].fn
    manage = mcp._tool_manager._tools["skill_manage"].fn
    assert manage(
        action="create",
        name="foreground-cap-bypass",
        description="A skill used to verify foreground deletion behavior.",
        content="# Foreground\n\nThis is safe test content.",
    ).startswith("ok")

    assert remove(slug="foreground-deletion", force=True).startswith("ok")
    assert manage(action="delete", name="foreground-cap-bypass", force=True) == "ok"
    conn = pkg["db"].get_db()
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind=?", (CAP_EVENT,)
    ).fetchone()[0] == 0


def test_curator_snapshot_retention_is_bounded(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, retention="2")
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    from threadkeeper.curator_snapshots import create_curator_snapshot

    conn = pkg["db"].get_db()
    for pass_id in ("20260101T000000", "20260102T000000", "20260103T000000"):
        create_curator_snapshot(pass_id, conn=conn, retention=2)

    root = pkg["reports_dir"] / "snapshots"
    assert not (root / "20260101T000000").exists()
    assert (root / "20260102T000000").is_dir()
    assert (root / "20260103T000000").is_dir()


def test_curator_restore_recovers_pruned_lesson_body(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="curator")
    pkg["lessons"].append_lesson(
        title="restore target lesson",
        body="recover this durable body",
        summary="recover me",
        source="shadow",
    )
    from threadkeeper.curator_snapshots import create_curator_snapshot

    conn = pkg["db"].get_db()
    pass_id = "20260101T000000"
    snap = create_curator_snapshot(pass_id, conn=conn, retention=10)
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", pass_id)
    monkeypatch.setenv("THREADKEEPER_CURATOR_SNAPSHOT_DIR", str(snap))
    monkeypatch.setenv("THREADKEEPER_CURATOR_PHASE", "verify")
    monkeypatch.setenv("THREADKEEPER_CURATOR_VERIFY_BATCH", "1")
    from threadkeeper.curator_snapshots import write_verify_scope

    write_verify_scope(snap, 1, pass_id, "PROPOSAL 1: restore-target-lesson")

    from threadkeeper._mcp import mcp

    remove = mcp._tool_manager._tools["lesson_remove"].fn
    restore = mcp._tool_manager._tools["curator_restore"].fn
    get = mcp._tool_manager._tools["lesson_get"].fn

    out = remove(slug="restore-target-lesson")
    assert out.startswith("ok removed="), out
    assert "ERR not_found" in get(slug="restore-target-lesson")
    tombstone = snap / "tombstones" / "lesson" / "lesson_pruned" / (
        "restore-target-lesson.md"
    )
    assert tombstone.is_file()
    assert "recover this durable body" in tombstone.read_text()

    out = restore(pass_id=pass_id, lesson_slug="restore-target-lesson")
    assert out.startswith("ok restored_lesson="), out
    assert "recover this durable body" in get(slug="restore-target-lesson")


def test_run_curator_pass_skips_unchanged_inventory_only_after_completion(
    tmp_path, monkeypatch,
):
    """Dispatch alone cannot endorse a stable inventory."""
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return f"spawn task_id=fake-curator-{len(captured)} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    first = pkg["curator"].run_curator_pass(force=True)
    second = pkg["curator"].run_curator_pass(force=True)

    assert "fake-curator-1" in first
    assert second.startswith("curator_pending")
    assert len(captured) == 1

    _complete_manifest_batch(pkg)
    third = pkg["curator"].run_curator_pass(force=True)
    fourth = pkg["curator"].run_curator_pass(force=True)
    assert third.startswith("endorsed pass_id=")
    assert fourth.startswith("unchanged_inventory")

    conn = pkg["db"].get_db()
    rows = conn.execute(
        "SELECT summary FROM events WHERE kind='curator_pass' "
        "ORDER BY id ASC"
    ).fetchall()
    assert "endorsed pass_id=" in rows[-2]["summary"]
    assert "unchanged_inventory inventory_sha256=" in rows[-1]["summary"]

    pkg["lessons"].append_lesson(
        title="lesson three", body="body three", source="shadow"
    )
    fifth = pkg["curator"].run_curator_pass(force=True)
    assert "fake-curator-2" in fifth
    assert len(captured) == 2


def test_curator_child_failure_is_durable_and_retries_that_batch(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")

    import threadkeeper.tools.spawn as spawn_mod
    calls: list[dict] = []

    def fake_spawn(**kwargs):
        calls.append(kwargs)
        return f"ok task=tk_retry_{len(calls)} pid=1"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    assert "tk_retry_1" in pkg["curator"].run_curator_pass(force=True)

    conn = pkg["db"].get_db()
    batch = conn.execute("SELECT * FROM curator_batches").fetchone()
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at, ended_at, return_code) "
        "VALUES (?, 1, '/tmp', 'curator', ?, ?, 1)",
        (batch["task_id"], now - 1, now),
    )
    conn.commit()
    assert not pkg["curator"]._refresh_pass_completion(
        conn, batch["pass_id"], now,
    )
    failed = conn.execute("SELECT * FROM curator_batches").fetchone()
    assert failed["state"] == "failed"
    assert failed["failure_reason"] == "child_exit=1"

    assert "tk_retry_2" in pkg["curator"].run_curator_pass(force=True)
    retried = conn.execute("SELECT * FROM curator_batches").fetchone()
    assert retried["dispatch_count"] == 2
    assert retried["state"] == "running"


def test_curator_budget_refusal_keeps_successful_batch_and_retries_missing_one(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", max_concurrent="2",
    )
    lesson_count = pkg["curator"].CURATOR_BATCH_MAX_ENTRIES + 1
    _write_bulk_lessons(pkg["lessons_path"], lesson_count)
    import threadkeeper.tools.spawn as spawn_mod
    calls: list[dict] = []

    def first_wave(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return "ok task=tk_first_batch pid=1"
        return "ERR spawn_budget_exceeded"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", first_wave)
    out = pkg["curator"].run_curator_pass(force=True)
    assert out.startswith("dispatch pass_id="), out
    assert "waiting_for_memory=1" in out
    conn = pkg["db"].get_db()
    rows = conn.execute(
        "SELECT batch_index, state, dispatch_count FROM curator_batches "
        "ORDER BY batch_index"
    ).fetchall()
    assert [(row["state"], row["dispatch_count"]) for row in rows] == [
        ("running", 1), ("pending", 0),
    ]
    _complete_manifest_batch(pkg)

    def retry_only_missing(**kwargs):
        calls.append(kwargs)
        return "ok task=tk_second_batch pid=1"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", retry_only_missing)
    assert "tk_second_batch" in pkg["curator"].run_curator_pass(force=True)
    assert "CURATOR BATCH 2/2" in calls[-1]["prompt"]
    rows = conn.execute(
        "SELECT batch_index, state, dispatch_count FROM curator_batches "
        "ORDER BY batch_index"
    ).fetchall()
    assert [(row["state"], row["dispatch_count"]) for row in rows] == [
        ("complete", 1), ("running", 1),
    ]
    from threadkeeper._mcp import mcp

    status = mcp._tool_manager._tools["curator_review_status"].fn()
    assert "expected=2 running=1 failed=0 complete=1 unapplied=1" in status


def test_scheduled_curator_skips_unchanged_inventory_after_interval(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, interval="3600", min_lessons="2",
    )
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return f"spawn task_id=scheduled-{len(captured)} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    first = pkg["curator"].run_curator_pass(force=True)
    _complete_manifest_batch(pkg)
    assert pkg["curator"].run_curator_pass(force=True).startswith("endorsed")
    with closing(pkg["db"].get_db()) as conn:
        conn.execute("INSERT INTO lesson_usage (slug, created_at, use_count, view_count) "
                     "VALUES ('one', 1, 5, 6)")
        conn.commit()
        _add_concept(conn, "Cother", "unrelated concept")
    monkeypatch.setattr(pkg["curator"], "CURATOR_WEB_RESEARCH", True)
    first_ts = int(time.time())
    monkeypatch.setattr(pkg["curator"].time, "time", lambda: first_ts + 4000)

    second = pkg["curator"].run_curator_pass(scheduled=True)

    assert "scheduled-1" in first
    assert second.startswith("unchanged_inventory")
    assert len(captured) == 1
    with closing(pkg["db"].get_db()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM curator_passes").fetchone()[0] == 1
    assert pkg["curator"].run_curator_pass(scheduled=True) == "not_due"


def _endorse_only_batch(pkg, pass_id):
    _complete_manifest_batch(pkg, pass_id=pass_id)
    assert pkg["curator"].run_curator_pass(force=True).startswith("endorsed")


def _scheduled_batch(pkg):
    result = pkg["curator"].run_curator_pass(force=True, scheduled=True)
    assert result.startswith("dispatch pass_id="), result
    pass_id = result.split()[1].split("=")[1]
    with closing(pkg["db"].get_db()) as conn:
        rows = conn.execute(
            "SELECT * FROM curator_batches WHERE pass_id=?", (pass_id,),
        ).fetchall()
    assert len(rows) == 1
    return rows[0]


def test_schedule_only_assigns_changes_and_keeps_a_full_baseline(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _write_bulk_lessons(pkg["lessons_path"], 3)
    _add_skill(pkg, "unchanged")
    _add_skill(pkg, "edited")
    _task_id_spawn(monkeypatch)
    first = _scheduled_batch(pkg)
    _endorse_only_batch(pkg, first["pass_id"])

    path = pkg["lessons_path"]
    path.write_text(path.read_text().replace("summary 1", "revised summary"))
    pkg["lessons"].append_lesson(title="New procedure", body="New instructions", source="shadow")
    (pkg["skills_dir"] / "edited" / "SKILL.md").write_text("# Changed instructions")
    _add_skill(pkg, "new-skill")
    second = _scheduled_batch(pkg)
    audit = json.loads(Path(second["audit_slice_path"]).read_text())
    assert audit["assigned_skill_names"] == ["edited", "new-skill"]
    assert audit["assigned_lesson_slugs"] == ["bulk-lesson-0001", "new-procedure"]
    assert "bulk-lesson-0000" not in second["batch_text"]
    assert "bulk-lesson-0002" not in second["batch_text"]

    path.write_text(path.read_text().replace("summary 2", "changed during the pass"))
    _endorse_only_batch(pkg, second["pass_id"])
    third = _scheduled_batch(pkg)
    assert pkg["curator"].batch_lesson_slugs(third["batch_text"]) == ["bulk-lesson-0002"]
    assert json.loads(third["audit_slice_skill_names"]) == []
    _endorse_only_batch(pkg, third["pass_id"])
    assert pkg["curator"].run_curator_pass(force=True, scheduled=True).startswith(
        "unchanged_inventory"
    )


def test_schedule_detects_support_file_edits_and_first_eligible_use(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    _add_skill(pkg, "has-guide")
    _add_skill(pkg, "never-used", origin="foreground")
    guide = pkg["skills_dir"] / "has-guide" / "guide.md"
    guide.write_text("before")
    _task_id_spawn(monkeypatch)
    first = _scheduled_batch(pkg)
    assert json.loads(first["audit_slice_skill_names"]) == ["has-guide"]
    _endorse_only_batch(pkg, first["pass_id"])
    with closing(pkg["db"].get_db()) as conn:
        conn.execute("UPDATE skill_usage SET use_count=1, view_count=3 WHERE name='has-guide'")
        conn.commit()
    assert pkg["curator"].run_curator_pass(force=True, scheduled=True).startswith(
        "unchanged_inventory"
    )
    guide.write_text("edited")
    second = _scheduled_batch(pkg)
    assert json.loads(second["audit_slice_skill_names"]) == ["has-guide"]
    _endorse_only_batch(pkg, second["pass_id"])
    with closing(pkg["db"].get_db()) as conn:
        conn.execute("UPDATE skill_usage SET foreground_use_count=1 WHERE name='never-used'")
        conn.commit()
    assert json.loads(_scheduled_batch(pkg)["audit_slice_skill_names"]) == ["never-used"]


def test_schedule_upgrades_prior_audit_without_reviewing_all_skills(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    _add_skill(pkg, "unchanged")
    _add_skill(pkg, "has-guide")
    guide = pkg["skills_dir"] / "has-guide" / "guide.md"
    guide.write_text("before")
    os.utime(guide, (1, 1))
    _task_id_spawn(monkeypatch)
    first = _scheduled_batch(pkg)
    _endorse_only_batch(pkg, first["pass_id"])
    with closing(pkg["db"].get_db()) as conn:
        row = conn.execute("SELECT audit_manifest_path FROM curator_passes").fetchone()
        path = Path(row["audit_manifest_path"])
        audit = json.loads(path.read_text())
        for record in audit["skills"]:
            del record["tree_sha256"]
        path.write_text(json.dumps(audit))
        digest = pkg["curator"].curator_report_sha256(path.read_text())
        conn.execute("UPDATE curator_passes SET audit_manifest_sha256=?", (digest,))
        conn.commit()
    assert pkg["curator"].run_curator_pass(force=True, scheduled=True).startswith(
        "unchanged_inventory"
    )
    guide.write_text("edited")
    assert json.loads(_scheduled_batch(pkg)["audit_slice_skill_names"]) == ["has-guide"]


def test_schedule_stops_before_spending_when_prior_audit_is_damaged(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    _add_skill(pkg, "existing")
    launches = _task_id_spawn(monkeypatch)
    first = _scheduled_batch(pkg)
    _endorse_only_batch(pkg, first["pass_id"])
    with closing(pkg["db"].get_db()) as conn:
        path = conn.execute("SELECT audit_manifest_path FROM curator_passes").fetchone()[0]
    Path(path).write_text("{}")
    _add_skill(pkg, "new-skill")
    result = pkg["curator"].run_curator_pass(force=True, scheduled=True)
    assert result == "inventory_error source=previous_audit error=ValueError"
    assert len(launches) == 1


def test_schedule_retries_abandoned_changes_from_last_success(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    _add_skill(pkg, "existing")
    _task_id_spawn(monkeypatch)
    first = _scheduled_batch(pkg)
    _endorse_only_batch(pkg, first["pass_id"])
    _add_skill(pkg, "new-skill")
    second = _scheduled_batch(pkg)
    with closing(pkg["db"].get_db()) as conn:
        pkg["curator"]._abandon_pass(conn, second["pass_id"], "expired", int(time.time()))
    retry = _scheduled_batch(pkg)
    assert retry["pass_id"] != second["pass_id"]
    assert json.loads(retry["audit_slice_skill_names"]) == ["new-skill"]


def test_schedule_does_not_assume_incomplete_tree_is_unchanged(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    import threadkeeper.skill_audit as skill_audit

    _add_skill(pkg, "unstable")
    launches = _task_id_spawn(monkeypatch)
    first = _scheduled_batch(pkg)
    _endorse_only_batch(pkg, first["pass_id"])
    monkeypatch.setattr(skill_audit, "_tree_hash", lambda root: None)
    result = pkg["curator"].run_curator_pass(force=True, scheduled=True)
    assert result == "inventory_error source=skill_files error=ValueError"
    assert len(launches) == 1


def _write_audit_skill(root: Path, name: str, body: str, description: str = "test"):
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return path


def test_skill_validator_is_exhaustive_and_semantic(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    primary = pkg["skills_dir"]
    mirror = tmp_path / "codex-skills"
    first = _write_audit_skill(
        primary, "first-skill",
        "# Workflow\nInspect release metadata, validate the package, then publish.",
    )
    second = _write_audit_skill(
        primary, "second-skill",
        "# Workflow\nInspect release metadata, validate the package, then publish.",
    )
    broken = _write_audit_skill(
        primary, "bad_name", "Read [missing](references/missing.md).",
        description="Use <tool> safely",
    )
    shutil.copytree(first.parent, mirror / "first-skill")
    shutil.copytree(second.parent, mirror / "second-skill")
    shutil.copytree(broken.parent, mirror / "bad_name")
    (mirror / "second-skill" / "SKILL.md").write_text("drift", encoding="utf-8")

    conn = pkg["db"].get_db()
    now = int(time.time())
    for name, state in (
        ("first-skill", "active"),
        ("second-skill", "archived"),
        ("bad_name", "stale"),
    ):
        conn.execute(
            "INSERT INTO skill_usage "
            "(name, created_at, created_by_origin, state) VALUES (?, ?, ?, ?)",
            (name, now, "background_review", state),
        )
    conn.commit()

    import threadkeeper.tools.skills as skill_tools
    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [primary, mirror])
    from threadkeeper.skill_audit import build_skill_audit, format_skill_checklist

    audit = build_skill_audit(conn, include_archived=True)
    by_name = {record["name"]: record for record in audit["skills"]}

    assert list(sorted(by_name)) == ["bad_name", "first-skill", "second-skill"]
    assert audit["summary"]["total"] == 3
    assert audit["summary"]["archived"] == 1
    assert audit["exact_duplicate_groups"][0]["skills"] == [
        "first-skill", "second-skill",
    ]
    assert by_name["bad_name"]["validators"]["threadkeeper"] == "PASS"
    assert by_name["bad_name"]["validators"]["codex"].startswith("FAIL:")
    assert "dangling_relative_link:references/missing.md" in by_name["bad_name"]["findings"]
    assert "mirror_drift" in by_name["second-skill"]["findings"]
    checklist = format_skill_checklist(audit)
    assert "1. SKILL bad_name" in checklist
    assert "2. SKILL first-skill" in checklist
    assert "3. SKILL second-skill" in checklist


def test_skill_audit_reports_only_safe_inline_resources_and_substantial_repeats(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    primary = pkg["skills_dir"]
    skill_dir = primary / "resource-audit"
    (skill_dir / "references").mkdir(parents=True)
    (skill_dir / "references" / "present.md").write_text(
        "available", encoding="utf-8",
    )
    repeated = (
        "Keep each release checklist explicit about the owner, verification "
        "command, expected result, rollback path, and the evidence retained "
        "after deployment so later operators can reproduce the decision "
        "without rediscovering undocumented local assumptions."
    )
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: resource-audit\n"
        "description: \"Use `references/frontmatter-missing.md` only in this test.\"\n"
        "---\n\n"
        "# Heading `references/heading-missing.md`\n\n"
        "Read [missing Markdown reference](references/missing-link.md).\n\n"
        "Read `references/missing-inline.md` and `references/present.md`.\n\n"
        "`assets/example.png` is illustrative and not shipped with the skill.\n\n"
        "Inspect `src/main.ts` from the target application repository root.\n\n"
        "`assets/mixed.png` is illustrative and not shipped with the skill.\n\n"
        "Read `assets/mixed.png` as a bundled input.\n\n"
        "Inspect `src/mixed.ts` from the target application repository root.\n\n"
        "Read [the bundled input](src/mixed.ts).\n\n"
        "Create an evaluation file `evals/evals.json` in the skill being authored.\n\n"
        "Create `evals/mixed.json` in the target skill.\n\n"
        "Read `evals/mixed.json` before starting.\n\n"
        "Create a new skill. Read `references/unrelated.md`.\n\n"
        "Create `evals/linked.json` in the target skill.\n\n"
        "Read [the required input](evals/linked.json).\n\n"
        "[URL](https://example.test/missing.md) [absolute](/private/missing.md) "
        "`https://example.test/missing.md` `/private/missing.md` "
        "[outside](../outside.md) `../outside.md` `python scripts/check.py`, "
        "`value.method`, and `value/method` stay unreported.\n\n"
        "```sh\n"
        "cat references/fenced-missing.md\n"
        "```\n\n"
        "Short repeated boilerplate.\n\n"
        "Short repeated boilerplate.\n\n"
        f"{repeated}\n\n"
        f"{repeated.upper()}\n\n"
        f"{repeated.replace('release checklist', 'release   checklist')}\n",
        encoding="utf-8",
    )
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, state) VALUES (?, ?, ?, ?)",
        ("resource-audit", int(time.time()), "background_review", "active"),
    )
    conn.commit()

    import threadkeeper.tools.skills as skill_tools
    from threadkeeper.skill_audit import build_skill_audit

    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [primary])
    record = build_skill_audit(conn)["skills"][0]

    assert "dangling_relative_link:references/missing-link.md" in record["findings"]
    assert "dangling_inline_resource:references/missing-inline.md" in record["findings"]
    assert "dangling_inline_resource:assets/mixed.png" in record["findings"]
    assert "dangling_relative_link:src/mixed.ts" in record["findings"]
    assert "dangling_inline_resource:evals/mixed.json" in record["findings"]
    assert "dangling_inline_resource:references/unrelated.md" in record["findings"]
    assert "dangling_relative_link:evals/linked.json" in record["findings"]
    assert not any("evals/evals.json" in finding for finding in record["findings"])
    assert not any(str(tmp_path) in finding for finding in record["findings"])
    assert any(
        finding.startswith("repeated_normalized_paragraph:occurrences=3:")
        for finding in record["findings"]
    )
    assert not any(
        item in finding
        for finding in record["findings"]
        for item in (
            "frontmatter-missing", "heading-missing", "fenced-missing",
            "present.md", "example.test", "/private", "scripts/check.py",
            "value.method", "value/method", "outside.md",
            "assets/example.png", "src/main.ts", str(tmp_path),
            "illustrative and not shipped",
        )
    )

    from threadkeeper.tools.curator import skill_validate

    payload = json.loads(skill_validate(name="resource-audit"))
    assert payload["skill"]["findings"] == record["findings"]


def test_non_bundled_resource_classification_is_local_and_explicit(tmp_path):
    from threadkeeper.skill_audit import _relative_resource_findings

    (tmp_path / "references").mkdir()
    (tmp_path / "references" / "present.md").write_text("ok", encoding="utf-8")
    body = "\n".join((
        "The asset `assets/example.png` is an illustrative example and is not bundled with the skill.",
        "Read `src/main.ts` relative to the application project root.",
        "Read `references/present.md` and `references/missing.md`.",
        "`assets/ambiguous.png` is illustrative.",
        "Do not inspect `src/negative.ts` from the target application repository root.",
        "Inspect `src/conditional.ts` from the target application repository root if present.",
        "`assets/mixed.png` is illustrative and not shipped with the skill. Read `assets/other.png`.",
        "Read [example](assets/link.png).",
    ))
    assert _relative_resource_findings(tmp_path, body) == [
        "dangling_inline_resource:assets/ambiguous.png",
        "dangling_inline_resource:assets/mixed.png",
        "dangling_inline_resource:assets/other.png",
        "dangling_inline_resource:references/missing.md",
        "dangling_inline_resource:src/conditional.ts",
        "dangling_inline_resource:src/negative.ts",
        "dangling_relative_link:assets/link.png",
    ]


def test_generated_output_detection_requires_a_local_explicit_instruction(tmp_path):
    from threadkeeper.skill_audit import _relative_resource_findings

    body = "\n".join((
        "1. Generate `evals/generated.json` inside the new skill.",
        "Write the file `evals/written.json` under your target skill!",
        "Create `evals/no-destination.json`.",
        "Do not create `evals/negative.json` in the target skill.",
        "Create a report in the target skill and read `evals/input.json`.",
        "Create `evals/conditional.json` in the target skill if it already exists.",
        "Create `../outside.json` in the target skill.",
        "```",
        "Create `evals/fenced.json` in the target skill.",
        "```",
    ))
    assert _relative_resource_findings(tmp_path, body) == [
        "dangling_inline_resource:evals/conditional.json",
        "dangling_inline_resource:evals/input.json",
        "dangling_inline_resource:evals/negative.json",
        "dangling_inline_resource:evals/no-destination.json",
    ]


def test_curator_prune_rubric_keeps_patched_unconsulted_skill_eligible(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    _write_audit_skill(
        pkg["skills_dir"], "patched-background-skill", "# Rule\nDo the test.",
    )
    now = int(time.time())
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, last_patched_at, patch_count, "
        "foreground_use_count, state) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "patched-background-skill", now - 30 * 86400,
            "background_review", now, 4, 0, "active",
        ),
    )
    conn.commit()

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=patched-background-skill pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    pkg["curator"].run_curator_pass(force=True)

    prompt = captured[0]["prompt"]
    assert "origin=background_review AND fg_uses=0" in prompt
    assert "they are not foreground consultation" in prompt
    assert "SKILL patched-background-skill" in prompt
    assert "fg_uses=0" in prompt
    assert "maintenance_patches=4" in prompt
    assert "created=30d_ago" in prompt
    assert "patches=0" not in prompt


def test_skill_validate_tool_returns_post_change_contract(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    primary = pkg["skills_dir"]
    _write_audit_skill(primary, "cross-cli-skill", "# Steps\nDo the work.")
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, state) VALUES (?, ?, ?, ?)",
        ("cross-cli-skill", int(time.time()), "curator", "active"),
    )
    conn.commit()
    import threadkeeper.tools.skills as skill_tools
    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [primary])
    from threadkeeper._mcp import mcp

    result = mcp._tool_manager._tools["skill_validate"].fn(
        name="cross-cli-skill",
    )
    payload = json.loads(result)

    assert payload["skill"]["name"] == "cross-cli-skill"
    assert payload["skill"]["validators"] == {
        "agentskills": "PASS",
        "claude_code": "PASS",
        "codex": "PASS",
        "threadkeeper": "PASS",
    }


def test_wikilink_health_reports_dangling_lesson_and_skill_links(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    pkg["lessons"].append_lesson(
        title="valid lesson",
        body="Available target.",
        source="shadow",
    )
    pkg["lessons"].append_lesson(
        title="lesson source",
        body="See [[valid-lesson]] and [[missing-lesson]].",
        source="shadow",
    )
    _write_audit_skill(
        pkg["skills_dir"], "skill-source",
        "See [[valid-lesson]] and [[missing-skill]].",
    )
    conn = pkg["db"].get_db()

    from threadkeeper.link_health import scan_wikilink_health

    result = scan_wikilink_health(conn)

    assert result["summary"] == {
        "lessons_scanned": 2,
        "skills_scanned": 1,
        "references_scanned": 4,
        "dangling_references": 2,
    }
    assert result["dangling_references"] == [
        {
            "source_kind": "lesson",
            "source": "lesson-source",
            "target": "missing-lesson",
        },
        {
            "source_kind": "skill",
            "source": "skill-source",
            "target": "missing-skill",
        },
    ]


def test_wikilink_health_tool_exposes_checker_result(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    pkg["lessons"].append_lesson(
        title="lesson source", body="See [[missing-target]].", source="shadow",
    )
    from threadkeeper._mcp import mcp

    result = mcp._tool_manager._tools["wikilink_health"].fn()
    payload = json.loads(result)

    assert payload["summary"]["dangling_references"] == 1
    assert payload["dangling_references"] == [{
        "source_kind": "lesson",
        "source": "lesson-source",
        "target": "missing-target",
    }]


def test_curator_report_write_is_path_scoped_and_replaceable(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, write_origin="curator", spawned_child="1",
    )
    from threadkeeper._mcp import mcp
    from threadkeeper.curator_snapshots import PASS_ID_ENV
    write_report = mcp._tool_manager._tools["curator_report_write"].fn
    pass_id = "20260719T120000"
    monkeypatch.setenv(PASS_ID_ENV, pass_id)
    _bind_curator_writer(pkg, pass_id)
    conn = pkg["db"].get_db()

    assert write_report(pass_id="../escape", content="x") == (
        "ERR invalid_pass_id"
    )
    first = write_report(pass_id=pass_id, content="# Plan")
    second = write_report(
        pass_id=pass_id,
        content="# Results\n\nCURATOR_PASS_COMPLETE",
    )
    _bind_curator_writer(pkg, pass_id, batch_index=2, batch_total=3)
    batch = write_report(
        pass_id=pass_id,
        batch_index=2,
        batch_total=3,
        content="# Batch two\n\nCURATOR_PASS_COMPLETE",
    )

    report = pkg["reports_dir"] / f"REPORT-{pass_id}.md"
    batch_report = (
        pkg["reports_dir"]
        / f"REPORT-{pass_id}-batch-002-of-003.md"
    )
    assert first.startswith("ok path=")
    assert second.startswith("ok path=")
    assert batch.startswith("ok path=")
    assert report.read_text() == "# Results\n\nCURATOR_PASS_COMPLETE\n"
    assert batch_report.read_text() == "# Batch two\n\nCURATOR_PASS_COMPLETE\n"
    rows = conn.execute(
        "SELECT target, summary FROM events "
        "WHERE kind='curator_report_provenance' ORDER BY id"
    ).fetchall()
    assert rows[-1]["target"] == str(batch_report.resolve())
    assert "sha256=" in rows[-1]["summary"]
    assert write_report(
        pass_id=pass_id,
        batch_index=2,
        content="x",
    ) == "ERR invalid_batch"
    assert not (tmp_path / "escape").exists()


def test_curator_report_write_requires_parent_pass_authorization(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, write_origin="curator", spawned_child="1",
    )
    from threadkeeper._mcp import mcp
    from threadkeeper.curator_snapshots import PASS_ID_ENV

    monkeypatch.setenv(PASS_ID_ENV, "unauthorized-pass")
    write_report = mcp._tool_manager._tools["curator_report_write"].fn
    assert write_report(
        pass_id="unauthorized-pass",
        content="# forged\n\nCURATOR_PASS_COMPLETE",
    ) == "ERR report_write_not_authorized"


def test_skill_validator_resolves_namespaced_external_plugin_skill(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    primary = pkg["skills_dir"]
    external = tmp_path / "plugin-cache" / "systematic-debugging"
    source = _write_audit_skill(
        external.parent,
        "systematic-debugging",
        "# Debugging\nReproduce, isolate, and verify the fix. "
        "See [plugin resource](plugin://superpowers/debugging).",
    )
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO skill_usage "
        "(name, created_at, created_by_origin, state) VALUES (?, ?, ?, ?)",
        (
            "superpowers:systematic-debugging",
            int(time.time()),
            "foreground",
            "active",
        ),
    )
    conn.commit()
    import threadkeeper.tools.skills as skill_tools
    import threadkeeper.skill_audit as skill_audit
    monkeypatch.setattr(skill_tools, "_skill_roots", lambda: [primary])
    monkeypatch.setattr(
        skill_audit,
        "_external_skill_index",
        lambda: {"systematic-debugging": [source]},
    )

    audit = skill_audit.build_skill_audit(conn)
    record = audit["skills"][0]

    assert record["name"] == "superpowers:systematic-debugging"
    assert record["source_path"] == str(source)
    assert record["source_kind"] == "external_plugin"
    assert record["protected"] is True
    assert "source_missing" not in record["findings"]
    assert not any(
        finding.startswith("dangling_relative_link:")
        for finding in record["findings"]
    )
    assert record["mirrors"][0]["status"] == "external_read_only"
    assert audit["summary"]["external_plugin"] == 1


def test_curator_wakeup_coalesces_before_rereading_inflight_snapshot(
    tmp_path, monkeypatch,
):
    """When a curator child is already running, another wake-up coalesces
    behind it and does not re-read the same inventory snapshot."""
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO tasks "
        "(id, pid, parent_cid, spawned_cid, cwd, prompt, started_at) "
        "VALUES ('tk_running_curator', ?, 'p', 'c', '/x', ?, ?)",
        (
            os.getpid(),
            "You are an autonomous CURATOR for thread-keeper's lessons + "
            "skills library.",
            int(time.time()) - 30,
        ),
    )
    conn.commit()

    def fail_fingerprint(_conn):  # pragma: no cover - should not be called
        raise AssertionError("in-flight wake-up should not re-read inventory")

    monkeypatch.setattr(
        pkg["curator"], "_current_inventory_fingerprint", fail_fingerprint,
    )

    import threadkeeper.tools.spawn as spawn_mod

    def fail_spawn(**kwargs):  # pragma: no cover - should not be called
        raise AssertionError("spawn should not run while a curator is active")

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fail_spawn)

    out = pkg["curator"].run_curator_pass(force=True)

    assert out == "curator_running n=1 (single-flight)"


def test_daemon_does_not_start_in_slim_child(tmp_path, monkeypatch):
    """Slim children (NO_EMBEDDINGS=1 → SEMANTIC_AVAILABLE=False) must
    NOT start the curator daemon. Otherwise every spawn would cascade
    into curator spawning more children, etc."""
    monkeypatch.setenv("THREADKEEPER_CURATOR_INTERVAL_S", "604800")
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    import threadkeeper.config as cfg
    monkeypatch.setattr(cfg, "SEMANTIC_AVAILABLE", False)
    pkg["curator"]._started = False
    pkg["curator"].start_curator_daemon()
    assert pkg["curator"]._started is False, (
        "slim child must refuse to start curator daemon"
    )


# ──────────────────────────────────────────────────────────────────────
# MCP tools
# ──────────────────────────────────────────────────────────────────────

def test_mcp_curator_review_dry_run_shows_inventory(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(
        title="reset wifi before wda", body="b1", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="testid drift detection", body="b2", source="foreground"
    )
    from threadkeeper._mcp import mcp
    tool = mcp._tool_manager._tools["curator_review"].fn
    out = tool(dry_run=True)
    assert "dry_run" in out
    assert "would_spawn=yes" in out
    assert "reset-wifi-before-wda" in out
    assert "testid-drift-detection" in out
    assert "STALE LESSONS (dry-run decay ranking)" in out
    # cursor MUST NOT advance on dry_run
    conn = pkg["db"].get_db()
    n = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='curator_pass'"
    ).fetchone()[0]
    assert n == 0


def test_mcp_curator_review_status_reports(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    pkg["curator"]._record_curator_pass(
        pkg["db"].get_db(), 12345,
        "spawned inventory_sha256=" + ("a" * 64) + " lessons=2",
    )
    from threadkeeper._mcp import mcp
    tool = mcp._tool_manager._tools["curator_review_status"].fn
    out = tool()
    assert "interval_s=0" in out
    assert "spawned inventory_sha256=" in out
    assert "inventory_sha256=" + ("a" * 64) in out
    assert "current_inventory_sha256=" in out
    assert "latest_report=(none yet)" in out
    # Default mode is now destructive (CURATOR_DESTRUCTIVE defaults to 1)
    assert "mode=destructive" in out


def test_curator_dry_run_ranks_stale_lessons_by_decay_score(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    now = 1_800_000_000
    old = now - 90 * 86400
    monkeypatch.setattr(pkg["lessons"].time, "time", lambda: old)
    monkeypatch.setattr(pkg["lessons"], "WRITE_ORIGIN", "shadow_review")
    for title in [
        "never pulled",
        "one old pull",
        "pinned lesson",
        "validated lesson",
    ]:
        pkg["lessons"].append_lesson(
            title=title, body=f"{title} body", source="shadow"
        )

    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO lesson_usage "
        "(slug, created_at, source, last_used_at, use_count) "
        "VALUES (?, ?, 'shadow', ?, 1)",
        ("one-old-pull", old, now - 70 * 86400),
    )
    conn.execute(
        "INSERT INTO lesson_usage "
        "(slug, created_at, source, last_viewed_at, view_count, pinned) "
        "VALUES (?, ?, 'shadow', ?, 1, 1)",
        ("pinned-lesson", old, now - 80 * 86400),
    )
    conn.execute(
        "INSERT INTO lesson_usage "
        "(slug, created_at, source, last_viewed_at, view_count, tier) "
        "VALUES (?, ?, 'shadow', ?, 1, 'validated')",
        ("validated-lesson", old, now - 80 * 86400),
    )
    conn.commit()
    monkeypatch.setattr(pkg["lessons"].time, "time", lambda: now)
    monkeypatch.setattr(pkg["curator"].time, "time", lambda: now)

    from threadkeeper._mcp import mcp
    tool = mcp._tool_manager._tools["curator_review"].fn
    out = tool(dry_run=True)

    stale = out.split("## STALE LESSONS (dry-run decay ranking)", 1)[1]
    stale = stale.split("## SKILLS", 1)[0]
    assert "Advisory only" in stale
    assert "score=" in stale
    assert stale.index("never-pulled") < stale.index("one-old-pull")
    assert "pinned-lesson" not in stale
    assert "validated-lesson" not in stale


def test_destructive_mode_widens_allowed_tools(tmp_path, monkeypatch):
    """When CURATOR_DESTRUCTIVE=1 the curator child gets skill_manage +
    lesson_append in extra_allowed_tools AND the prompt instructs it
    to apply its in-place edits directly and propose everything else."""
    monkeypatch.setenv("THREADKEEPER_CURATOR_DESTRUCTIVE", "1")
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(
        title="lesson one", body="body one", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="lesson two", body="body two", source="shadow"
    )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=fake-curator pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    pkg["curator"].run_curator_pass(force=True)
    assert len(captured) == 1
    kw = captured[0]
    allowed = kw["extra_allowed_tools"]
    # Destructive mode → in-place edit tools; removals go to the verifier
    assert "skill_manage" in allowed
    assert "lesson_append" in allowed
    assert "lesson_patch" in allowed
    assert "lesson_remove" not in allowed
    assert "evolve_format" in allowed
    # Prompt explicitly flips into destructive mode
    assert "DESTRUCTIVE MODE ENABLED" in kw["prompt"]
    assert "audit trail first" in kw["prompt"]
    # PROTECTED guarantee still in effect, enforced through proposals
    assert "PROTECTED" in kw["prompt"]
    assert "VERIFY proposal" in kw["prompt"]


def test_advisory_mode_excludes_destructive_tools(
    tmp_path, monkeypatch,
):
    """With THREADKEEPER_CURATOR_DESTRUCTIVE=0 the curator child is read-only:
    prompt forbids skill_manage/lesson_append/lesson_patch/lesson_remove and
    they aren't in allowed_tools. (Destructive is the default, so advisory is
    now opt-in.)"""
    monkeypatch.setenv("THREADKEEPER_CURATOR_DESTRUCTIVE", "0")
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(
        title="a", body="b1", source="shadow"
    )
    pkg["lessons"].append_lesson(
        title="b", body="b2", source="shadow"
    )

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []

    def fake_spawn(**kwargs):
        captured.append(kwargs)
        return "spawn task_id=fake pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    pkg["curator"].run_curator_pass(force=True)
    kw = captured[0]
    allowed = kw["extra_allowed_tools"]
    assert "skill_manage" not in allowed
    assert "lesson_append" not in allowed
    assert "evolve_format" in allowed
    assert "ADVISORY MODE" in kw["prompt"]
    assert "DESTRUCTIVE MODE ENABLED" not in kw["prompt"]


def test_single_flight_when_curator_child_running(tmp_path, monkeypatch):
    """The curator mutates ONE shared store (lessons.md + skills); a second
    pass must not spawn while a curator child is already running, even when the
    inventory is above threshold and force=True. Cross-process single-flight."""
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO tasks "
        "(id, pid, parent_cid, spawned_cid, cwd, prompt, started_at) "
        "VALUES ('tk_running_curator', ?, 'p', 'c', '/x', ?, ?)",
        (
            os.getpid(),
            "You are an autonomous CURATOR for thread-keeper's lessons + "
            "skills library.",
            int(time.time()) - 30,
        ),
    )
    conn.commit()

    import threadkeeper.tools.spawn as spawn_mod

    def fail_spawn(**kwargs):  # pragma: no cover - should not be called
        raise AssertionError("spawn should not run while a curator is active")

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fail_spawn)

    out = pkg["curator"].run_curator_pass(force=True)

    assert out == "curator_running n=1 (single-flight)"
    row = conn.execute(
        "SELECT summary FROM events WHERE kind='curator_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert "curator_running n=1" in row["summary"]


# ──────────────────────────────────────────────────────────────────────
# Concepts review (F1) — curator also audits the concepts store
# ──────────────────────────────────────────────────────────────────────

def _add_concept(conn, cid, desc, confidence="medium",
                 registered_at=None, last_evidence_at=None):
    now = int(time.time())
    conn.execute(
        "INSERT INTO concepts (id, description, confidence, registered_at, "
        "last_evidence_at) VALUES (?,?,?,?,?)",
        (cid, desc, confidence, registered_at or now, last_evidence_at),
    )
    conn.commit()


def test_collect_concepts_empty(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    text, n = pkg["curator"]._collect_concepts(conn)
    assert n == 0
    assert text == ""


def test_collect_concepts_lists_with_age(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    now = int(time.time())
    _add_concept(conn, "Cfresh", "fresh high-conf idea",
                 confidence="high", last_evidence_at=now - 86400)  # 1d
    _add_concept(conn, "Cstale", "stale low-conf idea",
                 confidence="low",
                 registered_at=now - 40 * 86400,
                 last_evidence_at=None)  # never corroborated, 40d old
    text, n = pkg["curator"]._collect_concepts(conn)
    assert n == 2
    assert "Cfresh" in text and "Cstale" in text
    assert "CONCEPTS (n=2)" in text
    # stale concept (no last_evidence, registered 40d ago) shows ~40d age
    assert "40d_ago" in text
    # oldest-first ordering: stale concept appears before fresh one
    assert text.index("Cstale") < text.index("Cfresh")


def test_run_curator_pass_includes_concepts_in_inventory(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="a", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="b", body="b2", source="shadow")
    conn = pkg["db"].get_db()
    _add_concept(conn, "Cabc", "asymmetric in-band reactivity",
                 confidence="high")

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: captured.append(kw) or "spawn task_id=fake pid=0",
    )
    pkg["curator"].run_curator_pass(force=True)
    prompt = captured[0]["prompt"]
    assert "CONCEPTS (n=1)" in prompt
    assert "Cabc" in prompt
    assert "asymmetric in-band reactivity" in prompt


def test_destructive_toolset_includes_concept_manage(tmp_path, monkeypatch):
    """In destructive mode the curator child can apply its own
    CONSOLIDATE_CONCEPT / PRUNE_CONCEPT recommendations: concept_manage is in
    the allowed toolset and the prompt instructs it how (#75). Before #75 the
    concept rubric was permanently advisory because no concept tool was wired."""
    monkeypatch.setenv("THREADKEEPER_CURATOR_DESTRUCTIVE", "1")
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="a", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="b", body="b2", source="shadow")
    conn = pkg["db"].get_db()
    _add_concept(conn, "Cdup", "a near-duplicate idea", confidence="low")

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: captured.append(kw) or "spawn task_id=fake pid=0",
    )
    pkg["curator"].run_curator_pass(force=True)
    kw = captured[0]
    allowed = kw["extra_allowed_tools"]
    assert "concept_manage" in allowed
    assert "list_concepts" in allowed
    assert "expand_concept" in allowed
    # Prompt tells the child how to apply concept recommendations.
    assert "CONSOLIDATE_CONCEPT" in kw["prompt"]
    assert "PRUNE_CONCEPT" in kw["prompt"]
    assert "concept_manage" in kw["prompt"]


def test_advisory_toolset_excludes_concept_manage(tmp_path, monkeypatch):
    """Advisory mode is read-only: concept_manage must NOT be granted, though
    the read-only concept tools may be (so the child can inspect descriptions)."""
    monkeypatch.setenv("THREADKEEPER_CURATOR_DESTRUCTIVE", "0")
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="a", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="b", body="b2", source="shadow")

    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: captured.append(kw) or "spawn task_id=fake pid=0",
    )
    pkg["curator"].run_curator_pass(force=True)
    allowed = captured[0]["extra_allowed_tools"]
    assert "concept_manage" not in allowed


def test_concepts_alone_do_not_trigger_pass(tmp_path, monkeypatch):
    """Concepts enrich the review but don't lower the lesson threshold —
    a pass still requires CURATOR_MIN_LESSONS lessons."""
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="3")
    conn = pkg["db"].get_db()
    _add_concept(conn, "Conly", "a lone concept", confidence="high")

    import threadkeeper.tools.spawn as spawn_mod
    called = []
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: called.append(kw) or "x")
    out = pkg["curator"].run_curator_pass(force=True)
    assert out.startswith("below_threshold")
    assert called == []


def test_curator_research_write_is_scoped_and_requires_completion(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, write_origin="curator_research", spawned_child="1",
    )
    from threadkeeper._mcp import mcp
    from threadkeeper.curator_snapshots import PASS_ID_ENV

    curator = pkg["curator"]
    pass_id = "20260922T120000"
    batch = curator._InventoryBatch(
        index=1, total=1, start_entry=1, end_entry=1, total_entries=1,
        text="CURATOR BATCH 1/1\n- LESSON test\n", entry_count=1,
        lesson_count=1, skill_count=0, concept_count=0, char_count=32,
    )
    conn = pkg["db"].get_db()
    authorization = curator._authorize_curator_research(
        conn, pass_id=pass_id, fingerprint="a" * 64, batch=batch,
        manifest_sha256="b" * 64,
    )
    monkeypatch.setenv(PASS_ID_ENV, pass_id)
    _bind_curator_researcher(
        pkg, pass_id, batch_index=1, batch_total=1,
    )
    write_research = mcp._tool_manager._tools["curator_research_write"].fn

    assert write_research(
        pass_id=pass_id, content="incomplete evidence",
        batch_index=1, batch_total=1,
    ) == "ERR malformed_research"
    assert write_research(
        pass_id="../escape", content="evidence\nCURATOR_RESEARCH_COMPLETE",
        batch_index=1, batch_total=1,
    ) == "ERR invalid_pass_id"
    out = write_research(
        pass_id=pass_id,
        content="official source: https://example.test\nCURATOR_RESEARCH_COMPLETE",
        batch_index=1, batch_total=1,
    )
    assert out.startswith("ok path=")
    target = pkg["reports_dir"] / authorization["research_name"]
    payload = json.loads(target.read_text())
    assert payload["pass_id"] == pass_id
    assert payload["batch_sha256"] == authorization["batch_sha256"]
    assert payload["evidence"].endswith("CURATOR_RESEARCH_COMPLETE")
    assert not (tmp_path / "escape").exists()


def _two_lesson_research_pass(tmp_path, monkeypatch, destructive="1"):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", destructive=destructive,
        web_research="1",
    )
    pkg["lessons"].append_lesson(title="one", body="body", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="body", source="shadow")
    _add_skill(pkg)
    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: captured.append(kw) or f"ok task=tk_c{len(captured)} pid=0",
    )
    return pkg, captured


@pytest.mark.parametrize("destructive", ["1", "0"])
def test_research_precedes_a_web_free_evaluator(
    tmp_path, monkeypatch, destructive,
):
    pkg, captured = _two_lesson_research_pass(tmp_path, monkeypatch, destructive)
    curator = pkg["curator"]

    out = curator.run_curator_pass(force=True)
    assert out.startswith("dispatch pass_id="), out
    assert captured[-1]["role"] == "curator_researcher"
    assert not (pkg["reports_dir"] / "snapshots").exists()

    _finish_research(pkg)
    curator.run_curator_pass(force=True)
    evaluator = captured[-1]
    assert evaluator["role"] == "curator"
    assert "<curator_research_data>" in evaluator["prompt"]
    assert "CURATOR_RESEARCH_COMPLETE" in evaluator["prompt"]
    assert (pkg["reports_dir"] / "snapshots").exists() is (destructive == "1")


@pytest.mark.parametrize("mode", ["missing", "malformed", "child_failed"])
def test_curator_invalid_research_fails_closed_to_non_mutating_review(
    tmp_path, monkeypatch, mode,
):
    pkg, captured = _two_lesson_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    conn = pkg["db"].get_db()
    for _ in range(curator.CURATOR_BATCH_MAX_ATTEMPTS):
        curator.run_curator_pass(force=True)
        assert captured[-1]["role"] == "curator_researcher"
        if mode == "malformed":
            _finish_research(pkg, evidence="no completion marker")
        elif mode == "missing":
            _finish_research(pkg, write=False)
        else:
            task_id = conn.execute(
                "SELECT research_task_id FROM curator_batches"
            ).fetchone()[0]
            now = int(time.time())
            conn.execute(
                "INSERT OR REPLACE INTO tasks (id, pid, cwd, prompt, "
                "started_at, ended_at, return_code) VALUES "
                "(?, 0, '/tmp', 'research', ?, ?, 1)",
                (task_id, now - 1, now),
            )
            conn.commit()

    curator.run_curator_pass(force=True)

    evaluator = captured[-1]
    assert evaluator["role"] == "curator"
    assert "RESEARCH UNAVAILABLE" in evaluator["prompt"]
    assert "ADVISORY MODE" in evaluator["prompt"]
    for tool in ("lesson_remove", "lesson_patch", "skill_manage", "concept_manage"):
        assert f"mcp__thread-keeper__{tool}" not in evaluator["extra_allowed_tools"]
    assert not (pkg["reports_dir"] / "snapshots").exists()


@pytest.mark.parametrize("research", ["1", "0"])
@pytest.mark.parametrize("destructive", ["1", "0"])
def test_curator_web_and_memory_mutation_capabilities_never_cogranted(
    tmp_path, monkeypatch, research, destructive,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, min_lessons="2", destructive=destructive,
        web_research=research,
    )
    pkg["lessons"].append_lesson(title="one", body="body", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="body", source="shadow")
    import threadkeeper.tools.spawn as spawn_mod
    captured: list[dict] = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: captured.append(kw) or f"ok task=tk_w{len(captured)} pid=0",
    )
    pkg["curator"].run_curator_pass(force=True)
    if research == "1":
        _finish_research(pkg)
        pkg["curator"].run_curator_pass(force=True)

    mutation_tools = {
        "lesson_append", "lesson_patch", "lesson_remove", "skill_manage",
        "concept_manage", "curator_restore",
    }
    assert captured
    for kw in captured:
        tools = kw["extra_allowed_tools"]
        has_web = "WebSearch" in tools or "WebFetch" in tools
        mutates = any(f"mcp__thread-keeper__{t}" in tools for t in mutation_tools)
        assert not (has_web and mutates), kw["role"]


def test_timed_out_batch_follows_the_watchdog_continuation(tmp_path, monkeypatch):
    # 13% of Curator children hit the one-hour watchdog. The watchdog
    # continues the child under a new task; the batch must follow it instead
    # of failing and launching a second child for the same batch.
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons"].append_lesson(title="one", body="b1", source="shadow")
    pkg["lessons"].append_lesson(title="two", body="b2", source="shadow")
    attempts, launched = _batch_spawner(monkeypatch, lambda idx, attempt: "")
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    first = conn.execute("SELECT task_id, pass_id FROM curator_batches").fetchone()
    now = int(time.time())
    snapshot_path = conn.execute(
        "SELECT snapshot_path FROM curator_passes WHERE pass_id=?",
        (first["pass_id"],),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO tasks (id, pid, spawned_cid, cwd, prompt, started_at, "
        "ended_at, return_code, timeout_respawned_as, role, write_origin) "
        "VALUES (?, 1, ?, '/tmp', 'curator', ?, ?, 124, 'tk_continued', "
        "'curator', 'curator')",
        (first["task_id"], f"child-{first['task_id']}", now - 3700, now),
    )
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at) "
        "VALUES ('tk_continued', 0, '/tmp', 'curator', ?)", (now,),
    )
    launch = curator._new_curator_launch(
        first["pass_id"], Path(snapshot_path) if snapshot_path else None, 0, 0,
    )
    curator._record_curator_child_launch(
        conn, launch, first["task_id"], f"child-{first['task_id']}",
    )
    conn.commit()

    continuation = curator._curator_launch_for_continuation(conn, first["task_id"])
    assert continuation is not None
    assert continuation.pass_id == first["pass_id"]
    assert continuation.snapshot_dir == Path(snapshot_path)
    out = curator.run_curator_pass(force=True)

    assert out.startswith("curator_pending"), out
    row = conn.execute("SELECT task_id, state, dispatch_count FROM curator_batches").fetchone()
    assert (row["task_id"], row["state"], row["dispatch_count"]) == (
        "tk_continued", "running", 1,
    )
    assert len(launched) == 1  # no duplicate child for the same batch


# ──────────────────────────────────────────────────────────────────────
# Verifier phase: agents, not people, settle destructive proposals
# ──────────────────────────────────────────────────────────────────────

_PROPOSAL_REPORT = (
    "# report\n\n"
    "<!-- VERIFY_PROPOSALS:BEGIN -->\n"
    "PROPOSAL 1: REMOVE lesson\n"
    "  targets: lesson-one\n"
    "  reason_class: superseded\n"
    "  evidence: lesson-two covers the rule\n"
    "<!-- VERIFY_PROPOSALS:END -->\n\n"
    "CURATOR_PASS_COMPLETE\n"
)
_NO_PROPOSAL_REPORT = (
    "# report\n\n<!-- VERIFY_PROPOSALS:BEGIN -->\nnone\n"
    "<!-- VERIFY_PROPOSALS:END -->\n\nCURATOR_PASS_COMPLETE\n"
)


def _finish_child(pkg, *, task_id, report_name, content, return_code=0):
    """Simulate a batch child that ended after persisting one report."""
    conn = pkg["db"].get_db()
    report = pkg["reports_dir"] / report_name
    report.parent.mkdir(parents=True, exist_ok=True)
    pass_id = conn.execute(
        "SELECT pass_id FROM curator_passes ORDER BY created_at DESC LIMIT 1"
    ).fetchone()["pass_id"]
    header, error = pkg["curator"].curator_report_audit_header(conn, pass_id, report_name)
    assert error is None
    report.write_text(header + content, encoding="utf-8")
    digest = pkg["curator"].curator_report_sha256(report.read_text())
    now = int(time.time())
    conn.execute(
        "INSERT OR REPLACE INTO tasks "
        "(id, pid, cwd, prompt, started_at, ended_at, return_code) "
        "VALUES (?, 0, '/tmp', 'curator', ?, ?, ?)",
        (task_id, now - 1, now, return_code),
    )
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            _FAKE_CID, pkg["curator"].CURATOR_REPORT_PROVENANCE_KIND,
            str(report.resolve()), f"pass_id={pass_id} sha256={digest}", now,
        ),
    )
    pkg["curator"]._record_batch_report_provenance(
        conn, pass_id=pass_id, report_name=report_name,
        digest=digest, complete=True, now=now,
    )
    conn.commit()
    return pass_id


def _recording_spawn(monkeypatch):
    import threadkeeper.tools.spawn as spawn_mod

    launches: list[dict] = []

    def fake_spawn(**kwargs):
        launch = kwargs["_curator_launch"]
        launches.append({
            "kwargs": kwargs,
            "phase": launch.phase,
            "snapshot": launch.snapshot_dir,
        })
        return f"spawn task_id=fake-{len(launches)} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    return launches


def _two_shadow_lessons(pkg):
    pkg["lessons"].append_lesson(title="lesson one", body="body one", source="shadow")
    pkg["lessons"].append_lesson(title="lesson two", body="body two", source="shadow")


def _batch(pkg):
    return pkg["db"].get_db().execute("SELECT * FROM curator_batches").fetchone()


def test_verify_proposals_only_counts_numbered_proposals(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    proposals = pkg["curator"].verify_proposals

    assert proposals(_PROPOSAL_REPORT).startswith("PROPOSAL 1: REMOVE lesson")
    assert proposals(_NO_PROPOSAL_REPORT) == ""
    assert proposals("# report without a block") == ""


def test_evaluator_proposals_launch_a_verifier_before_endorsement(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]

    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )
    dispatched = curator.run_curator_pass(force=True)

    assert "verify spawn task_id=fake-2" in dispatched
    assert [launch["phase"] for launch in launches] == ["evaluate", "verify"]
    verifier = launches[1]
    prompt = verifier["kwargs"]["prompt"]
    assert prompt.startswith(curator.CURATOR_PROMPT_PREFIX + "'s VERIFIER phase")
    assert "<curator_verify_proposals>\nPROPOSAL 1: REMOVE lesson" in prompt
    assert "lesson_remove" in verifier["kwargs"]["extra_allowed_tools"]
    assert "whole number from 1 to 10" in launches[0]["kwargs"]["prompt"]
    assert "whole number from 1 to 10" in prompt
    assert "RETIRE RULE" in prompt
    assert "no_measured_benefit=true" in prompt
    assert "curator_evaluate_skill" not in launches[0]["kwargs"]["extra_allowed_tools"]
    assert verifier["snapshot"]
    assert verifier["kwargs"]["write_origin"] == "curator"
    assert curator.run_curator_pass(force=True).startswith("curator_pending")

    verifying = _batch(pkg)
    assert verifying["verify_state"] == "running"
    verify_name = curator._report_name_for_batch(
        verifying["pass_id"], 1, 1, phase="verify",
    )
    assert verify_name.startswith("VERIFY-")
    _finish_child(
        pkg, task_id=verifying["verify_task_id"], report_name=verify_name,
        content="# verification\n\nCURATOR_VERIFY_COMPLETE\n",
    )

    assert curator.run_curator_pass(force=True).startswith("endorsed pass_id=")
    assert _batch(pkg)["verify_state"] == "complete"


def _launched_verifier(pkg, monkeypatch) -> dict:
    """Run one batch up to its verifier launch and return that launch."""
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )
    curator.run_curator_pass(force=True)
    return launches[1]["kwargs"]


def test_verifier_applies_on_its_own_reading_when_no_evaluation_is_set_up(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")

    verifier = _launched_verifier(pkg, monkeypatch)

    assert "curator_evaluate_skill" not in verifier["extra_allowed_tools"]
    assert "curator_evaluate_skill" not in verifier["prompt"]
    assert "this host runs no behavioural evaluation" in verifier["prompt"]
    assert "{BEHAVIOUR_CHECK}" not in verifier["prompt"]


def test_verifier_tests_skill_behaviour_when_an_evaluation_is_set_up(
    tmp_path, monkeypatch,
):
    settings = tmp_path / "caliper"
    settings.mkdir()
    monkeypatch.setenv("THREADKEEPER_CURATOR_CALIPER_DIR", str(settings))
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")

    verifier = _launched_verifier(pkg, monkeypatch)

    assert "curator_evaluate_skill" in verifier["extra_allowed_tools"]
    assert "call curator_evaluate_skill" in verifier["prompt"]
    assert "this host runs no behavioural evaluation" not in verifier["prompt"]
    assert "[CALIPER_VALUE_CHECK]" in verifier["prompt"]


def test_report_without_proposals_endorses_without_a_verifier(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)

    pkg["curator"].run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_NO_PROPOSAL_REPORT,
    )

    assert pkg["curator"].run_curator_pass(force=True).startswith("endorsed pass_id=")
    assert len(launches) == 1
    assert _batch(pkg)["verify_state"] == "none"


def test_missing_tool_does_not_count_as_verifier_attempt(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", lambda **kw: "ERR required_tools_missing adapter=curator_report_write")
    out = curator.run_curator_pass(force=True)
    assert "required_tools_missing adapter=curator_report_write" in out
    assert _batch(pkg)["verify_attempts"] == 0


def test_failed_verifier_retries_then_stops_blocking_the_pass(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )

    outcomes = []
    for _ in range(curator.CURATOR_BATCH_MAX_ATTEMPTS):
        curator.run_curator_pass(force=True)
        row = _batch(pkg)
        _finish_child(
            pkg, task_id=row["verify_task_id"], report_name="unused.md",
            content="crashed", return_code=1,
        )
        outcomes.append(row["verify_attempts"])

    final = curator.run_curator_pass(force=True)

    assert outcomes == [1, 2, 3]
    assert final.startswith("endorsed pass_id=")
    exhausted = _batch(pkg)
    assert exhausted["verify_state"] == "failed"
    assert exhausted["verify_failure"] == "child_exit=1"
    assert len(launches) == 1 + curator.CURATOR_BATCH_MAX_ATTEMPTS


_CLAUDE_LIMIT_RESULT = json.dumps({
    "type": "result", "is_error": True,
    "result": "You've hit your 5-hour limit · resets 3pm (Europe/Warsaw)",
})
_CODEX_LIMIT_LINE = "ERROR: You\u2019ve hit your usage limit. Try again later."


def _end_child_with_log(pkg, task_id: str, log_text: str, return_code: int = 1) -> None:
    """Simulate a child that exited after printing `log_text`."""
    log_dir = pkg["task_log_dir"]
    log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    (log_dir / f"{task_id}.log").write_text(log_text + "\n", encoding="utf-8")
    now = int(time.time())
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT OR REPLACE INTO tasks "
        "(id, pid, cwd, prompt, started_at, ended_at, return_code) "
        "VALUES (?, 0, '/tmp', 'curator', ?, ?, ?)",
        (task_id, now - 1, now, return_code),
    )
    conn.commit()


def _task_id_spawn(monkeypatch):
    """Fake spawn() that hands out real-format task ids, so logs are readable."""
    import threadkeeper.tools.spawn as spawn_mod

    launches: list[str] = []

    def fake_spawn(**kwargs):
        launches.append(kwargs["_curator_launch"].phase)
        return f"ok task=tk_limit_{len(launches)} pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    return launches


@pytest.mark.parametrize("log_text", [_CLAUDE_LIMIT_RESULT, _CODEX_LIMIT_LINE])
def test_usage_limit_exit_pauses_the_pass_without_using_an_attempt(
    tmp_path, monkeypatch, log_text,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _task_id_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    _end_child_with_log(pkg, _batch(pkg)["task_id"], log_text)

    paused = curator.run_curator_pass(force=True)

    batch = _batch(pkg)
    assert paused.startswith("curator_paused pass_id="), paused
    assert "reason=usage_limit" in paused
    assert (batch["state"], batch["dispatch_count"], batch["failure_reason"]) == (
        "pending", 0, "usage_limit",
    )
    assert len(launches) == 1


def test_crash_that_only_mentions_a_limit_still_uses_an_attempt(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _task_id_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    _end_child_with_log(
        pkg, _batch(pkg)["task_id"],
        "Reviewing the usage limit section of a skill\nTraceback: boom",
    )

    curator.run_curator_pass(force=True)

    batch = _batch(pkg)
    assert batch["dispatch_count"] == 2
    assert batch["state"] == "running"


def test_paused_pass_relaunches_the_same_batch_after_the_pause(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _task_id_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    _end_child_with_log(pkg, _batch(pkg)["task_id"], _CLAUDE_LIMIT_RESULT)
    curator.run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    conn.execute(
        "UPDATE curator_passes SET usage_limit_until=?", (int(time.time()) - 1,),
    )
    conn.commit()

    resumed = curator.run_curator_pass(force=True)

    batch = _batch(pkg)
    assert resumed.startswith("dispatch pass_id="), resumed
    assert (batch["state"], batch["dispatch_count"]) == ("running", 1)
    assert len(launches) == 2


def test_usage_limit_verifier_exit_keeps_its_attempt(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _task_id_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )
    curator.run_curator_pass(force=True)
    _end_child_with_log(pkg, _batch(pkg)["verify_task_id"], _CLAUDE_LIMIT_RESULT)

    paused = curator.run_curator_pass(force=True)

    batch = _batch(pkg)
    assert paused.startswith("curator_paused pass_id="), paused
    assert (batch["verify_state"], batch["verify_attempts"], batch["verify_failure"]) == (
        "pending", 0, "usage_limit",
    )
    assert len(launches) == 2


def test_verifier_watchdog_continuation_keeps_the_verify_phase(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )
    curator.run_curator_pass(force=True)
    row = _batch(pkg)
    evaluator_launch = launches[0]["kwargs"]["_curator_launch"]
    verify_launch = launches[1]["kwargs"]["_curator_launch"]

    assert evaluator_launch.phase == "evaluate"
    assert evaluator_launch.verify_batch == 0
    assert verify_launch.phase == "verify"
    assert verify_launch.verify_batch == 1
    assert verify_launch.snapshot_dir


def test_report_writer_binds_the_report_kind_to_the_child_phase(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path, monkeypatch, write_origin="curator", spawned_child="1",
    )
    curator = pkg["curator"]
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", "pass-9")
    from threadkeeper._mcp import mcp

    write = mcp._tool_manager._tools["curator_report_write"].fn

    assert write(pass_id="pass-9", content="x", phase="verify") == (
        "ERR report_write_phase_mismatch"
    )
    _bind_curator_writer(pkg, "pass-9")
    assert write(pass_id="pass-9", content="x").startswith("ok path=")
    monkeypatch.setenv("THREADKEEPER_CURATOR_PHASE", "verify")
    assert write(pass_id="pass-9", content="x") == "ERR report_write_phase_mismatch"
    snapshot = pkg["reports_dir"] / "snapshots" / "pass-9"
    snapshot.mkdir(parents=True)
    _bind_curator_writer(
        pkg,
        "pass-9",
        phase="verify",
        verify_batch=1,
        snapshot_dir=snapshot,
    )
    verified = write(pass_id="pass-9", content="CURATOR_VERIFY_COMPLETE", phase="verify")
    assert verified.startswith(f"ok path={pkg['reports_dir'] / 'VERIFY-pass-9.md'}")


def test_new_pass_backfills_legacy_lesson_origins(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    pkg["lessons_path"].write_text(
        "# thread-keeper lessons\n\n"
        "<!-- LESSON:BEGIN slug=legacy-one ts=1 source=shadow -->\n## legacy-one\nA\n"
        "<!-- LESSON:END slug=legacy-one -->\n\n"
        "<!-- LESSON:BEGIN slug=legacy-two ts=2 source=shadow origin=foreground -->\n"
        "## legacy-two\nB\n<!-- LESSON:END slug=legacy-two -->\n\n",
        encoding="utf-8",
    )
    _recording_spawn(monkeypatch)

    pkg["curator"].run_curator_pass(force=True)

    origins = {item["slug"]: item["origin"] for item in pkg["lessons"].iter_lessons()}
    assert origins == {"legacy-one": "shadow_review", "legacy-two": "shadow_review"}
    event = pkg["db"].get_db().execute(
        "SELECT summary FROM events WHERE kind='lesson_origin_backfill'"
    ).fetchone()
    assert event["summary"] == "shadow_review=2"


def test_new_pass_archives_long_unused_loop_skills(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    skill_dir = pkg["skills_dir"] / "unused-loop-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: unused-loop-skill\ndescription: Use when testing aging.\n---\n\n# x\n",
        encoding="utf-8",
    )
    conn = pkg["db"].get_db()
    old = int(time.time()) - 400 * 86400
    conn.execute(
        "INSERT INTO skill_usage (name, created_at, created_by_origin, "
        "last_used_at, state, tier, stale_since) VALUES "
        "('unused-loop-skill', ?, 'shadow_review', ?, 'stale', 'hypothesis', ?)",
        (old, old, old),
    )
    conn.commit()
    _recording_spawn(monkeypatch)

    pkg["curator"].run_curator_pass(force=True)

    row = conn.execute(
        "SELECT state FROM skill_usage WHERE name='unused-loop-skill'"
    ).fetchone()
    assert row["state"] == "archived"
    assert not skill_dir.exists()


def test_lesson_only_batch_skips_web_research(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2", web_research="1")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)

    pkg["curator"].run_curator_pass(force=True)

    assert [launch["kwargs"]["role"] for launch in launches] == ["curator"]
    prompt = launches[0]["kwargs"]["prompt"]
    assert "NO WEB RESEARCH FOR THIS BATCH" in prompt
    assert "DESTRUCTIVE MODE ENABLED" in prompt
    slice_paths = list(pkg["reports_dir"].glob("AUDIT-SLICE-*.json"))
    assert len(slice_paths) == 1
    audit_slice = json.loads(slice_paths[0].read_text())
    assert audit_slice["no_skills"] is True
    assert audit_slice["skills"] == []
    assert audit_slice["exact_duplicate_groups"] == []
    assert audit_slice["semantic_candidates"] == []
    assert str(slice_paths[0]) in prompt



def test_task_bound_report_authority_survives_a_long_pass(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    batch = _batch(pkg)
    for tick in range(250):
        curator._record_curator_pass(conn, tick, f"curator_pending tick={tick}")

    launch = launches[0]["kwargs"]["_curator_launch"]
    assert launch.pass_id == batch["pass_id"]
    assert launch.authority_name() == batch["report_name"]


def test_research_failed_batch_never_reaches_the_verifier(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    conn = pkg["db"].get_db()
    conn.execute("UPDATE curator_batches SET eval_mode='advisory'")
    conn.commit()
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )

    assert curator.run_curator_pass(force=True).startswith("endorsed pass_id=")
    assert _batch(pkg)["verify_state"] == "none"
    assert len(launches) == 1


def test_evaluator_launch_records_its_mode(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)

    pkg["curator"].run_curator_pass(force=True)

    assert _batch(pkg)["eval_mode"] == "destructive"


def test_verifier_launch_writes_its_scope(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    launches = _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT.replace("PROPOSAL 1:", "**Proposal 1** —"),
    )

    curator.run_curator_pass(force=True)

    snapshot = Path(launches[1]["snapshot"])
    scope = json.loads((snapshot / "verify_scope" / "batch-001.json").read_text())
    assert "lesson-one" in scope["keys"]
    assert "lesson-two" in scope["keys"]
    assert "<curator_inventory_data>" in launches[1]["kwargs"]["prompt"]


def test_unpreparable_verifier_uses_an_attempt_instead_of_stalling(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="2")
    _two_shadow_lessons(pkg)
    _recording_spawn(monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    evaluator = _batch(pkg)
    _finish_child(
        pkg, task_id=evaluator["task_id"], report_name=evaluator["report_name"],
        content=_PROPOSAL_REPORT,
    )
    conn = pkg["db"].get_db()
    curator._refresh_pass_completion(conn, evaluator["pass_id"], int(time.time()))
    assert _batch(pkg)["verify_state"] == "pending"
    (pkg["reports_dir"] / evaluator["report_name"]).write_text("tampered", encoding="utf-8")

    curator.run_curator_pass(force=True)

    row = _batch(pkg)
    assert row["verify_state"] == "failed"
    assert row["verify_attempts"] == 1
    assert row["verify_failure"].startswith("verify_report_unprovenanced")


def test_curator_phase_reaches_child_mcp_servers():
    from threadkeeper.adapters.base import CHILD_MCP_ENV_KEYS

    assert "THREADKEEPER_CURATOR_PHASE" in CHILD_MCP_ENV_KEYS
    assert "THREADKEEPER_CURATOR_VERIFY_BATCH" in CHILD_MCP_ENV_KEYS


def test_pinned_lessons_never_count_toward_a_promotion(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, write_origin="shadow_review")
    for title in (
        "curator snapshot protects lesson rollback",
        "curator snapshot keeps lesson evidence",
        "curator snapshot restores lesson recovery",
    ):
        pkg["lessons"].append_lesson(
            title=title, body="snapshot journal procedure", source="shadow",
        )
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO lesson_usage (slug, created_at, pinned) "
        "VALUES ('curator-snapshot-keeps-lesson-evidence', 1, 1)"
    )
    conn.commit()

    detection = pkg["curator"]._analyze_lesson_promotion_candidates(
        list(pkg["lessons"].iter_lessons()),
        pkg["lessons"].lesson_usage_map(conn),
    )

    assert detection.candidates == ()
    assert dict(detection.rejected_by_reason)["pinned_member"] == 1


def test_caliper_creation_context_schedules_check_and_changes_pass_identity(tmp_path, monkeypatch):
    settings = tmp_path / "caliper"
    settings.mkdir()
    monkeypatch.setenv("THREADKEEPER_CURATOR_CALIPER_DIR", str(settings))
    pkg = _bootstrap(tmp_path, monkeypatch)
    _add_skill(pkg, "example-skill")
    curator = pkg["curator"]
    conn = pkg["db"].get_db()
    before = curator._current_inventory_fingerprint(conn)

    assert "[CALIPER_CHECK]" in curator._collect_inventory(conn)[0]
    skill = pkg["skills_dir"] / "example-skill" / "SKILL.md"
    skill.write_text(
        "---\nname: example-skill\ndescription: Example\nmetadata:\n"
        "  threadkeeper-eval-context: User needs to sort entries by workflow state.\n"
        "---\n\nHandle workflow entries.\n"
    )
    assert "[CALIPER_CHECK]" in curator._collect_inventory(conn)[0]
    assert curator._current_inventory_fingerprint(conn) != before


def test_caliper_tool_rejects_unbound_verifier_before_running(tmp_path, monkeypatch):
    from inspect import unwrap

    _bootstrap(tmp_path, monkeypatch, write_origin="curator", spawned_child="1")
    from threadkeeper import curator_skill_eval, curator_snapshots
    from threadkeeper.tools import curator as curator_tools

    snapshot = tmp_path / "snapshots" / "test-pass"
    snapshot.mkdir(parents=True)
    curator_snapshots.write_verify_scope(snapshot, 1, "test-pass", "CHECK example-skill")
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", "test-pass")
    monkeypatch.setenv("THREADKEEPER_CURATOR_PHASE", "verify")
    monkeypatch.setenv("THREADKEEPER_CURATOR_VERIFY_BATCH", "1")
    monkeypatch.setenv("THREADKEEPER_CURATOR_SNAPSHOT_DIR", str(snapshot))

    def fail(*args):
        pytest.fail("an unbound verifier must not run Caliper")

    monkeypatch.setattr(curator_skill_eval, "evaluate", fail)
    tool = curator_tools.curator_evaluate_skill
    assert tool("example-skill") == "ERR memory_access_denied"
    assert unwrap(tool)("example-skill") == "ERR caliper_verifier_not_authorized"


def test_caliper_tool_runs_only_for_its_authorized_skill_and_batch(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    _add_skill(pkg, "example-skill")
    from threadkeeper import curator_skill_eval, curator_snapshots, memory_access
    from threadkeeper.tools import curator as curator_tools

    snapshot = pkg["reports_dir"] / "snapshots" / "test-pass"
    snapshot.mkdir(parents=True)
    curator_snapshots.write_verify_scope(snapshot, 1, "test-pass", "CHECK example-skill")
    _bind_curator_writer(
        pkg, "test-pass", phase="verify", verify_batch=1, snapshot_dir=snapshot,
    )
    conn = pkg["db"].get_db()
    task_id = conn.execute(
        "SELECT id FROM tasks WHERE spawned_cid=? AND ended_at IS NULL", (_FAKE_CID,),
    ).fetchone()["id"]
    token = "test-caliper-writer"
    with memory_access.issuing_grant():
        conn.execute(
            "INSERT INTO child_memory_grants VALUES (?, ?, ?, 'write', '*', 'curator', ?)",
            (_FAKE_CID, task_id, memory_access.token_digest(token), int(time.time())),
        )
    conn.commit()
    monkeypatch.setenv("THREADKEEPER_MEMORY_TOKEN", token)
    monkeypatch.setenv("THREADKEEPER_CURATOR_PASS_ID", "test-pass")
    monkeypatch.setenv("THREADKEEPER_CURATOR_PHASE", "verify")
    monkeypatch.setenv("THREADKEEPER_CURATOR_VERIFY_BATCH", "1")
    monkeypatch.setenv("THREADKEEPER_CURATOR_SNAPSHOT_DIR", str(snapshot))
    monkeypatch.setattr(curator_tools, "SPAWNED_CHILD", True)
    monkeypatch.setattr(curator_snapshots, "WRITE_ORIGIN", "curator")
    monkeypatch.setattr("threadkeeper.tools.skills.WRITE_ORIGIN", "curator")
    calls = []

    def evaluate(connection, name, skill, candidate, scenarios):
        calls.append((name, skill, candidate, scenarios))
        return {"decision": "defer", "reason": "test_runtime_unavailable"}

    monkeypatch.setattr(curator_skill_eval, "evaluate", evaluate)
    tool = curator_tools.curator_evaluate_skill
    assert "outside_verify_scope" in tool("another-skill")
    assert tool("example-skill", batch_index=1, batch_total=2) == (
        "ERR caliper_verifier_not_authorized"
    )
    assert not calls
    assert json.loads(tool("example-skill", scenarios="test cases")) == {
        "decision": "defer", "reason": "test_runtime_unavailable",
    }
    assert calls == [("example-skill", pkg["skills_dir"] / "example-skill", "", "test cases")]


# ── loop wait: a restart must not push the next audit a whole interval ──

def test_not_due_idle_tick_waits_for_the_later_of_cursor_and_slot(
    tmp_path, monkeypatch,
):
    week = 7 * 86400
    pkg = _bootstrap(tmp_path, monkeypatch, interval=str(week))
    from threadkeeper import daemon_state
    conn = pkg["db"].get_db()
    now = int(time.time())
    pkg["curator"]._record_curator_pass(conn, now - 11 * 86400, "endorsed pass_id=p1")
    daemon_state.claim_pass("curator", week, conn=conn, now=now - 3 * 86400)

    wait_s = pkg["curator"]._idle_wait_s("not_due")

    assert 4 * 86400 - 60 <= wait_s <= 4 * 86400


def test_idle_tick_after_a_real_outcome_waits_a_whole_interval(
    tmp_path, monkeypatch,
):
    week = 7 * 86400
    pkg = _bootstrap(tmp_path, monkeypatch, interval=str(week))

    assert pkg["curator"]._idle_wait_s("unchanged_inventory") == week


def _multi_batch_research_pass(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, min_lessons="1", destructive="1",
                     web_research="1", max_concurrent="8")
    for index in range(3):
        _add_skill(pkg, f"research-skill-{index}")
    monkeypatch.setattr(pkg["curator"], "CURATOR_BATCH_MAX_ENTRIES", 1)
    import threadkeeper.tools.spawn as spawn_mod
    captured = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: captured.append(kw) or f"ok task=tk_shared{len(captured)} pid=0",
    )
    return pkg, captured


def test_multiple_skill_batches_share_research_after_resume(tmp_path, monkeypatch):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    conn = pkg["db"].get_db()
    curator.run_curator_pass(force=True)
    rows = conn.execute("SELECT * FROM curator_batches ORDER BY batch_index").fetchall()
    assert len(rows) >= 3
    assert len([item for item in captured if item["role"] == "curator_researcher"]) == 1
    curator.run_curator_pass(force=True)
    assert len(captured) == 1
    _finish_research(pkg)
    curator.run_curator_pass(force=True)
    evaluators = [item for item in captured if item["role"] == "curator"]
    assert len(evaluators) == len(rows)
    for row, evaluator in zip(rows, evaluators):
        assert 'CURATOR_RESEARCH_COMPLETE' in evaluator['prompt']
        assert f'"batch_index": {row["batch_index"]}' in evaluator['prompt']
    assert len([item for item in captured if item["role"] == "curator_researcher"]) == 1


def test_shared_research_has_one_retry_budget(tmp_path, monkeypatch):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    for _ in range(curator.CURATOR_BATCH_MAX_ATTEMPTS):
        curator.run_curator_pass(force=True)
        _finish_research(pkg, write=False)
    curator.run_curator_pass(force=True)
    researchers = [item for item in captured if item["role"] == "curator_researcher"]
    evaluators = [item for item in captured if item["role"] == "curator"]
    assert len(researchers) == curator.CURATOR_BATCH_MAX_ATTEMPTS
    assert len(evaluators) >= 3
    assert all("RESEARCH UNAVAILABLE" in item["prompt"] for item in evaluators)
    assert all("ADVISORY MODE" in item["prompt"] for item in evaluators)


@pytest.mark.parametrize("damage", ["missing", "changed", "wrong_pass", "missing_provenance", "missing_batch_grant"])
def test_shared_research_and_batch_grant_fail_closed(tmp_path, monkeypatch, damage):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    conn = pkg["db"].get_db()
    curator.run_curator_pass(force=True)
    _finish_research(pkg)
    pass_row = conn.execute("SELECT * FROM curator_passes").fetchone()
    pass_id, total = pass_row["pass_id"], pass_row["expected_batches"]
    curator._refresh_research_phase(conn, pass_id, total, int(time.time()))
    owner = curator._shared_research_row(conn, pass_id)
    assert owner["research_state"] == "complete"
    auth = curator.curator_research_authorization(conn, pass_id, owner["batch_index"], total)
    target = pkg["reports_dir"] / auth["research_name"]
    if damage == "missing":
        target.unlink()
    elif damage == "changed":
        target.write_text(target.read_text().replace("evidence", "altered"))
    elif damage == "wrong_pass":
        data = json.loads(target.read_text())
        data["pass_id"] = "other-pass"
        target.write_text(json.dumps(data))
    elif damage == "missing_provenance":
        conn.execute("DELETE FROM events WHERE kind=?", (curator.CURATOR_RESEARCH_PROVENANCE_KIND,))
    else:
        second = conn.execute("SELECT * FROM curator_batches ORDER BY batch_index LIMIT 1 OFFSET 1").fetchone()
        auth2 = curator.curator_research_authorization(conn, pass_id, second["batch_index"], total)
        conn.execute("DELETE FROM events WHERE kind=? AND summary=?", (
            curator.CURATOR_RESEARCH_AUTHORIZATION_KIND,
            json.dumps(auth2, sort_keys=True, separators=(",", ":")),
        ))
    conn.commit()
    curator.run_curator_pass(force=True)
    evaluators = [item for item in captured if item["role"] == "curator"]
    assert len(evaluators) >= 3
    advisory = [item for item in evaluators if "ADVISORY MODE" in item["prompt"]]
    assert len(advisory) == (1 if damage == "missing_batch_grant" else len(evaluators))
    assert len([item for item in captured if item["role"] == "curator_researcher"]) == 1


def test_shared_research_survives_process_restart(tmp_path, monkeypatch):
    import subprocess

    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    _finish_research(pkg)
    script = '''
import json
from threadkeeper import curator
calls = []
def fake_spawn(*args, **kwargs):
    calls.append(kwargs["role"])
    return f"ok task=tk_restart{len(calls)} pid=0"
curator._spawn_batch_child = fake_spawn
curator.run_curator_pass(force=True)
print(json.dumps(calls))
'''
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])},
    )
    assert result.returncode == 0, result.stderr
    calls = json.loads(result.stdout.strip().splitlines()[-1])
    assert len(calls) >= 3
    assert set(calls) == {"curator"}, result.stderr
    assert len(captured) == 1


def test_concurrent_advancement_starts_only_one_shared_researcher(tmp_path, monkeypatch):
    import threading

    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    entered, release = threading.Event(), threading.Event()
    import threadkeeper.tools.spawn as spawn_mod

    def blocked_spawn(**kwargs):
        captured.append(kwargs)
        entered.set()
        assert release.wait(10)
        return "ok task=tk_shared_concurrent pid=0"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", blocked_spawn)
    results = []
    worker = threading.Thread(target=lambda: results.append(curator.run_curator_pass(force=True)))
    worker.start()
    try:
        assert entered.wait(10)
        competing = curator.run_curator_pass(force=True)
        assert "single-flight" in competing
    finally:
        release.set()
        worker.join(timeout=10)
    assert not worker.is_alive()
    assert len(results) == 1
    assert len(captured) == 1
    assert captured[0]["role"] == "curator_researcher"
    _finish_research(pkg)
    monkeypatch.setattr(spawn_mod, "_spawn_impl", lambda **kw: captured.append(kw) or f"ok task=tk_next{len(captured)} pid=0")
    curator.run_curator_pass(force=True)
    assert len([item for item in captured if item["role"] == "curator_researcher"]) == 1


def test_lesson_batch_evaluates_while_shared_research_runs(tmp_path, monkeypatch):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    pkg["lessons"].append_lesson(title="independent lesson", body="body", source="shadow")
    curator = pkg["curator"]
    curator.run_curator_pass(force=True)
    researchers = [item for item in captured if item["role"] == "curator_researcher"]
    evaluators = [item for item in captured if item["role"] == "curator"]
    assert len(researchers) == 1
    assert len(evaluators) == 1
    assert "NO WEB RESEARCH FOR THIS BATCH" in evaluators[0]["prompt"]
    status = curator.curator_pass_status(pkg["db"].get_db())
    assert status["shared_research"] == "running"
    assert status["running"] == 1


def test_restart_recovers_research_launched_before_batch_record(tmp_path, monkeypatch):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator, conn = pkg["curator"], pkg["db"].get_db()
    curator.run_curator_pass(force=True)
    _finish_research(pkg)
    owner = curator._shared_research_row(conn, conn.execute("SELECT pass_id FROM curator_passes").fetchone()[0])
    total = conn.execute("SELECT expected_batches FROM curator_passes").fetchone()[0]
    launch = curator._new_curator_launch(
        owner["pass_id"], None, owner["batch_index"], total,
        role="curator_researcher", write_origin="curator_research", phase="research",
    )
    conn.execute("UPDATE tasks SET spawned_cid=?, role=?, write_origin=? WHERE id=?", (
        _FAKE_CID, "curator_researcher", "curator_research", owner["research_task_id"],
    ))
    curator._record_curator_child_launch(conn, launch, owner["research_task_id"], _FAKE_CID)
    conn.execute("UPDATE curator_batches SET research_state='pending', research_task_id=NULL, "
                 "research_attempts=0 WHERE pass_id=? AND batch_index=?",
                 (owner["pass_id"], owner["batch_index"]))
    conn.commit()
    curator.run_curator_pass(force=True)
    assert len([item for item in captured if item["role"] == "curator_researcher"]) == 1
    assert len([item for item in captured if item["role"] == "curator"]) >= 3


def test_failed_launch_recovery_does_not_repeat_an_old_task(tmp_path, monkeypatch):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator, conn = pkg["curator"], pkg["db"].get_db()
    curator.run_curator_pass(force=True)
    _finish_research(pkg, write=False)
    owner = curator._shared_research_row(conn, conn.execute("SELECT pass_id FROM curator_passes").fetchone()[0])
    total = conn.execute("SELECT expected_batches FROM curator_passes").fetchone()[0]
    launch = curator._new_curator_launch(
        owner["pass_id"], None, owner["batch_index"], total,
        role="curator_researcher", write_origin="curator_research", phase="research",
    )
    conn.execute("UPDATE tasks SET spawned_cid=?, role=?, write_origin=? WHERE id=?", (
        _FAKE_CID, "curator_researcher", "curator_research", owner["research_task_id"],
    ))
    curator._record_curator_child_launch(conn, launch, owner["research_task_id"], _FAKE_CID)
    conn.commit()
    curator._refresh_research_phase(conn, owner["pass_id"], total, int(time.time()))
    curator._mark_batch_refused(
        conn, owner["pass_id"], owner["batch_index"], "spawn failed",
        counts_attempt=True, now=int(time.time()), phase="research",
    )
    curator.run_curator_pass(force=True)
    owner = curator._shared_research_row(conn, owner["pass_id"])
    assert owner["research_attempts"] == 3
    assert len([item for item in captured if item["role"] == "curator_researcher"]) == 2


def test_curator_review_status_shows_shared_research(tmp_path, monkeypatch):
    pkg, _ = _multi_batch_research_pass(tmp_path, monkeypatch)
    pkg["curator"].run_curator_pass(force=True)
    from threadkeeper.tools.curator import curator_review_status
    assert "shared_research=running" in curator_review_status()


def test_usage_limit_researcher_exit_keeps_the_shared_research_budget(
    tmp_path, monkeypatch,
):
    pkg, captured = _multi_batch_research_pass(tmp_path, monkeypatch)
    curator = pkg["curator"]
    conn = pkg["db"].get_db()
    curator.run_curator_pass(force=True)
    owner = conn.execute(
        "SELECT * FROM curator_batches WHERE research_state='running'"
    ).fetchone()
    _end_child_with_log(pkg, owner["research_task_id"], _CLAUDE_LIMIT_RESULT)

    paused = curator.run_curator_pass(force=True)

    owner = conn.execute(
        "SELECT * FROM curator_batches WHERE batch_index=?", (owner["batch_index"],),
    ).fetchone()
    assert paused.startswith("curator_paused pass_id="), paused
    assert (owner["research_state"], owner["research_attempts"], owner["research_failure"]) == (
        "pending", 0, "usage_limit",
    )
    assert len(captured) == 1

    still_paused = curator.run_curator_pass(force=True)

    owner = conn.execute(
        "SELECT * FROM curator_batches WHERE batch_index=?", (owner["batch_index"],),
    ).fetchone()
    assert still_paused.startswith("curator_paused pass_id="), still_paused
    assert (owner["research_state"], owner["research_attempts"]) == ("pending", 0)
    assert len(captured) == 1
