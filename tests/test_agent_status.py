from __future__ import annotations

import json
import os
import time

import pytest


_FAKE_CID = "33334444-5555-6666-7777-888899990000"


def _tool(pkg, name):
    return pkg["mcp"]._tool_manager._tools[name].fn


def _txt(res):
    """Text payload from a tool result (str or CallToolResult, #67)."""
    if isinstance(res, str):
        return res
    return "\n".join(
        c.text for c in res.content if getattr(c, "type", None) == "text"
    )


def _insert_task(pkg, task_id: str, prompt: str, rss_mb: int = 0, role: str = ""):
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, rss_kb, rss_updated_at, role) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            task_id,
            os.getpid(),
            _FAKE_CID,
            f"child-{task_id}",
            "/tmp",
            prompt,
            now - 65,
            None,
            rss_mb * 1024,
            now,
            role,
        ),
    )
    conn.commit()


def _insert_completed_task(pkg, task_id: str, prompt: str, log_text: str, role: str = ""):
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, return_code, rss_kb, rss_updated_at, role) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            task_id,
            os.getpid(),
            _FAKE_CID,
            f"child-{task_id}",
            "/tmp",
            prompt,
            now - 120,
            now - 5,
            0,
            0,
            now,
            role,
        ),
    )
    pkg["config"].TASK_LOG_DIR.mkdir(parents=True, exist_ok=True)
    (pkg["config"].TASK_LOG_DIR / f"{task_id}.log").write_text(log_text)
    conn.commit()


def test_agent_status_snapshot_reports_running_agents(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    _insert_task(
        pkg,
        "tk_review",
        "You are a CANDIDATE REVIEWER for thread-keeper's extract queue.\n\n"
        "Review pending candidates.",
        rss_mb=386,
    )
    _insert_task(pkg, "tk_generic", "Build a compact menu-bar status app.", rss_mb=42)

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    assert snap["running_count"] == 2
    assert snap["total_rss_mb"] == 428
    by_id = {a["task_id"]: a for a in snap["agents"]}
    assert by_id["tk_review"]["name"] == "candidate_reviewer"
    assert "Reviews extracted conversation candidates" in by_id["tk_review"][
        "description"
    ]
    assert by_id["tk_review"]["status"] == "running"
    assert by_id["tk_review"]["elapsed"] == "1m"
    assert by_id["tk_generic"]["name"] == "child-tk"
    assert by_id["tk_generic"]["description"].startswith("Spawned child task")
    by_loop = {loop["id"]: loop for loop in snap["loops"]}
    assert "auto_update" in by_loop
    assert "daily updates" in by_loop["auto_update"]["description"]
    assert "Reviews extracted conversation candidates" in by_loop[
        "candidate_reviewer"
    ]["description"]
    assert by_loop["candidate_reviewer"]["status"] == "running"
    assert by_loop["candidate_reviewer"]["running_agent_count"] == 1
    assert by_loop["candidate_reviewer"]["rss_mb"] == 386
    assert by_loop["extract"]["status"] == "off"
    assert all(loop["description"] for loop in snap["loops"])


def test_agent_status_orders_active_loops_first(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].INGEST_INTERVAL_S = 3600
    pkg["config"].CANDIDATE_REVIEW_INTERVAL_S = 3600
    pkg["config"].CANDIDATE_REVIEW_MIN = 1
    _insert_task(
        pkg,
        "tk_shadow",
        "You are a SHADOW LEARNING OBSERVER for thread-keeper.\n\n"
        "Scan recent dialog for durable lessons.",
        rss_mb=300,
    )
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO extract_candidates "
        "(kind, content, status, created_at) VALUES "
        "('note', 'pending candidate', 'pending', ?)",
        (int(time.time()),),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop_ids = [loop["id"] for loop in snap["loops"]]
    statuses = [loop["status"] for loop in snap["loops"]]

    assert loop_ids[:3] == ["shadow_review", "candidate_reviewer", "ingest"]
    assert statuses[:3] == ["running", "ready", "idle"]
    assert statuses == sorted(statuses, key={
        "running": 0,
        "ready": 1,
        "idle": 2,
        "off": 3,
    }.get)


def test_agent_status_evolve_applier_ready_when_promoted_queue_exists(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].EVOLVE_APPLY_INTERVAL_S = 604800
    import threadkeeper.agent_status as status_mod
    import threadkeeper.evolve_applier as applier_mod

    status_mod._APPLIER_PR_CACHE.update({"at": 0, "count": 0})
    status_mod._ISSUE_BACKLOG_CACHE.update({"at": 0, "count": 0})
    monkeypatch.setattr(
        applier_mod, "_applier_pr_queue",
        lambda repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        applier_mod, "_fetch_open_issues",
        lambda repo_root=None: ([], ""),
    )
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO evolve (suggestion, rationale, applied, created_at, status) "
        "VALUES ('score verbatim by reuse', 'promoted by reviewer', 0, ?, 'promoted')",
        (int(time.time()),),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["evolve_apply"]
    assert loop["enabled"] is True
    assert loop["backlog_count"] == 1
    assert loop["backlog_label"] == "apply work items"
    assert loop["status"] == "ready"


def test_agent_status_evolve_applier_ready_when_curator_report_exists(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].EVOLVE_APPLY_INTERVAL_S = 604800
    import threadkeeper.agent_status as status_mod
    import threadkeeper.evolve_applier as applier_mod

    status_mod._APPLIER_PR_CACHE.update({"at": 0, "count": 0})
    status_mod._ISSUE_BACKLOG_CACHE.update({"at": 0, "count": 0})
    monkeypatch.setattr(
        applier_mod, "_applier_pr_queue",
        lambda repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        applier_mod, "_fetch_open_issues",
        lambda repo_root=None: ([], ""),
    )
    reports_dir = pkg["tmp"] / "curator"
    reports_dir.mkdir()
    pkg["config"].CURATOR_REPORTS_DIR = reports_dir
    report = reports_dir / "REPORT-20260611T120000.md"
    report.write_text(
        "# report\n\nPATCH: stale-skill\n\nCURATOR_PASS_COMPLETE\n",
        encoding="utf-8",
    )
    conn = pkg["db"].get_db()
    sid = pkg["identity"]._ensure_session(conn)
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            sid,
            applier_mod.CURATOR_REPORT_PROVENANCE_KIND,
            str(report.resolve()),
            "pass_id=test sha256="
            + applier_mod.curator_report_sha256(report.read_text()),
            int(time.time()),
        ),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["evolve_apply"]
    assert loop["backlog_count"] == 1
    assert loop["backlog_label"] == "apply work items"
    assert loop["status"] == "ready"


def test_agent_status_evolve_applier_ready_when_roadmap_issue_exists(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].EVOLVE_APPLY_INTERVAL_S = 604800
    import threadkeeper.agent_status as status_mod
    import threadkeeper.evolve_applier as applier_mod

    status_mod._ISSUE_BACKLOG_CACHE.update({"at": 0, "count": 0})
    status_mod._APPLIER_PR_CACHE.update({"at": 0, "count": 0})
    monkeypatch.setattr(
        applier_mod, "_applier_pr_queue",
        lambda repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        applier_mod, "_fetch_open_issues",
        lambda repo_root=None: (
            [{
                "number": 6,
                "title": "Telemetry dashboard",
                "labels": [{"name": "roadmap"}],
                "body": "Need counters",
                "url": "https://github.com/o/r/issues/6",
                "authorAssociation": "OWNER",
            }],
            "",
        ),
    )
    monkeypatch.setattr(
        applier_mod, "_fetch_issue_comments",
        lambda issue_number, repo_root=None: ([], ""),
    )

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["evolve_apply"]
    assert loop["backlog_count"] == 1
    assert loop["status"] == "ready"


def test_agent_status_evolve_applier_ready_when_applier_pr_work_exists(
    mp_with_cid, monkeypatch,
):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].EVOLVE_APPLY_INTERVAL_S = 604800
    import threadkeeper.agent_status as status_mod
    import threadkeeper.evolve_applier as applier_mod

    status_mod._APPLIER_PR_CACHE.update({"at": 0, "count": 0})
    status_mod._ISSUE_BACKLOG_CACHE.update({"at": 0, "count": 0})

    def _pr(number, state, mergeable="MERGEABLE", author="po4erk91"):
        return {
            "number": number,
            "title": f"PR {number}",
            "headRefName": f"roadmap/issue-{number}-x-aaaaaa",
            "isCrossRepository": False,
            "headRefOid": f"{number:040x}",
            "baseRefName": "main",
            "mergeStateStatus": state,
            "mergeable": mergeable,
            "author": {"login": author},
        }

    monkeypatch.setattr(
        applier_mod, "_fetch_open_prs",
        lambda repo_root=None: (
            [
                _pr(44, "DIRTY", "CONFLICTING"),
                # Landing work counts too; a PR waiting on CI does not, and
                # neither does another account's PR.
                _pr(45, "BEHIND"),
                _pr(46, "CLEAN"),
                _pr(47, "BLOCKED"),
                _pr(48, "CLEAN", author="collaborator"),
            ],
            "",
        ),
    )
    monkeypatch.setattr(
        applier_mod, "_gh_viewer_login",
        lambda repo_root=None: ("po4erk91", ""),
    )
    monkeypatch.setattr(
        applier_mod, "_fetch_open_issues",
        lambda repo_root=None: ([], ""),
    )

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["evolve_apply"]
    assert loop["backlog_count"] == 3
    assert loop["backlog_label"] == "apply work items"
    assert loop["status"] == "ready"


def test_agent_status_reports_github_budget_cooldown(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    conn = pkg["db"].get_db()
    import threadkeeper.github_budget as gb
    now = int(time.time())
    conn.execute(
        "INSERT INTO github_rate_budget "
        "(account, remaining, reset_at, cooldown_until, backoff_attempts, "
        "last_status, last_reason, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (
            gb.github_account_key(),
            0,
            now + 600,
            now + 300,
            2,
            403,
            "secondary_rate_limit",
            now,
        ),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot, format_agent_status

    snap = agent_status_snapshot(refresh=False)

    assert snap["github_budget"]["cooldown_active"] is True
    assert snap["github_budget"]["cooldown_left_s"] > 0
    text = format_agent_status(snap)
    assert "github_budget=cooldown" in text
    assert "secondary_rate_limit" in text


def test_agent_status_evolve_reviewer_ready_when_due_without_legacy_backlog(
    mp_with_cid,
):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].EVOLVE_REVIEW_INTERVAL_S = 604800

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["evolve_review"]
    assert loop["backlog_count"] == 0
    assert loop["backlog_label"] == "legacy pending suggestions"
    assert loop["status"] == "ready"


def test_agent_status_evolve_applier_prefers_completion_event(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].EVOLVE_APPLY_INTERVAL_S = 604800
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_apply_pass', ?, ?, ?)",
        (_FAKE_CID, str(now - 120), "applier_running n=2", now - 120),
    )
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'curator_report_applied', ?, ?, ?)",
        (
            _FAKE_CID,
            "/tmp/REPORT.md",
            "Applied 4 lesson consolidations",
            now - 5,
        ),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["evolve_apply"]
    assert loop["last_summary"] == "Applied 4 lesson consolidations"
    assert loop["work"] == "Applied 4 lesson consolidations"


def test_agent_status_err_pass_does_not_refresh_success_clock(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.executemany(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_apply_pass', ?, ?, ?)",
        [
            (_FAKE_CID, str(now - 7200), "no_apply_work", now - 7200),
            (
                _FAKE_CID,
                str(now - 60),
                "ERR evolve_repo_refresh_blocked_dirty",
                now - 60,
            ),
        ],
    )
    conn.commit()

    from threadkeeper.agent_status import _last_successful_pass

    success = _last_successful_pass(conn, "evolve_apply_pass", now)

    assert success["summary"] == "no_apply_work"
    assert success["at"] == now - 7200
    assert success["age_s"] == 7200


def test_agent_status_probe_backlog_counts_only_due_objective_probes(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].PROBE_INTERVAL_S = 1800
    pkg["config"].PROBE_COOLDOWN_S = 86400
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.executemany(
        "INSERT INTO probes "
        "(id, category, prompt, expected_pattern, grader, enabled, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        [
            ("P_due", "date_arithmetic", "task", "42", "regex", 1, now),
            ("P_recent", "count_long_context", "task", "9", "regex", 1, now),
            ("P_manual", "detect_contradiction", "task", None, "manual", 1, now),
            ("P_no_key", "preserve_list_order", "task", None, "exact", 1, now),
        ],
    )
    conn.execute(
        "INSERT INTO probe_results "
        "(probe_id, category, success, created_at) VALUES (?,?,?,?)",
        ("P_recent", "count_long_context", 1, now - 3600),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["probe"]
    assert loop["backlog_count"] == 1
    assert loop["backlog_label"] == "due probes"
    assert loop["ready_backlog_min"] == 1
    assert loop["status"] == "ready"


def test_agent_status_recent_results_for_useful_completed_tasks(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    _insert_completed_task(
        pkg,
        "tk_review_done",
        "You are a CANDIDATE REVIEWER for thread-keeper's extract queue.",
        "noise\nProcessed 2 candidates into durable notes.\n",
    )

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)

    assert snap["recent_results"][0]["task_id"] == "tk_review_done"
    assert snap["recent_results"][0]["loop_id"] == "candidate_reviewer"
    assert snap["recent_results"][0]["summary"] == (
        "Processed 2 candidates into durable notes."
    )
    assert snap["recent_results"][0]["notify"] is False


@pytest.mark.parametrize("poll,skill,lesson", [
    (30, True, True), (30, True, False), (30, False, True), (0, True, True),
])
def test_materialization_results_name_actual_writes(mp_with_cid, poll, skill, lesson):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].NOTIFY_POLL_S = poll
    pkg["config"].NOTIFY_SKILL_MATERIALIZED = skill
    pkg["config"].NOTIFY_LESSON = lesson
    result = _txt(_tool(pkg, "skill_manage")(
        action="create", name="api-contract-testing",
        description="Test API contracts.", content="# API contract testing\n\nUse schemas.",
    ))
    assert result.startswith("ok"), result
    result = _txt(_tool(pkg, "lesson_append")(
        title="Verify state transitions", body="Assert the state after the action.",
        source="T1",
    ))
    assert result.startswith("ok"), result
    _insert_completed_task(pkg, "tk_generic_done",
                           "You are a CANDIDATE REVIEWER for thread-keeper's extract queue.",
                           "Processed 2 candidates into durable notes.\n")

    from threadkeeper.agent_status import agent_status_snapshot

    items = agent_status_snapshot(refresh=False)["recent_results"]
    by_role = {item["role"]: item for item in items}
    assert by_role["skill"]["summary"] == "API contract testing"
    assert by_role["lesson"]["summary"] == "Verify state transitions"
    assert by_role["skill"]["notify"] is bool(poll and skill)
    assert by_role["lesson"]["notify"] is bool(poll and lesson)
    assert by_role["candidate_reviewer"]["notify"] is False
    assert all(item["id"].startswith("materialization:")
               for item in items if item["role"] in ("skill", "lesson"))


def test_recent_results_sanitize_child_log_excerpts(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    github_token = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
    bearer = "abcdefghijklmnopqrstuvwxyz012345"
    private_path = "/Users/alice/private/notes.md"
    _insert_completed_task(
        pkg,
        "tk_review_sanitized",
        "You are a CANDIDATE REVIEWER for thread-keeper's extract queue.",
        "Processed 2 candidates into durable notes. "
        f"Authorization: Bearer {bearer} API_KEY=topsecretvalue "
        f"token={github_token} report={private_path}\n",
    )

    from threadkeeper.agent_status import agent_status_snapshot

    summary = agent_status_snapshot(refresh=False)["recent_results"][0]["summary"]
    assert "Processed 2 candidates into durable notes." in summary
    assert "[REDACTED_SECRET]" in summary
    assert "[REDACTED_HOME_PATH]" in summary
    assert github_token not in summary
    assert bearer not in summary
    assert "topsecretvalue" not in summary
    assert private_path not in summary


def test_agent_status_mcp_json_output(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    _insert_task(pkg, "tk_status", "Build a compact menu-bar status app.", rss_mb=100)

    raw = _txt(_tool(pkg, "agent_status")(json_output=True, refresh=False))
    data = json.loads(raw)
    assert data["running_count"] == 1
    assert "loops" in data
    assert data["agents"][0]["task_id"] == "tk_status"
    assert data["agents"][0]["rss_mb"] == 100


def test_agent_memory_cleanup_runs_guard_and_orphan_cleanup(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status, memory_guard, process_health

    _insert_task(pkg, "tk_status", "Build a compact menu-bar status app.", rss_mb=100)
    calls = []
    monkeypatch.setattr(agent_status, "_refresh_rss", lambda conn: calls.append("refresh"))
    monkeypatch.setattr(
        memory_guard,
        "request_reclaim",
        lambda reason: calls.append(("trim", reason)) or {
            "requested": [11, 22],
            "count": 2,
            "reason": reason,
        },
    )
    monkeypatch.setattr(
        memory_guard,
        "check_once",
        lambda dry_run, notify: calls.append(("guard", dry_run, notify)) or {
            "warn": [{}],
            "kill": [{}],
            "killed": [33],
            "retired": [44],
            "failed": [],
            "aggregate": {"warn": True, "rss_mb": 2048},
            "reclaim_requests": {"count": 1, "requested": [55]},
            "local_reclaim": {
                "before_mb": 1500,
                "after_mb": 900,
                "freed_mb": 600,
            },
            "handled_controls": [],
        },
    )
    monkeypatch.setattr(
        process_health,
        "cleanup",
        lambda dry_run, force: calls.append(("orphans", dry_run, force)) or {
            "orphans": [{"pid": 66}],
            "killed": [66],
            "failed": [],
        },
    )

    result = agent_status.memory_cleanup(dry_run=False, force=True)
    text = agent_status.format_memory_cleanup(result)

    assert result["peer_trim_requested"]["count"] == 2
    assert result["guard"]["killed"] == [33]
    assert result["guard"]["retired"] == [44]
    assert result["orphans"]["killed"] == [66]
    assert ("guard", False, False) in calls
    assert ("orphans", False, True) in calls
    assert "local_reclaim before=1500MB after=900MB freed=600MB" in text


def test_agent_memory_cleanup_dry_run_does_not_request_peer_trim(
    mp_with_cid,
    monkeypatch,
):
    mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status, memory_guard, process_health

    calls = []
    monkeypatch.setattr(agent_status, "_refresh_rss", lambda conn: None)
    monkeypatch.setattr(
        memory_guard,
        "request_reclaim",
        lambda reason: calls.append(("trim", reason)) or {
            "requested": [11],
            "count": 1,
            "reason": reason,
        },
    )
    monkeypatch.setattr(
        memory_guard,
        "check_once",
        lambda dry_run, notify: {
            "warn": [],
            "kill": [],
            "killed": [],
            "retired": [],
            "failed": [],
            "aggregate": {},
            "reclaim_requests": {},
            "local_reclaim": None,
            "handled_controls": [],
        },
    )
    monkeypatch.setattr(
        process_health,
        "cleanup",
        lambda dry_run, force: {"orphans": [], "killed": [], "failed": []},
    )

    result = agent_status.memory_cleanup(dry_run=True)

    assert result["dry_run"] is True
    assert result["peer_trim_requested"]["count"] == 0
    assert calls == []


def test_agent_memory_cleanup_tool_json_output(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status as agent_status_mod

    monkeypatch.setattr(
        "threadkeeper.tools.agent_status.memory_cleanup",
        lambda dry_run, force: {
            "dry_run": dry_run,
            "force": force,
            "before": {"running_count": 0, "child_rss_mb": 0},
            "after": {"running_count": 0, "child_rss_mb": 0},
            "peer_trim_requested": {"requested": [], "count": 0},
            "guard": {
                "warn": 0,
                "kill": 0,
                "killed": [],
                "retired": [],
                "failed": [],
                "local_reclaim": None,
            },
            "orphans": {"count": 0, "killed": [], "failed": []},
        },
    )

    raw = _tool(pkg, "agent_memory_cleanup")(
        json_output=True,
        dry_run=True,
        force=True,
    )
    data = json.loads(raw)

    assert data["dry_run"] is True
    assert data["force"] is True
    assert agent_status_mod.format_memory_cleanup(data).startswith("dry_run:")


def test_agent_status_text_output(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    _insert_task(pkg, "tk_status", "Build a compact menu-bar status app.", rss_mb=100)

    txt = _txt(_tool(pkg, "agent_status")(json_output=False, refresh=False))
    assert "loops enabled=" in txt
    assert "Candidate reviewer" in txt
    assert "agents=1" in txt
    assert "rss_total=100MB" in txt
    assert "desc=" in txt
    assert "Build a compact menu-bar status app." in txt


def test_agent_status_ready_only_when_due(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    pkg["config"].CANDIDATE_REVIEW_INTERVAL_S = 3600
    pkg["config"].CANDIDATE_REVIEW_MIN = 3
    conn = pkg["db"].get_db()
    now = int(time.time())
    for i in range(3):
        conn.execute(
            "INSERT INTO extract_candidates "
            "(kind, content, status, created_at) VALUES "
            "('note', ?, 'pending', ?)",
            (f"candidate {i}", now),
        )
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES ('s', 'candidate_review_pass', ?, 'below_threshold n=1', ?)",
        (str(now), now),
    )
    conn.commit()

    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    loop = {l["id"]: l for l in snap["loops"]}["candidate_reviewer"]
    assert loop["backlog_count"] == 3
    assert loop["status"] == "idle"


def test_is_result_line_ignores_prompt_echo_lines(mp_with_cid):
    mp_with_cid(_FAKE_CID)
    from threadkeeper.agent_status import _is_result_line

    # Prompt formatting echoed into the child log must never surface as a
    # completed result (this exact line reached menu-bar notifications live).
    assert not _is_result_line(
        "d. Output `MATERIALIZED: <slug-or-skill>` on success."
    )
    assert not _is_result_line(
        "   4. Output `MATERIALIZED: <slug-or-skill>` on success."
    )
    assert not _is_result_line(
        "After any materialization, call mark_skill_materialized("
        "thread_id, skill_path_or_lessons_md) to close the loop."
    )
    # Genuine child verdicts still surface.
    assert _is_result_line("MATERIALIZED: cross-language-matching-lessons")
    assert _is_result_line("Processed 2 candidates into durable notes.")
    assert _is_result_line(
        "Materialized skill e2e-fresh-install-per-suite with a new section."
    )


def _insert_failed_task(pkg, task_id, prompt, log_text, role="curator"):
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, return_code, role, chosen_cli, rss_kb, "
        "rss_updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            task_id, os.getpid(), _FAKE_CID, f"child-{task_id}", "/tmp",
            prompt, now - 30, now - 5, 1, role, "claude", 0, now,
        ),
    )
    pkg["config"].TASK_LOG_DIR.mkdir(parents=True, exist_ok=True)
    (pkg["config"].TASK_LOG_DIR / f"{task_id}.log").write_text(log_text)
    conn.commit()


def test_recent_failures_surfaces_dead_child_with_reason(mp_with_cid, monkeypatch):
    # A spawned child that died non-zero (subscription-exhausted-mid-run) must
    # surface in recent_failures with the log-tail reason and notify=True when
    # notifications are enabled (NOTIFY_POLL_S>0, NOTIFY_LOOP_FAILURE default on).
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")
    pkg = mp_with_cid(_FAKE_CID)
    _insert_failed_task(
        pkg,
        "tk_deadchild",
        "You are the CURATOR for thread-keeper.\n\nCurate memory.",
        "starting run\nCredit balance is too low to run this model\n",
    )
    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    fails = {f["task_id"]: f for f in snap["recent_failures"]}
    assert "tk_deadchild" in fails
    item = fails["tk_deadchild"]
    assert item["kind"] == "failure"
    assert item["notify"] is True
    assert "credit" in item["summary"].lower()
    # A live failure never leaks into the positive recent_results feed.
    assert all(r["task_id"] != "tk_deadchild" for r in snap["recent_results"])


def test_recent_failures_sanitize_child_log_excerpts(mp_with_cid, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")
    pkg = mp_with_cid(_FAKE_CID)
    github_token = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
    bearer = "abcdefghijklmnopqrstuvwxyz012345"
    private_path = "/Users/alice/private/error.log"
    _insert_failed_task(
        pkg,
        "tk_deadchild-sanitized",
        "You are the CURATOR for thread-keeper.\n\nCurate memory.",
        "starting run\n"
        f"Connection failed: Authorization: Bearer {bearer} "
        f"API_KEY=topsecretvalue token={github_token} path={private_path}\n",
    )

    from threadkeeper.agent_status import agent_status_snapshot

    failures = {
        f["task_id"]: f
        for f in agent_status_snapshot(refresh=False)["recent_failures"]
    }
    summary = failures["tk_deadchild-sanitized"]["summary"]
    assert "Connection failed" in summary
    assert "[REDACTED_SECRET]" in summary
    assert "[REDACTED_HOME_PATH]" in summary
    assert github_token not in summary
    assert bearer not in summary
    assert "topsecretvalue" not in summary
    assert private_path not in summary


def test_recent_failures_notify_flag_off_when_toggle_disabled(
    mp_with_cid, monkeypatch
):
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")     # master gate on
    monkeypatch.setenv("THREADKEEPER_NOTIFY_LOOP_FAILURE", "false")
    pkg = mp_with_cid(_FAKE_CID)  # factory re-imports fresh → reads the env
    _insert_failed_task(
        pkg,
        "tk_deadchild2",
        "You are the CURATOR for thread-keeper.\n\nCurate memory.",
        "boom\nspawn_error token_budget_exceeded\n",
    )
    from threadkeeper.agent_status import agent_status_snapshot

    snap = agent_status_snapshot(refresh=False)
    fails = {f["task_id"]: f for f in snap["recent_failures"]}
    assert "tk_deadchild2" in fails                 # still listed in the menu
    assert fails["tk_deadchild2"]["notify"] is False  # but no banner posted


def test_agent_status_tool_default_read_does_not_enforce_lifecycle(
    fresh_mp, monkeypatch
):
    pkg = fresh_mp
    _insert_task(pkg, "tk_overdue", "Build a compact menu-bar status app.")
    conn = pkg["db"].get_db()
    conn.execute(
        "UPDATE tasks SET started_at=? WHERE id=?",
        (int(time.time()) - 10000, "tk_overdue"),
    )
    conn.commit()

    import threadkeeper.spawn_budget as sb

    reap_calls: list = []
    respawn_calls: list = []
    monkeypatch.setattr(
        sb, "_reap_timed_out",
        lambda conn, row, now: reap_calls.append(row["id"]) or True,
    )
    monkeypatch.setattr(
        sb, "_respawn_timed_out",
        lambda conn, row, age: respawn_calls.append(row["id"]),
    )

    result = _txt(_tool(pkg, "agent_status")())

    assert reap_calls == []
    assert respawn_calls == []
    row = conn.execute(
        "SELECT ended_at, return_code FROM tasks WHERE id='tk_overdue'"
    ).fetchone()
    assert row["ended_at"] is None
    assert row["return_code"] is None
    count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    assert count == 1
    assert "tk_overdue" in result or "agents=1" in result


@pytest.mark.parametrize("role,prompt,expected_role,loop_id,label", [
    ("evolve_applier", "Reworded work for a CURATOR", "evolve_applier", "evolve_apply", "Evolve applier"),
    ("extract", "An ordinary instruction", "extract", "extract", "Extract"),
    ("custom_role", "Work for a CURATOR", "custom_role", "", "custom_role"),
    ("", "You are a CANDIDATE REVIEWER", "candidate_reviewer", "candidate_reviewer", "Candidate reviewer"),
    ("", "ordinary task", "", "", "child"),
])
def test_task_role_is_consistent_across_status_and_notifications(
    mp_with_cid, monkeypatch, role, prompt, expected_role, loop_id, label
):
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")
    pkg = mp_with_cid(_FAKE_CID)
    _insert_task(pkg, "running", prompt, role=role)
    _insert_completed_task(pkg, "success", prompt, "Processed 2 candidates into durable notes.\n", role=role)
    _insert_failed_task(pkg, "failure", prompt, "A concrete failure occurred.\n", role=role)
    from threadkeeper.agent_status import agent_status_snapshot, format_agent_status
    from threadkeeper.notify import _scan_dead_children

    snapshot = agent_status_snapshot(refresh=False)
    running = next(a for a in snapshot["agents"] if a["task_id"] == "running")
    success = next(r for r in snapshot["recent_results"] if r["task_id"] == "success")
    failure = next(r for r in snapshot["recent_failures"] if r["task_id"] == "failure")
    for item in (running, success, failure):
        assert (item["role"], item["loop_id"]) == (expected_role, loop_id)
    assert success["loop_name"] == label
    # The CLI remains the fallback label for failures without any role.
    failure_label = label if expected_role else "claude"
    assert failure["loop_name"] == failure_label
    assert running["name"] in format_agent_status(snapshot)
    if loop_id:
        loop = next(loop for loop in snapshot["loops"] if loop["id"] == loop_id)
        assert loop["status"] == "running"
        assert loop["running_agents"][0]["task_id"] == "running"
    conn = pkg["db"].get_db()
    notices = _scan_dead_children(conn, int(time.time()) - 60, int(time.time()))
    notice = next(item for item in notices if item["source"] == "task:failure")
    assert (notice["role"], notice["loop_id"], notice["label"]) == (
        expected_role, loop_id, failure_label
    )


def test_completed_custom_role_is_visible_without_a_useful_log(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    _insert_completed_task(pkg, "quiet", "Reworded prompt", "", role="custom_role")
    from threadkeeper.agent_status import agent_status_snapshot

    result = next(item for item in agent_status_snapshot(refresh=False)["recent_results"]
                  if item["task_id"] == "quiet")
    assert result["role"] == "custom_role"
    assert result["loop_id"] == ""
    assert result["summary"] == "Task completed."
    assert result["notify"] is False


def test_status_totals_do_not_depend_on_detail_limit(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    _insert_task(pkg, "old_curator", "Legacy CURATOR task", rss_mb=100, role="\t\u2003")
    _insert_task(pkg, "new_extract", "CURATOR misleading", rss_mb=200, role="extract")
    _insert_completed_task(pkg, "ended", "CURATOR", "", role="curator")
    conn = pkg["db"].get_db()
    conn.execute("UPDATE tasks SET started_at=1 WHERE id='old_curator'")
    conn.execute("UPDATE tasks SET started_at=2 WHERE id='new_extract'")
    conn.execute("UPDATE tasks SET rss_kb=999999 WHERE id='ended'")
    conn.execute("UPDATE tasks SET rss_kb=rss_kb+512 WHERE id='old_curator'")
    conn.commit()
    before = tuple(conn.iterdump())

    from threadkeeper import agent_status

    def no_log(*args, **kwargs):
        pytest.fail("Summary aggregation must not read worker logs")

    monkeypatch.setattr(agent_status, "open_spool_binary_read", no_log)
    monkeypatch.setattr(agent_status, "_refresh_rss", no_log)
    small = agent_status.agent_status_snapshot(limit=1, include_recent=False, allow_external=False)
    large = agent_status.agent_status_snapshot(limit=50, include_recent=False, allow_external=False)
    empty = agent_status.agent_status_snapshot(limit=0, include_recent=False, allow_external=False)
    for key in ("running_count", "total_rss_kb", "total_rss_mb", "running_loop_count"):
        assert small[key] == large[key]
    assert (small["running_count"], small["total_rss_mb"]) == (2, 300)
    assert small["total_rss_kb"] == 300 * 1024 + 512
    assert (empty["running_count"], empty["displayed_agent_count"], empty["omitted_agent_count"]) == (2, 0, 2)
    assert [a["task_id"] for a in small["agents"]] == ["new_extract"]
    assert [a["task_id"] for a in large["agents"]] == ["new_extract", "old_curator"]
    assert (small["displayed_agent_count"], small["omitted_agent_count"]) == (1, 1)
    assert (large["displayed_agent_count"], large["omitted_agent_count"]) == (2, 0)
    for loop_id, memory in (("curator", 100), ("extract", 200)):
        a = next(loop for loop in small["loops"] if loop["id"] == loop_id)
        b = next(loop for loop in large["loops"] if loop["id"] == loop_id)
        assert (a["status"], a["running_agent_count"], a["rss_mb"]) == ("running", 1, memory)
        assert (a["status"], a["running_agent_count"], a["rss_kb"], a["rss_mb"]) == (
            b["status"], b["running_agent_count"], b["rss_kb"], b["rss_mb"]
        )
    assert next(loop for loop in small["loops"] if loop["id"] == "curator")["rss_kb"] == 100 * 1024 + 512
    assert tuple(conn.iterdump()) == before


def test_default_status_consumers_count_omitted_loop(mp_with_cid, monkeypatch):
    import asyncio

    pkg = mp_with_cid(_FAKE_CID)
    _insert_task(pkg, "old_curator", "CURATOR", rss_mb=100, role="curator")
    for i in range(50):
        _insert_task(pkg, f"new_{i:02}", "ordinary", rss_mb=1)
    conn = pkg["db"].get_db()
    conn.execute("UPDATE tasks SET started_at=1 WHERE id='old_curator'")
    conn.execute("UPDATE tasks SET started_at=2 WHERE id LIKE 'new_%'")
    conn.commit()
    before = tuple(conn.iterdump())
    from threadkeeper import agent_status

    monkeypatch.setattr(agent_status, "_refresh_rss", lambda *a: pytest.fail("unexpected refresh"))
    result = _tool(pkg, "agent_status")(json_output=True)
    data = json.loads(_txt(result))
    structured = result.structured_content
    for snapshot in (data, structured):
        assert (snapshot["running_count"], snapshot["total_rss_mb"]) == (51, 150)
        assert (snapshot["displayed_agent_count"], snapshot["omitted_agent_count"]) == (50, 1)
        assert len(snapshot["agents"]) == 50
        curator = next(loop for loop in snapshot["loops"] if loop["id"] == "curator")
        assert (curator["status"], curator["running_agent_count"], curator["rss_mb"]) == ("running", 1, 100)
        assert curator["running_agents"] == []
    resource = asyncio.run(pkg["mcp"].read_resource("memory://agent-status"))
    text = "".join(item.content for item in resource)
    assert "Curator status=running" in text
    assert "agents=51" in text and "displayed=50" in text and "omitted=1" in text
    assert tuple(conn.iterdump()) == before


@pytest.mark.parametrize("diagnostic", [
    "ghp_" + "A" * 32,
    "sk-proj-" + "B" * 32,
    "password=" + "C" * 20,
    "Authorization: Bearer " + "D" * 24,
    "/home/example/private/config",
    "/Users/example/private/config",
    "safe dependency detail",
], ids=["github", "api-key", "assignment", "authorization", "linux-home", "mac-home", "safe"])
def test_loop_failure_status_sanitizes_recorded_diagnostics(
    mp_with_cid, monkeypatch, capsys, diagnostic
):
    import asyncio
    from pathlib import Path

    pkg = mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status, evolve_daemon, notify
    import threadkeeper.tools.spawn as spawn_mod

    summary = f"ERR dependency_unavailable {diagnostic}"
    monkeypatch.setattr(
        evolve_daemon, "_ensure_repo_ready", lambda: (Path("/tmp"), summary)
    )
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl", lambda **kwargs: pytest.fail("unexpected spawn")
    )
    outcome = evolve_daemon.run_evolve_pass(force=True)
    outcome_preserved = outcome == summary
    assert outcome_preserved
    conn = pkg["db"].get_db()
    event = conn.execute(
        "SELECT summary, created_at FROM events WHERE kind='evolve_review_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    event_preserved = event["summary"] == summary
    assert event_preserved
    assert notify.classify_summary(summary) == "failure"
    before = tuple(conn.iterdump())
    monkeypatch.setattr(
        agent_status, "_refresh_rss", lambda *args: pytest.fail("unexpected refresh")
    )

    snapshot = agent_status.agent_status_snapshot(refresh=False)
    loop = next(item for item in snapshot["loops"] if item["id"] == "evolve_review")
    assert loop["last_at"] == event["created_at"]
    error_code_present = all(
        "ERR dependency_unavailable" in loop[key] for key in ("last_summary", "work")
    )
    assert error_code_present
    outputs = [loop["last_summary"], loop["work"], agent_status.format_agent_status(snapshot)]
    for json_output in (False, True):
        result = _tool(pkg, "agent_status")(json_output=json_output)
        outputs.extend([_txt(result), json.dumps(result.structured_content)])
        args = ["--no-refresh"] + (["--json"] if json_output else [])
        assert agent_status.main(args) == 0
        outputs.append(capsys.readouterr().out)
    resource = asyncio.run(pkg["mcp"].read_resource("memory://agent-status"))
    outputs.append("".join(item.content for item in resource))
    outputs.append(notify._reason_from_summary(summary))
    if diagnostic == "safe dependency detail":
        assert all(diagnostic in output for output in outputs)
    else:
        assert all(diagnostic not in output for output in outputs)
        if diagnostic.startswith("password="):
            assert all(diagnostic.split("=", 1)[1] not in output for output in outputs)
        if diagnostic.startswith("Authorization:"):
            assert all(diagnostic.split()[-1] not in output for output in outputs)
    database_unchanged = tuple(conn.iterdump()) == before
    assert database_unchanged
    stored_summary = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_review_pass' ORDER BY id DESC LIMIT 1"
    ).fetchone()["summary"]
    event_unchanged = stored_summary == summary
    assert event_unchanged
