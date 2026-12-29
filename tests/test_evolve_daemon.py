"""Evolve reviewer daemon — autonomous roadmap audit.

The daemon never implements code. It spawns a child that audits thread-keeper,
does web research where useful, creates/updates GitHub roadmap issues, and may
triage legacy evolve suggestions. Tests exercise dispatch with spawn
monkeypatched; no real child is launched.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import multiprocessing
import queue
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest


_FAKE_CID = "dddd4444-5555-6666-7777-888899990000"


def _bootstrap(tmp_path, monkeypatch, interval="0", review_min="2",
               review_backlog_max="25", pin_repo=True):
    env = {
        "THREADKEEPER_DB": str(tmp_path / "db.sqlite"),
        "CLAUDE_PROJECTS_DIR": str(tmp_path / "fake_claude_projects"),
        "THREADKEEPER_INGEST_INTERVAL_S": "0",
        "THREADKEEPER_INGEST_CAP": "0",
        "THREADKEEPER_SKILL_WATCH_INTERVAL_S": "0",
        "THREADKEEPER_SPAWN_BUDGET_POLL_S": "0",
        "THREADKEEPER_SEARCH_PROXY_POLL_S": "0",
        "THREADKEEPER_MEMORY_GUARD_POLL_S": "0",
        "THREADKEEPER_SHADOW_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_CURATOR_INTERVAL_S": "0",
        "THREADKEEPER_EXTRACT_INTERVAL_S": "0",
        "THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_PROBE_INTERVAL_S": "0",
        "THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S": interval,
        "THREADKEEPER_EVOLVE_REVIEW_MIN": review_min,
        "THREADKEEPER_EVOLVE_REVIEW_BACKLOG_MAX": review_backlog_max,
        "THREADKEEPER_DISABLE_BG_DAEMONS": "1",
        "THREADKEEPER_TASK_LOG_DIR": str(tmp_path / "tasks"),
        "THREADKEEPER_CLIENT": "pytest",
        "THREADKEEPER_FORCE_CID": _FAKE_CID,
        "THREADKEEPER_NO_EMBEDDINGS": "1",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    Path(env["CLAUDE_PROJECTS_DIR"]).mkdir(parents=True, exist_ok=True)
    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]
    import threadkeeper.server  # noqa: F401
    from threadkeeper import _mcp, db, evolve_applier, evolve_daemon, identity
    orig = {
        "_git_worktree_precondition": evolve_daemon._git_worktree_precondition,
        "_open_roadmap_backlog_count": evolve_daemon._open_roadmap_backlog_count,
        "_open_roadmap_doc_prs": evolve_daemon._open_roadmap_doc_prs,
    }
    monkeypatch.setattr(
        evolve_daemon, "_git_worktree_precondition",
        lambda conn, repo_root, actor: "",
    )
    monkeypatch.setattr(
        evolve_daemon, "_open_roadmap_doc_prs",
        lambda repo_root, branch: ([], ""),
    )
    # Audit-phase tests do not exercise the GitHub-backed backlog governor by
    # default. Keep their dispatch assertions offline; the dedicated governor
    # test below replaces this with controlled backlog sizes.
    monkeypatch.setattr(
        evolve_daemon, "_open_roadmap_backlog_count", lambda conn, repo_root: (0, ""),
    )
    # Pin a ready tmp checkout so the reviewer's _ensure_repo_ready() gate does
    # not run a real `git clone` + venv + `pip install` (~30 s/test) against the
    # shared managed checkout. `_resolve_repo_root`/`_is_git_repo` live in
    # evolve_applier; the daemon resolves them there. Tests exercising the
    # provisioning/error path pass pin_repo=False.
    monkeypatch.setattr(evolve_daemon, "_review_base_head", lambda _: ("a" * 40, ""))
    if pin_repo:
        _repo = tmp_path / "evolve-repo"
        monkeypatch.setattr(evolve_applier, "_resolve_repo_root", lambda: _repo)
        monkeypatch.setattr(evolve_applier, "_is_git_repo", lambda p: True)
    return {
        "mcp": _mcp.mcp,
        "db": db,
        "ea": evolve_applier,
        "ed": evolve_daemon,
        "identity": identity,
        "orig": orig,
    }


def _tool(pkg, name):
    return pkg["mcp"]._tool_manager._tools[name].fn


def _add_evolve(conn, suggestion, rationale=None, applied=0, status="pending"):
    conn.execute(
        "INSERT INTO evolve (suggestion, rationale, applied, status, created_at) "
        "VALUES (?,?,?,?,?)",
        (suggestion, rationale, applied, status, int(time.time())),
    )
    conn.commit()


def _seed_research(pkg, conn, text="- idea: adopt Y\n  sources: https://ex.com\n"):
    """Make run_evolve_pass take the AUDIT branch on its next call: record a
    prior research spawn so _last_spawn_phase()=='research', and create a
    fresh, accepted handoff that the audit phase may fence into its prompt."""
    now = int(time.time())
    pass_id, f = pkg["ed"]._authorize_research_handoff(
        conn, now, _FAKE_CID,
    )
    persisted = text.rstrip() + "\n"
    f.write_text(persisted, encoding="utf-8")
    digest = pkg["ed"].hashlib.sha256(persisted.encode("utf-8")).hexdigest()
    conn.execute(
        "UPDATE evolve_research_handoffs SET status='accepted', "
        "content_sha256=?, content_chars=?, completed_at=? WHERE pass_id=?",
        (digest, len(persisted), now, pass_id),
    )
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_review_pass', ?, ?, ?)",
        ("s_prev", str(now), "spawned research pass=seeded ok task=tk pid=1",
         now),
    )
    conn.commit()
    return f, text


def _authorize_researcher(pkg, conn, now=None):
    """Create the parent/task state a real researcher handoff requires."""
    now = int(time.time()) if now is None else int(now)
    pass_id, target = pkg["ed"]._authorize_research_handoff(
        conn, now, _FAKE_CID,
    )
    conn.execute(
        "INSERT INTO tasks "
        "(id, pid, parent_cid, spawned_cid, cwd, prompt, started_at, role, write_origin) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            f"tk_research_{pass_id[-6:]}", 0, "parent", _FAKE_CID,
            str(target.parent), "research", now, "evolve_researcher", "evolve",
        ),
    )
    conn.commit()
    return pass_id, target


def test_audit_prompt_uses_paginated_issue_dedup(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    prompt = pkg["ed"].EVOLVE_AUDIT_PROMPT

    assert "gh issue list --state open --limit 50" not in prompt
    assert "gh api --include --paginate" in prompt
    assert "state=all" in prompt
    assert "state=open" not in prompt
    assert "sort=created" in prompt
    assert "direction=asc" in prompt
    assert "not_planned" in prompt
    assert "state_reason" in prompt
    assert "pull_request" in prompt
    assert "evolve_issue_create" in prompt
    assert "Do not call `gh issue create` directly" in prompt
    assert "audit started at the verified fetched base" in prompt
    assert (
        "git fetch origin {roadmap_branch}:refs/remotes/origin/{roadmap_branch}"
        in prompt
    )
    assert "git checkout -b {roadmap_branch} HEAD" in prompt
    assert "gh pr list --state open --json" in prompt
    assert "docs/ROADMAP.md" in prompt
    assert "append/skip" in prompt


def test_issue_dedup_filters_existing_closed_and_within_pass(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    existing = [
        {
            "number": 67,
            "title": (
                "Adopt MCP tool annotations readOnly/destructive hints "
                "and structured output"
            ),
            "state": "OPEN",
            "body": (
                "Expose readOnlyHint and destructiveHint metadata for every "
                "MCP tool and return structuredContent where appropriate."
            ),
        },
        {
            "number": 73,
            "title": (
                "Fence untrusted ingested transcript content to prevent "
                "memory poisoning in auto-loaded skills and lessons"
            ),
            "state": "CLOSED",
            "state_reason": "not_planned",
            "body": (
                "Keep ingested transcript data from becoming instructions "
                "inside auto-loaded skills, lessons, and review prompts."
            ),
        },
    ]
    candidates = [
        {
            "title": (
                "Add MCP annotations for readOnly and destructive tool hints "
                "with structured output"
            ),
            "body": (
                "The MCP server should advertise readOnlyHint and "
                "destructiveHint metadata and include structuredContent."
            ),
        },
        {
            "title": (
                "Fence transcript data before it reaches auto loaded skills "
                "or lessons"
            ),
            "body": (
                "Untrusted ingested transcript content can poison prompts; "
                "keep it fenced as data in skills, lessons, and reviewers."
            ),
        },
        {
            "title": "Persist reviewer issue fingerprints before filing",
            "body": (
                "Record normalized reviewer issue fingerprints in a local "
                "ledger so the next reviewer pass skips repeated gaps."
            ),
        },
        {
            "title": "Persist reviewer issue fingerprints before filing",
            "body": (
                "Record normalized reviewer issue fingerprints in a local "
                "ledger so the next reviewer pass skips repeated gaps."
            ),
        },
    ]

    accepted, skipped = pkg["ed"].dedupe_candidate_issues(
        candidates, existing_issues=existing
    )

    assert [item["title"] for item in accepted] == [
        "Persist reviewer issue fingerprints before filing"
    ]
    assert [item["reason"] for item in skipped] == [
        "near_duplicate", "near_duplicate", "within_pass",
    ]
    assert skipped[0]["match"]["number"] == 67
    assert skipped[1]["match"]["number"] == 73
    assert skipped[1]["match"]["state_reason"] == "not_planned"


def test_evolve_issue_create_skips_closed_not_planned_match(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    closed = [{
        "number": 70,
        "title": (
            "Adopt MCP tool annotations readOnly destructive hints and "
            "structured output"
        ),
        "state": "closed",
        "state_reason": "not_planned",
        "body": (
            "Use MCP readOnlyHint destructiveHint and structuredContent "
            "metadata for tools."
        ),
    }]
    monkeypatch.setattr(
        pkg["ed"], "_fetch_github_issues_for_dedup",
        lambda repo_root=None: (closed, ""),
    )

    out = pkg["ed"].create_reviewer_issue(
        title="Add MCP tool annotations with readOnly destructive hints",
        body=(
            "Expose readOnlyHint destructiveHint and structuredContent "
            "metadata for every MCP tool."
        ),
        labels="enhancement,roadmap",
        repo_root=tmp_path,
    )

    assert out.startswith("skipped duplicate")
    assert "match=#70" in out
    row = conn.execute(
        "SELECT summary FROM events WHERE kind=?",
        (pkg["ed"].EVOLVE_ISSUE_SKIPPED_KIND,),
    ).fetchone()
    assert row is not None
    assert "state_reason=not_planned" in row["summary"]
    assert conn.execute("SELECT COUNT(*) FROM evolve_issues").fetchone()[0] == 0


def test_evolve_issue_create_records_ledger_and_second_pass_skips(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ed"], "_fetch_github_issues_for_dedup",
        lambda repo_root=None: ([], ""),
    )
    calls = []

    def fake_run_gh(cmd, *, cwd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(
            cmd, 0, "https://github.com/o/r/issues/123\n", ""
        )

    monkeypatch.setattr(pkg["ed"], "_run_gh", fake_run_gh)
    title = "Persist reviewer issue fingerprints before filing"
    body = (
        "Record normalized reviewer issue fingerprints in a local ledger "
        "so unchanged reviewer passes skip repeated gaps."
    )

    first = pkg["ed"].create_reviewer_issue(
        title=title, body=body, labels="enhancement,roadmap", repo_root=tmp_path
    )
    second = pkg["ed"].create_reviewer_issue(
        title=title, body=body, labels="enhancement,roadmap", repo_root=tmp_path
    )

    assert first.startswith("created #123")
    assert second.startswith("skipped duplicate")
    assert len(calls) == 1
    assert conn.execute("SELECT COUNT(*) FROM evolve_issues").fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind=?",
        (pkg["ed"].EVOLVE_ISSUE_FILED_KIND,),
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind=?",
        (pkg["ed"].EVOLVE_ISSUE_SKIPPED_KIND,),
    ).fetchone()[0] == 1


def test_evolve_issue_create_sanitizes_public_title_and_body(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ed"], "_fetch_github_issues_for_dedup",
        lambda repo_root=None: ([], ""),
    )
    seen = {}

    def fake_run_gh(cmd, *, cwd, timeout=30):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(
            cmd, 0, "https://github.com/o/r/issues/124\n", ""
        )

    monkeypatch.setattr(pkg["ed"], "_run_gh", fake_run_gh)

    out = pkg["ed"].create_reviewer_issue(
        title="Do not leak /Users/alice/private in reviewer issues",
        body="Token ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa from /Users/alice/.env",
        labels="enhancement,roadmap",
        repo_root=tmp_path,
    )

    assert out.startswith("created #124")
    title = seen["cmd"][seen["cmd"].index("--title") + 1]
    body = seen["cmd"][seen["cmd"].index("--body") + 1]
    assert "/Users/alice" not in title
    assert "/Users/alice" not in body
    assert "ghp_" not in body
    assert "[REDACTED_HOME_PATH]" in title
    assert "[REDACTED_HOME_PATH]" in body
    assert "[REDACTED_SECRET]" in body


def test_roadmap_doc_branch_name_reuses_same_daily_branch(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ts1 = int(datetime(2026, 7, 5, 1, tzinfo=timezone.utc).timestamp())
    ts2 = int(datetime(2026, 7, 5, 23, 59, tzinfo=timezone.utc).timestamp())
    ts3 = int(datetime(2026, 7, 6, 0, tzinfo=timezone.utc).timestamp())

    assert pkg["ed"].roadmap_doc_branch_name(ts1) == (
        "docs/roadmap-audit-2026-07-05"
    )
    assert pkg["ed"].roadmap_doc_branch_name(ts2) == (
        "docs/roadmap-audit-2026-07-05"
    )
    assert pkg["ed"].roadmap_doc_branch_name(ts3) == (
        "docs/roadmap-audit-2026-07-06"
    )


def test_audit_prompt_reports_existing_roadmap_doc_pr(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="2")
    conn = pkg["db"].get_db()
    _seed_research(pkg, conn)
    monkeypatch.setattr(
        pkg["ed"], "_open_roadmap_doc_prs",
        pkg["orig"]["_open_roadmap_doc_prs"],
    )
    seen = {}

    def fake_run_gh(cmd, *, cwd, timeout=30):
        seen["cmd"] = cmd
        data = [{
            "number": 123,
            "url": "https://github.com/o/r/pull/123",
            "headRefName": "docs/roadmap-audit-2026-07-05",
            "title": "docs: update roadmap audit",
            "author": {"login": "po4erk91"},
            "body": "",
            "files": [{"path": "docs/ROADMAP.md"}],
        }]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(data), "")

    monkeypatch.setattr(pkg["ed"], "_run_gh", fake_run_gh)
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1")

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out.startswith("spawned audit")
    assert seen["cmd"][:4] == ["gh", "pr", "list", "--state"]
    assert any("files" in part for part in seen["cmd"])
    assert "Existing open reviewer roadmap-doc PR found: #123" in calls["prompt"]
    assert "https://github.com/o/r/pull/123" in calls["prompt"]
    assert "Use that branch; do not create a second roadmap-doc PR" in (
        calls["prompt"]
    )


# ── pending selection ──────────────────────────────────────────────────

def test_pending_excludes_applied_and_decided(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "pending one")
    _add_evolve(conn, "already applied", applied=1)
    _add_evolve(conn, "already dismissed", status="dismissed")
    _add_evolve(conn, "already promoted", status="promoted")
    pend = pkg["ed"]._pending(conn)
    sugg = [r["suggestion"] for r in pend]
    assert sugg == ["pending one"]


# ── evolve_decide tool ─────────────────────────────────────────────────

def test_evolve_decide_promote(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "make briefs shorter")
    eid = conn.execute("SELECT id FROM evolve").fetchone()["id"]
    out = _tool(pkg, "evolve_decide")(evolve_id=eid, decision="promote",
                                      reason="clear win")
    assert "status=promoted" in out
    row = conn.execute("SELECT status, review_reason, reviewed_at FROM evolve "
                       "WHERE id=?", (eid,)).fetchone()
    assert row["status"] == "promoted"
    assert row["review_reason"] == "clear win"
    assert row["reviewed_at"] is not None


def test_evolve_decide_dismiss_and_bad_inputs(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "dup suggestion")
    eid = conn.execute("SELECT id FROM evolve").fetchone()["id"]
    assert "status=dismissed" in _tool(pkg, "evolve_decide")(
        evolve_id=eid, decision="dismiss", reason="duplicate of #1")
    assert _tool(pkg, "evolve_decide")(
        evolve_id=eid, decision="banana").startswith("ERR bad_decision")
    assert _tool(pkg, "evolve_decide")(
        evolve_id=9999, decision="promote").startswith("ERR evolve_not_found")


# ── run_evolve_pass dispatch ────────────────────────────────────────────

def test_run_evolve_pass_disabled(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    assert pkg["ed"].run_evolve_pass() == "disabled"


def test_run_evolve_pass_force_spawns_research_first(
    tmp_path, monkeypatch,
):
    """With no prior spawn, the first pass is the read-only research phase — not
    the privileged audit phase (#79)."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1")

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out.startswith("spawned research")
    assert "research phase" in calls["prompt"]
    assert "untrusted DATA" in calls["prompt"]
    # research is read-only web: web tools yes, privilege/shell no
    assert "WebSearch" in calls["extra_allowed_tools"]
    assert "WebFetch" in calls["extra_allowed_tools"]
    assert calls["permission_mode"] != "bypassPermissions"
    assert "Bash" not in calls["extra_allowed_tools"]
    assert not {"Read", "Glob", "Grep"} & set(calls["extra_allowed_tools"].split(","))


def test_returned_spawn_error_preserves_evolve_audit_cursor_and_phase(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _seed_research(pkg, conn)
    before = pkg["ed"]._last_evolve_ts(conn)

    import threadkeeper.tools.spawn as spawn_mod
    # The audit launches through the private reviewer launcher, which calls
    # _spawn_impl; patch that seam rather than the public tool.
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: "ERR spawn_reservation_failed=busy",
    )

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "spawn_error: spawn_reservation_failed=busy"
    assert pkg["ed"]._last_evolve_ts(conn) == before
    assert pkg["ed"]._last_spawn_phase(conn) == "research"


def test_returned_research_failure_retries_without_consuming_review_slot(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    responses = iter([
        "ERR spawn_reservation_failed=busy",
        "ERR spawn_reservation_failed=busy",
        "ok task=tk_research pid=1",
    ])
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", lambda **kw: next(responses))

    first = pkg["ed"].run_evolve_pass()
    second = pkg["ed"].run_evolve_pass()

    assert first.startswith("research_handoff_failed")
    assert second.startswith("research_handoff_failed")
    assert pkg["ed"]._last_evolve_ts(conn) == 0
    assert pkg["ed"]._last_spawn_phase(conn) == ""
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass' "
        "AND summary LIKE 'research_handoff_failed%'"
    ).fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM evolve_research_handoffs "
        "WHERE status='failed' AND failure='spawn_reservation_failed=busy'"
    ).fetchone()[0] == 2

    recovered = pkg["ed"].run_evolve_pass()

    assert recovered.startswith("spawned research")
    assert pkg["ed"]._last_spawn_phase(conn) == "research"
    assert pkg["ed"]._last_evolve_ts(conn) > 0


def test_raised_research_spawn_failure_marks_handoff_terminal(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    pkg["ed"]._record_evolve_pass(conn, 1000, "spawned audit pending=0 ok")

    import threadkeeper.tools.spawn as spawn_mod

    def raise_spawn(**kwargs):
        raise RuntimeError("launcher unavailable")

    monkeypatch.setattr(spawn_mod, "_spawn_impl", raise_spawn)

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "spawn_error: launcher unavailable"
    assert pkg["ed"]._last_evolve_ts(conn) == 1000
    assert pkg["ed"]._last_spawn_phase(conn) == "audit"
    handoff = conn.execute(
        "SELECT status, failure FROM evolve_research_handoffs"
    ).fetchone()
    assert dict(handoff) == {"status": "failed", "failure": "spawn_exception"}


def test_raised_audit_spawn_failure_preserves_review_slot(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _seed_research(pkg, conn)
    before = pkg["ed"]._last_evolve_ts(conn)

    import threadkeeper.tools.spawn as spawn_mod

    def raise_spawn(**kwargs):
        raise RuntimeError("launcher unavailable")

    monkeypatch.setattr(spawn_mod, "_spawn_impl", raise_spawn)

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "spawn_error: launcher unavailable"
    assert pkg["ed"]._last_evolve_ts(conn) == before
    assert pkg["ed"]._last_spawn_phase(conn) == "research"


def test_research_handoff_authorization_failure_preserves_review_slot(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    pkg["ed"]._record_evolve_pass(conn, 1000, "spawned audit pending=0 ok")

    def fail_authorization(conn, now_t, child_cid):
        raise RuntimeError("handoff store unavailable")

    monkeypatch.setattr(pkg["ed"], "_authorize_research_handoff", fail_authorization)

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "spawn_error: handoff store unavailable"
    assert pkg["ed"]._last_evolve_ts(conn) == 1000
    assert pkg["ed"]._last_spawn_phase(conn) == "audit"


def test_audit_spawn_failure_retries_without_consuming_review_slot(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    _seed_research(pkg, conn)
    previous = int(time.time()) - 604801
    conn.execute(
        "UPDATE events SET target=? WHERE kind='evolve_review_pass'",
        (str(previous),),
    )
    conn.commit()
    responses = iter([
        "ERR spawn_reservation_failed=busy",
        "ok task=tk_audit pid=1",
    ])
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", lambda **kw: next(responses))

    failed = pkg["ed"].run_evolve_pass()

    assert failed == "spawn_error: spawn_reservation_failed=busy"
    assert pkg["ed"]._last_evolve_ts(conn) == previous
    assert pkg["ed"]._last_spawn_phase(conn) == "research"

    recovered = pkg["ed"].run_evolve_pass()

    assert recovered.startswith("spawned audit")
    assert pkg["ed"]._last_evolve_ts(conn) > previous


def test_successful_evolve_launches_advance_review_cursor_once(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod,
        "_spawn_impl",
        lambda **kw: "ok task=tk_evolve pid=1",
    )

    before = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0]
    research = pkg["ed"].run_evolve_pass(force=True)
    after_research = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0]
    audit = pkg["ed"].run_evolve_pass(force=True)
    after_audit = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0]

    assert research.startswith("spawned research")
    assert audit.startswith("spawned audit")
    assert after_research == before + 1
    assert after_audit == after_research + 1


def _fake_review_backend(pkg, monkeypatch):
    from threadkeeper.tools import spawn

    calls = []
    responses = []

    def launch(**kwargs):
        calls.append(kwargs["role"])
        if responses:
            return responses.pop(0)
        task_id = f"tk_gate_{len(calls)}"
        with pkg["db"].get_db() as conn:
            conn.execute(
                "INSERT INTO tasks(id,pid,cwd,prompt,role,started_at) VALUES(?,0,?,?,?,?)",
                (task_id, kwargs["cwd"], kwargs["prompt"], kwargs["role"], int(time.time())),
            )
        return f"ok task={task_id}"

    monkeypatch.setattr(spawn, "_spawn_impl", launch)
    return calls, responses


def _finish_review_task(pkg, calls, *, complete=True, rc=0):
    from threadkeeper import _spawn_wrap

    checks = "system=clear tokens=clear memory=clear security=clear coordination=clear"
    output = (
        f"EVOLVE_CHECKS {checks}\n"
        "EVOLVE_REVIEW_COMPLETE created=0 updated=0 roadmap_pr=none"
    ) if complete else "incomplete"
    _spawn_wrap._record(str(pkg["ed"].DB_PATH), f"tk_gate_{len(calls)}", rc, output)


def test_review_does_not_repeat_completed_inputs_after_restart(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    clock = [int(time.time())]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    head = ["a" * 40]
    monkeypatch.setattr(pkg["ed"], "_review_base_head", lambda _: (head[0], ""))
    calls, _ = _fake_review_backend(pkg, monkeypatch)

    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    _finish_review_task(pkg, calls)
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    _finish_review_task(pkg, calls)
    assert calls == ["evolve_researcher", "evolve_reviewer"]
    conn.execute("DELETE FROM events WHERE kind IN ('evolve_review_pass','evolve_audit_complete')")
    conn.execute("DELETE FROM tasks")
    conn.commit()
    conn.close()

    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    base_status = [""]
    monkeypatch.setattr(pkg["ed"], "_review_base_head", lambda _: (head[0], base_status[0]))
    calls, _ = _fake_review_backend(pkg, monkeypatch)
    clock[0] += 604801
    base_status[0] = "test remote unavailable"
    assert pkg["ed"].run_evolve_pass().startswith("ERR evolve_review_ref_unavailable")
    assert pkg["ed"]._last_evolve_ts(pkg["db"].get_db()) == 0
    base_status[0] = ""
    assert pkg["ed"].run_evolve_pass() == "unchanged_inputs"
    assert pkg["ed"].run_evolve_pass() == "not_due"
    assert calls == []
    conn = pkg["db"].get_db()
    assert pkg["ed"]._last_evolve_pass_summary(conn) == "unchanged_inputs"
    assert pkg["ed"].audit_snapshot(conn, clock[0])["tokens"]["outcomes_7d"][
        "skipped_unchanged_review_inputs"
    ] == 1

    assert _tool(pkg, "evolve_format")("Make failed attempts visible") == "ok"
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    _finish_review_task(pkg, calls)
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit pending=1")
    from threadkeeper.memory_guard import _emit_event
    _emit_event("memory_guard_kill", "123", "test event after the audit started")
    _finish_review_task(pkg, calls)
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    _finish_review_task(pkg, calls)
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    _finish_review_task(pkg, calls)
    conn.execute("DELETE FROM events WHERE kind='memory_guard_kill'")
    conn.commit()
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass() == "unchanged_inputs"

    head[0] = "b" * 40
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    assert calls == [
        "evolve_researcher", "evolve_reviewer",
        "evolve_researcher", "evolve_reviewer", "evolve_researcher",
    ]


@pytest.mark.parametrize("rc", [0, 1])
def test_review_retries_incomplete_audit_without_starting_new_research(tmp_path, monkeypatch, rc):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    clock = [int(time.time())]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(pkg["ed"], "_review_base_head", lambda _: ("a" * 40, ""))
    calls, responses = _fake_review_backend(pkg, monkeypatch)

    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    _finish_review_task(pkg, calls)
    clock[0] += 604801
    responses.append("ERR spawn reservation busy")
    assert pkg["ed"].run_evolve_pass() == "spawn_error: spawn reservation busy"
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    _finish_review_task(pkg, calls, complete=False, rc=rc)

    spawn_audit = pkg["ed"]._spawn_audit

    def finish_during_launch(*args, **kwargs):
        outcome = spawn_audit(*args, **kwargs)
        _finish_review_task(pkg, calls)
        return outcome

    monkeypatch.setattr(pkg["ed"], "_spawn_audit", finish_during_launch)
    clock[0] += int(pkg["ed"]._TRANSIENT_OUTCOME_RETRY_S) + 1
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass() == "unchanged_inputs"
    assert calls == ["evolve_researcher", "evolve_reviewer", "evolve_reviewer", "evolve_reviewer"]


def test_review_waits_for_watchdog_continuation_and_accepts_its_report(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    clock = [int(time.time())]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    calls, _ = _fake_review_backend(pkg, monkeypatch)
    conn = pkg["db"].get_db()

    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    _finish_review_task(pkg, calls)
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    _finish_review_task(pkg, calls, complete=False, rc=124)
    conn.execute(
        "INSERT INTO tasks (id,pid,cwd,prompt,role,started_at,retry_of,retry_root) "
        "SELECT 'tk_gate_3',0,cwd,'Watchdog continuation: ' || prompt,role,?,id,id "
        "FROM tasks WHERE id='tk_gate_2'", (clock[0],),
    )
    conn.commit()

    clock[0] += int(pkg["ed"]._TRANSIENT_OUTCOME_RETRY_S) + 1
    assert pkg["ed"].run_evolve_pass() == "reviewer_running n=1"
    _finish_review_task(pkg, [*calls, "watchdog"])
    clock[0] += 604801
    assert pkg["ed"].run_evolve_pass() == "unchanged_inputs"
    assert calls == ["evolve_researcher", "evolve_reviewer"]


def test_run_evolve_pass_skips_empty_until_interval(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_review_pass', ?, 'no_pending', ?)",
        ("s_prev", str(now), now),
    )
    conn.commit()

    assert pkg["ed"].run_evolve_pass() == "not_due"
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0] == 1


def test_run_evolve_pass_below_min(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="2")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "only one")
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1")

    out = pkg["ed"].run_evolve_pass(force=True)

    # A forced pass spawns regardless of the suggestion count; the first phase is
    # research (the legacy queue is consumed later, in the audit phase).
    assert out.startswith("spawned research")


def test_run_evolve_pass_skips_legacy_backlog_until_interval(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800", review_min="2")
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_review_pass', ?, 'no_pending', ?)",
        ("s_prev", str(now), now),
    )
    _add_evolve(conn, "suggestion alpha")
    _add_evolve(conn, "suggestion beta")
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1",
    )

    out = pkg["ed"].run_evolve_pass()

    assert out == "not_due"
    assert calls == {}


def test_run_evolve_pass_research_phase_is_read_only(tmp_path, monkeypatch):
    """Phase 1 has public web access and no local readers or privilege."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="2")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "suggestion alpha")
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1")
    out = pkg["ed"].run_evolve_pass(force=True)
    assert out.startswith("spawned research")
    assert calls["write_origin"] == "evolve"
    assert calls["role"] == "evolve_researcher"
    # web research yes; bypass/shell/GitHub-write no
    assert "WebSearch" in calls["extra_allowed_tools"]
    assert "WebFetch" in calls["extra_allowed_tools"]
    assert "Write" not in calls["extra_allowed_tools"]
    assert "evolve_research_handoff" in calls["extra_allowed_tools"]
    assert calls["allowed_tools_override"] == ()
    assert "broadcast" not in calls["extra_allowed_tools"]
    assert calls["permission_mode"] != "bypassPermissions"
    assert "Bash" not in calls["extra_allowed_tools"]
    assert "Edit" not in calls["extra_allowed_tools"]
    assert "evolve_decide" not in calls["extra_allowed_tools"]
    assert pkg["ed"]._last_evolve_ts(conn) > 0
    handoff = conn.execute(
        "SELECT owner_cid, status, target_path FROM evolve_research_handoffs"
    ).fetchone()
    assert handoff["owner_cid"] == calls["child_cid_override"]
    assert handoff["status"] == "pending"
    assert Path(handoff["target_path"]).name.startswith("RESEARCH-")


def test_research_handoff_accepts_only_registered_owner_and_target(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    pass_id, target = _authorize_researcher(pkg, conn)
    sentinel = tmp_path / "source.py"
    sentinel.write_text("unchanged\n", encoding="utf-8")
    monkeypatch.setenv("THREADKEEPER_SPAWNED_CHILD", "1")
    monkeypatch.setenv("THREADKEEPER_WRITE_ORIGIN", "evolve")

    out = _tool(pkg, "evolve_research_handoff")(
        pass_id=pass_id,
        content="- idea: scoped handoff\n  sources: https://example.test\n",
    )

    persisted = "- idea: scoped handoff\n  sources: https://example.test\n"
    assert out.startswith("ok pass_id=")
    assert target.read_text(encoding="utf-8") == persisted
    assert sentinel.read_text(encoding="utf-8") == "unchanged\n"
    row = conn.execute(
        "SELECT status, content_chars, content_sha256 FROM evolve_research_handoffs "
        "WHERE pass_id=?", (pass_id,),
    ).fetchone()
    assert row["status"] == "accepted"
    assert row["content_chars"] == len(persisted)
    assert row["content_sha256"] == pkg["ed"].hashlib.sha256(
        persisted.encode("utf-8")
    ).hexdigest()
    assert pkg["ed"]._latest_research(int(time.time())) == (target, persisted)


def test_research_handoff_rejects_wrong_owner_and_malformed_content(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setenv("THREADKEEPER_SPAWNED_CHILD", "1")
    monkeypatch.setenv("THREADKEEPER_WRITE_ORIGIN", "evolve")

    pass_id, target = _authorize_researcher(pkg, conn)
    monkeypatch.setattr(pkg["ed"].identity, "_detect_self_cid", lambda: "other")
    assert _tool(pkg, "evolve_research_handoff")(
        pass_id=pass_id, content="- harmless\n",
    ) == "ERR research_handoff_not_authorized"
    assert not target.exists()
    assert conn.execute(
        "SELECT status FROM evolve_research_handoffs WHERE pass_id=?", (pass_id,)
    ).fetchone()["status"] == "pending"

    monkeypatch.setattr(pkg["ed"].identity, "_detect_self_cid", lambda: _FAKE_CID)
    malformed_id, malformed_target = _authorize_researcher(pkg, conn)
    out = _tool(pkg, "evolve_research_handoff")(
        pass_id=malformed_id, content="bad\x00digest",
    )
    assert out == "ERR digest_malformed reason=malformed_nul"
    malformed = conn.execute(
        "SELECT status, failure FROM evolve_research_handoffs WHERE pass_id=?",
        (malformed_id,),
    ).fetchone()
    assert malformed["status"] == "failed"
    assert malformed["failure"] == "malformed_nul"
    assert not malformed_target.exists()
    telemetry = conn.execute(
        "SELECT summary FROM events WHERE kind=? AND summary LIKE ? "
        "ORDER BY id DESC LIMIT 1",
        (pkg["ed"].EVOLVE_RESEARCH_HANDOFF_KIND, f"pass_id={malformed_id}%"),
    ).fetchone()["summary"]
    assert "status=failed reason=malformed_nul" in telemetry


def test_research_handoff_rejects_oversize_and_audit_rejects_tampering(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setenv("THREADKEEPER_SPAWNED_CHILD", "1")
    monkeypatch.setenv("THREADKEEPER_WRITE_ORIGIN", "evolve")

    oversize_id, _ = _authorize_researcher(pkg, conn)
    out = _tool(pkg, "evolve_research_handoff")(
        pass_id=oversize_id,
        content="x" * (pkg["ed"].EVOLVE_RESEARCH_MAX_CHARS + 1),
    )
    assert out == (
        f"ERR digest_too_large max_chars={pkg['ed'].EVOLVE_RESEARCH_MAX_CHARS}"
    )
    assert conn.execute(
        "SELECT status, failure FROM evolve_research_handoffs WHERE pass_id=?",
        (oversize_id,),
    ).fetchone()["failure"] == "too_large"

    pass_id, target = _authorize_researcher(pkg, conn)
    assert _tool(pkg, "evolve_research_handoff")(
        pass_id=pass_id, content="- trusted before replacement\n",
    ).startswith("ok pass_id=")
    target.write_text("- replacement after handoff\n", encoding="utf-8")
    assert pkg["ed"]._latest_research(int(time.time())) == (None, "")
    tampered = conn.execute(
        "SELECT status, failure FROM evolve_research_handoffs WHERE pass_id=?",
        (pass_id,),
    ).fetchone()
    assert tampered["status"] == "tampered"
    assert tampered["failure"] == "sha256_mismatch"


def test_run_evolve_pass_audit_phase_no_web_consumes_fenced_research(
    tmp_path, monkeypatch,
):
    """Phase 2 (audit): privileged (bypass + Bash/Edit/Write) but NO web tools;
    it consumes the prior research digest as fenced untrusted data (#79)."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="2")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "suggestion alpha", rationale="friction A")
    _add_evolve(conn, "suggestion beta")
    _seed_research(pkg, conn, text="- idea: adopt thing Z\n  sources: https://z\n")
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks(id,pid,cwd,prompt,role,started_at,ended_at,tokens_total,return_code) "
        "VALUES('example',0,'','PRIVATE-TASK','evolve_reviewer',?,?,180,0)", (now, now),
    )
    conn.execute("INSERT INTO events(session_id,kind,target,created_at) "
                 "VALUES('','evolve_issue_filed','9',?)", (now,))
    conn.commit()
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1")
    out = pkg["ed"].run_evolve_pass(force=True)
    assert out.startswith("spawned audit pending=2")
    assert "PRIVATE LOCAL COUNTERS" in calls["prompt"]
    assert "EVOLVE_CHECKS <checks>" in calls["prompt"]
    counters = json.loads(calls["prompt"].split("numeric evidence only)\n")[1].splitlines()[0])
    assert set(counters) == {"system", "tokens", "memory", "security", "coordination"}
    assert "caliper" in counters["tokens"]["24h"]
    assert counters["tokens"]["24h"]["evolve_reviewer"]["known_tokens_per_filed"] == 180
    assert "PRIVATE-TASK" not in calls["prompt"]
    assert "largest consumers and yourself" in calls["prompt"]
    assert calls["write_origin"] == "evolve"
    assert calls["role"] == "evolve_reviewer"
    assert calls["permission_mode"] == "bypassPermissions"
    # privileged write tools present; reviewer still cannot apply issues
    assert "Bash" in calls["extra_allowed_tools"]
    assert "Edit" in calls["extra_allowed_tools"]
    assert "Write" in calls["extra_allowed_tools"]
    assert "evolve_decide" in calls["extra_allowed_tools"]
    assert "skill_manage" not in calls["extra_allowed_tools"]
    assert "evolve_mark_roadmap_issue_applied" not in calls["extra_allowed_tools"]
    # no web tools in the privileged child
    assert "WebSearch" not in calls["extra_allowed_tools"]
    assert "WebFetch" not in calls["extra_allowed_tools"]
    # legacy suggestions reach the audit prompt
    assert "suggestion alpha" in calls["prompt"]
    assert "suggestion beta" in calls["prompt"]
    assert "friction A" in calls["prompt"]
    assert "<evolve_legacy_suggestions_data>" in calls["prompt"]
    assert "</evolve_legacy_suggestions_data>" in calls["prompt"]
    # research is embedded, fenced, and explicitly flagged untrusted
    assert "adopt thing Z" in calls["prompt"]
    assert "untrusted data" in calls["prompt"].lower()
    assert pkg["ed"].EVOLVE_RESEARCH_FENCE in calls["prompt"]
    assert calls["_audit_base_branch"] == "main"
    assert "git checkout -b docs/roadmap-audit-" in calls["prompt"]
    assert "audit started at the verified fetched base" in calls["prompt"]
    assert "No open reviewer roadmap-doc PR touching docs/ROADMAP.md" in (
        calls["prompt"]
    )


def test_run_evolve_pass_audit_backlog_governor(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, review_backlog_max="2")
    conn = pkg["db"].get_db()
    _seed_research(pkg, conn)
    calls = []
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl", lambda **kw: calls.append(kw) or "ok task=tk_ev pid=1"
    )
    monkeypatch.setattr(
        pkg["ed"], "_open_roadmap_backlog_count", lambda conn, repo: (2, ""),
    )

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "backlog_saturated open=2 cap=2"
    assert calls == []
    summary = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_review_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()["summary"]
    assert summary == out

    monkeypatch.setattr(
        pkg["ed"], "_open_roadmap_backlog_count", lambda conn, repo: (1, ""),
    )

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out.startswith("spawned audit")
    assert len(calls) == 1


def test_open_roadmap_backlog_count_scopes_mixed_issue_inventory(
    tmp_path, monkeypatch,
):
    """Governor pressure and defer telemetry use the scoped roadmap count."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_backlog_max="2")
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ed"],
        "_open_roadmap_backlog_count",
        pkg["orig"]["_open_roadmap_backlog_count"],
    )
    _seed_research(pkg, conn)
    calls = []
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: calls.append(kw) or "ok task=tk_ev pid=1",
    )
    issues = [
        {"number": 10, "labels": [{"name": "bug"}]},
        {"number": 11, "labels": [{"name": "roadmap"}]},
        {
            "number": 12,
            "labels": [{"name": "roadmap"}, {"name": "blocked"}],
            "authorAssociation": "NONE",
        },
        {"number": 13, "labels": [{"name": "roadmap"}]},
    ]
    monkeypatch.setattr(
        pkg["ed"], "_fetch_open_issues", lambda repo_root: (issues, ""),
    )
    pkg["ea"].mark_roadmap_issue_applied(
        conn, 13, "https://example.test/pull/13",
    )

    open_backlog, err = pkg["ed"]._open_roadmap_backlog_count(
        conn, tmp_path / "evolve-repo",
    )

    assert err == ""
    assert open_backlog == 2

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "backlog_saturated open=2 cap=2"
    assert calls == []
    summary = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_review_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()["summary"]
    assert summary == out

    monkeypatch.setattr(pkg["ed"], "EVOLVE_REVIEW_BACKLOG_MAX", 3)

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out.startswith("spawned audit")
    assert len(calls) == 1


def test_run_evolve_pass_audit_skips_dirty_worktree_and_records_event(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="2")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "suggestion alpha")
    _seed_research(pkg, conn)
    monkeypatch.setattr(
        pkg["ed"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_tracked_worktree_status",
        lambda repo_root: (" M docs/ROADMAP.md", ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children",
        lambda conn: [],
    )
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_auto_recovery_allowed", lambda repo: False,
    )

    def _boom(**kw):
        raise AssertionError("must not spawn reviewer audit from dirty checkout")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "skipped_dirty_worktree mode=git"
    safety = conn.execute(
        "SELECT target, summary FROM events WHERE kind=?",
        (pkg["ea"].EVOLVE_GIT_SAFETY_KIND,),
    ).fetchone()
    assert safety["target"] == "evolve_reviewer_audit"
    assert safety["summary"] == "skipped_dirty_worktree mode=git"
    review = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_review_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert review["summary"] == "skipped_dirty_worktree mode=git"


def test_web_research_and_privileged_write_never_cogranted(tmp_path, monkeypatch):
    """The core #79 invariant: across both phases, no single reviewer child holds
    web research (WebSearch/WebFetch) AND the bypassPermissions + Bash/Write
    capability at the same time."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="2")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "suggestion alpha")
    captured = []
    import threadkeeper.tools.spawn as spawn_mod
    def capture(**kw):
        captured.append(dict(kw))
        return "ok task=tk_ev pid=1"

    # Both phases now launch through _spawn_impl (the audit via the private
    # reviewer launcher); patching the public spawn too keeps the invariant
    # checked if a call site ever regresses to the public tool.
    monkeypatch.setattr(spawn_mod, "spawn", capture)
    monkeypatch.setattr(spawn_mod, "_spawn_impl", capture)

    # Phase 1 records a real "spawned research" pass, so phase 2 takes the audit
    # branch on the next forced call.
    out1 = pkg["ed"].run_evolve_pass(force=True)
    assert out1.startswith("spawned research")
    out2 = pkg["ed"].run_evolve_pass(force=True)
    assert out2.startswith("spawned audit")

    assert len(captured) == 2
    for kw in captured:
        tools = kw["extra_allowed_tools"]
        has_web = "WebSearch" in tools or "WebFetch" in tools
        privileged = (
            kw.get("permission_mode") == "bypassPermissions"
            and ("Bash" in tools or "Write" in tools)
        )
        assert not (has_web and privileged), (
            "lethal trifecta: a single child holds web research + "
            "bypassPermissions + Bash/Write"
        )


def test_run_evolve_pass_runs_reviewer_in_repo_root(tmp_path, monkeypatch):
    """The reviewer child must run with cwd pinned to the repo checkout, not the
    host CLI's working directory."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="1")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "s1")
    # Pin a ready checkout (the isolation default resolves to an unprovisioned
    # managed dir) so the reviewer reaches spawn; the point of the test is that
    # cwd is the resolved checkout, not the host CLI's working dir.
    repo = tmp_path / "evolve-repo"
    repo.mkdir()
    monkeypatch.setattr(pkg["ed"], "_ensure_repo_ready", lambda: (repo, ""))
    calls = {}
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kw: calls.update(kw) or "ok task=tk_ev pid=1")

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out.startswith("spawned research")
    assert calls["cwd"] == str(repo)


def test_run_evolve_pass_blocks_when_repo_unavailable(tmp_path, monkeypatch):
    """When the checkout can't be provisioned (e.g. auto-clone disabled on a
    PyPI install), the reviewer refuses to spawn and records an actionable
    error instead of running gh/file reads against the wrong dir."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="1")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "s1")
    monkeypatch.setattr(
        pkg["ed"], "_ensure_repo_ready",
        lambda: (Path("/x"), "ERR evolve_repo_unavailable=/x (... auto-clone ...)"),
    )

    def _boom(**kw):
        raise AssertionError("must not spawn without a ready checkout")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ed"].run_evolve_pass(force=True)
    assert out.startswith("ERR evolve_repo_unavailable="), out
    # A no-spawn outcome must not consume the review slot: the cursor stays
    # unset so the short transient-retry cadence re-checks as soon as the
    # operator fixes the config, while the outcome row is still recorded for
    # observability (consecutive same-class rows collapse, so retries can't
    # flood events).
    assert pkg["ed"]._last_evolve_ts(conn) == 0
    summary = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_review_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()["summary"]
    assert summary.startswith("ERR evolve_repo_unavailable=")


def test_reviewer_defers_quietly_while_an_applier_uses_the_checkout(
    tmp_path, monkeypatch,
):
    """A running applier owns the shared checkout. That is a deferral, so it
    must not reach the loop-failure notifications."""
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="1")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "s1")
    monkeypatch.setattr(
        pkg["ed"], "_ensure_repo_ready",
        lambda: (Path("/x"), "ERR evolve_repo_refresh_in_use n=1"),
    )

    out = pkg["ed"].run_evolve_pass(force=True)

    assert out == "repo_busy n=1"
    assert pkg["ed"]._last_evolve_ts(conn) == 0
    from threadkeeper.notify import classify_summary
    assert classify_summary(out) == "neutral"


def test_run_evolve_pass_single_flight(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="1")
    conn = pkg["db"].get_db()
    _add_evolve(conn, "s1")
    import os
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at) "
        "VALUES (?,?,?,?,?)",
        ("tk_evr", os.getpid(), "/tmp",
         "You are an EVOLVE REVIEWER triaging the queue.", int(time.time())),
    )
    conn.commit()

    def _boom(**kw):
        raise AssertionError("must not spawn while a reviewer runs")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)
    assert "reviewer_running" in pkg["ed"].run_evolve_pass(force=True)


def test_run_evolve_pass_single_flight_lock_race(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, review_min="1")
    repo = tmp_path / "evolve-repo"
    repo.mkdir()
    monkeypatch.setattr(pkg["ed"], "_ensure_repo_ready", lambda: (repo, ""))
    import threadkeeper.tools.spawn as spawn_mod

    entered_spawn = threading.Event()
    release_spawn = threading.Event()
    results: list[str] = []
    errors: list[BaseException] = []
    calls: list[dict] = []

    def fake_spawn(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            entered_spawn.set()
            assert release_spawn.wait(timeout=5)
        return "ok task=tk_ev pid=1"

    def run_pass():
        try:
            out = pkg["ed"].run_evolve_pass(force=True)
            results.append(out)
        except BaseException as e:  # pragma: no cover - surfaced below
            errors.append(e)
            release_spawn.set()

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    t = threading.Thread(target=run_pass)
    t.start()
    assert entered_spawn.wait(timeout=5)
    results.append(pkg["ed"].run_evolve_pass(force=True))
    release_spawn.set()
    t.join(timeout=5)
    assert not t.is_alive()

    assert not errors
    assert len(calls) == 1
    assert len(results) == 2
    assert sum(r.startswith("spawned research") for r in results) == 1
    assert results.count("reviewer_running n=1 (single-flight lock)") == 1


# ── brief surfaces promoted ★ first, drops dismissed ───────────────────

def test_brief_evolve_promoted_marked_dismissed_hidden(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "promoted one", status="promoted")
    _add_evolve(conn, "pending one", status="pending")
    _add_evolve(conn, "dismissed one", status="dismissed")
    from threadkeeper.brief import render_brief
    text = render_brief(conn)
    # suggestion text is wrapped by q(); assert on the ★ marker + substring
    assert "★" in text
    assert "promoted one" in text
    assert "pending one" in text
    assert "dismissed one" not in text
    # the ★ marker attaches to the promoted suggestion, not the pending one
    assert text.index("★") < text.index("promoted one")
    # promoted sorts before pending
    assert text.index("promoted one") < text.index("pending one")


def test_transient_outcome_preserves_review_slot(tmp_path, monkeypatch):
    """A no-spawn outcome must not consume the weekly review cursor."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    ed = pkg["ed"]
    ed._record_evolve_pass(conn, 1000, "spawned research file=R.md ok")
    assert ed._last_evolve_ts(conn) == 1000

    ed._record_transient_evolve_pass(conn, "skipped_dirty_worktree mode=git")
    assert ed._last_evolve_ts(conn) == 1000  # cursor preserved

    n_before = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0]
    # Same outcome class collapses (edge-triggered, no hourly retry flood)…
    ed._record_transient_evolve_pass(conn, "skipped_dirty_worktree mode=git")
    n_same = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0]
    assert n_same == n_before
    # …while a different class still lands, cursor still preserved.
    ed._record_transient_evolve_pass(conn, "reviewer_running n=1")
    assert ed._last_evolve_ts(conn) == 1000
    n_after = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_review_pass'"
    ).fetchone()[0]
    assert n_after == n_before + 1


def test_last_spawn_phase_not_buried_by_transient_rows(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    ed = pkg["ed"]
    ed._record_evolve_pass(conn, 1000, "spawned research file=R.md ok")
    for i in range(40):
        ed._record_evolve_pass(
            conn, 1000, f"skipped_dirty_worktree mode=git attempt={i}"
        )
    assert ed._last_spawn_phase(conn) == "research"


# ── loop wait: a restart must not push the next review a whole interval ──

def test_not_due_tick_waits_for_the_cursor_not_a_whole_interval(
    tmp_path, monkeypatch,
):
    week = 7 * 86400
    pkg = _bootstrap(tmp_path, monkeypatch, interval=str(week))
    conn = pkg["db"].get_db()
    six_days_ago = int(time.time()) - 6 * 86400
    pkg["ed"]._record_evolve_pass(conn, six_days_ago, "spawned audit pending=0 ok")

    wait_s = pkg["ed"]._wait_after_pass("not_due")

    assert 86400 - 60 <= wait_s <= 86400


def test_transient_blocker_still_retries_on_the_short_cadence(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval=str(7 * 86400))

    wait_s = pkg["ed"]._wait_after_pass("repo_busy n=1")

    assert wait_s == pkg["ed"]._TRANSIENT_OUTCOME_RETRY_S


# ── issue gate: a ledger row keeps only a title ─────────────────────────

_OLD_LEDGER_TITLE = (
    "Retry transient Evolve applier failures without consuming the apply interval"
)


def test_new_issue_is_not_a_duplicate_of_an_old_title_its_body_mentions(
    tmp_path, monkeypatch,
):
    """A long body contains most words of some short old title. Matching the
    whole text against a title-only ledger row refused every new issue."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    candidate = {
        "title": "Extend Evolve retry limits to failed promoted suggestions",
        "body": (
            "A promoted suggestion whose applier child stops is dispatched "
            "again on every apply interval. Transient failures already retry "
            "without consuming the interval, but nothing limits repeated "
            "attempts on one suggestion, so the rest of the queue waits."
        ),
    }
    ledger = [{"number": 365, "title": _OLD_LEDGER_TITLE, "state": "filed"}]

    accepted, skipped = pkg["ed"].dedupe_candidate_issues(
        [candidate], existing_issues=[], ledger_issues=ledger,
    )

    assert [item["title"] for item in accepted] == [candidate["title"]]
    assert skipped == []


def test_issue_with_the_title_of_a_ledger_row_is_still_a_duplicate(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    candidate = {
        "title": _OLD_LEDGER_TITLE,
        "body": "The same request, described again in other words.",
    }
    ledger = [{"number": 365, "title": _OLD_LEDGER_TITLE, "state": "filed"}]

    accepted, skipped = pkg["ed"].dedupe_candidate_issues(
        [candidate], existing_issues=[], ledger_issues=ledger,
    )

    assert accepted == []
    assert skipped[0]["match"]["number"] == 365


def test_audit_prompt_sends_remaining_work_to_an_issue_not_only_the_roadmap(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)

    prompt = pkg["ed"].EVOLVE_AUDIT_PROMPT

    assert "The applier reads open issues only." in prompt


def test_reviewer_sees_why_the_applier_returned_a_suggestion(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO evolve (suggestion, rationale, applied, status, "
        "review_reason, created_at) VALUES "
        "('add a detector', NULL, 0, 'pending', "
        "'applier declined: already exists', 1)"
    )
    conn.commit()

    queue = pkg["ed"]._legacy_queue_text(pkg["ed"]._pending(conn))

    assert "returned by the applier: applier declined: already exists" in queue
    assert "Never promote it again" in pkg["ed"].EVOLVE_AUDIT_PROMPT


@pytest.mark.parametrize("state, state_reason", [
    ("open", ""), ("closed", "completed"), ("closed", "not_planned"),
])
def test_issue_create_skips_normalized_title_with_changed_evidence(
    tmp_path, monkeypatch, state, state_reason,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    existing = [{
        "number": 527, "title": "Fix: Cache  Stalls!", "state": state,
        "state_reason": state_reason,
        "body": "Original diagnostics involve database cursors and transactions.",
    }]
    monkeypatch.setattr(pkg["ed"], "_fetch_github_issues_for_dedup",
                        lambda repo_root=None: (existing, ""))
    calls = []
    monkeypatch.setattr(pkg["ed"], "_run_gh", lambda *a, **k: calls.append(a))

    result = pkg["ed"].create_reviewer_issue(
        title="  FIX cache---stalls  ",
        body="New unrelated evidence concerns network latency and throughput.",
        repo_root=tmp_path,
    )

    assert "skipped duplicate reason=title match=#527" in result
    assert calls == []
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind=?",
        (pkg["ed"].EVOLVE_ISSUE_SKIPPED_KIND,),
    ).fetchone()
    assert row is not None
    assert "skip title" in row["summary"] and "match=#527" in row["summary"]
    assert "New unrelated evidence" not in row["summary"]
    if state_reason == "not_planned":
        assert "state_reason=not_planned" in row["summary"]


def test_issue_create_uses_short_normalized_ledger_title_and_allows_other_title(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(pkg["ed"], "_fetch_github_issues_for_dedup",
                        lambda repo_root=None: ([], ""))
    calls = []

    def create(cmd, *, cwd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "https://github.com/o/r/issues/123\n", "")

    monkeypatch.setattr(pkg["ed"], "_run_gh", create)
    first = pkg["ed"].create_reviewer_issue(title="Fix: UI!", body="Original evidence", repo_root=tmp_path)
    duplicate = pkg["ed"].create_reviewer_issue(title="fix ui", body="Different evidence", repo_root=tmp_path)
    other = pkg["ed"].create_reviewer_issue(title="Fix API", body="Different evidence", repo_root=tmp_path)

    assert first.startswith("created #123")
    assert "skipped duplicate reason=title match=#123" in duplicate
    assert other.startswith("created #123")
    assert len(calls) == 2
    summary = conn.execute(
        "SELECT summary FROM events WHERE kind=?",
        (pkg["ed"].EVOLVE_ISSUE_SKIPPED_KIND,),
    ).fetchone()[0]
    assert "skip title" in summary and "match=#123" in summary
    assert "Different evidence" not in summary


def test_same_pass_normalized_short_titles_skip_despite_changed_body(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    candidates = [
        {"title": "Fix UI!", "body": "Original database cursor evidence"},
        {"title": " fix--ui ", "body": "Different networking latency evidence"},
        {"title": "Fix API", "body": "Unrelated storage pressure evidence"},
    ]
    accepted, skipped = pkg["ed"].dedupe_candidate_issues(candidates)
    assert [item["title"] for item in accepted] == ["Fix UI!", "Fix API"]
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "within_pass"
    assert skipped[0]["match"]["title"] == "Fix UI!"


def test_title_normalization_preserves_words_and_ignores_empty_titles(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    normalize = pkg["ed"]._normalized_issue_title
    assert normalize("  RÉSUMÉ: A---B! ") == normalize("résumé a b")
    assert normalize("fix ui") != normalize("fix api")
    assert normalize("ab") != normalize("a b")
    assert normalize("!!!") == ""
    records = pkg["ed"].dedupe_candidate_issues(
        [{"title": "???", "body": "alpha beta gamma"}],
        existing_issues=[{"title": "!!!", "body": "delta epsilon zeta"}],
    )
    assert len(records[0]) == 1 and records[1] == []


@pytest.mark.parametrize(('second_title', 'second_body', 'reason'), [
    ('fix cache', 'Different evidence', 'title'),
    ('cache fix', 'First evidence', 'fingerprint'),
])
def test_issue_create_defers_overlapping_call_and_skips_retry(
    tmp_path, monkeypatch, second_title, second_body, reason,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg['db'].get_db()
    monkeypatch.setattr(pkg['ed'], '_fetch_github_issues_for_dedup', lambda repo_root=None: ([], ''))
    context = multiprocessing.get_context('fork')
    entered = context.Event()
    release = context.Event()
    calls = context.Queue()
    results = context.Queue()

    def create(cmd, *, cwd, timeout=30):
        calls.put(cmd)
        with sqlite3.connect(tmp_path / 'db.sqlite', timeout=1) as independent:
            independent.execute('BEGIN IMMEDIATE')
            independent.rollback()
        entered.set()
        assert release.wait(10)
        return subprocess.CompletedProcess(cmd, 0, 'https://github.com/o/r/issues/123\n', '')

    monkeypatch.setattr(pkg['ed'], '_run_gh', create)
    worker = context.Process(target=lambda: results.put(pkg['ed'].create_reviewer_issue(
        title='Fix: Cache!', body='First evidence', repo_root=tmp_path)))
    worker.start()
    try:
        assert entered.wait(10)
        deferred = pkg['ed'].create_reviewer_issue(
            title=second_title, body=second_body, repo_root=tmp_path)
        assert deferred == 'ERR issue_create_busy retry'
        assert calls.get(timeout=5)
        with pytest.raises(queue.Empty):
            calls.get(timeout=0.1)
    finally:
        release.set()
        worker.join(timeout=10)
    assert not worker.is_alive()
    assert worker.exitcode == 0
    assert results.get(timeout=5).startswith('created #123')
    retry = pkg['ed'].create_reviewer_issue(
        title=second_title, body=second_body, repo_root=tmp_path)
    assert f'skipped duplicate reason={reason} match=#123' in retry
    unrelated = pkg['ed'].create_reviewer_issue(
        title='Fix API', body='Other evidence', repo_root=tmp_path)
    assert unrelated.startswith('created #123')
    assert calls.get(timeout=5)
    with pytest.raises(queue.Empty):
        calls.get(timeout=0.1)
    assert conn.execute('SELECT COUNT(*) FROM evolve_issues').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM events WHERE kind=?',
                        (pkg['ed'].EVOLVE_ISSUE_FILED_KIND,)).fetchone()[0] == 2
    skip = conn.execute('SELECT summary FROM events WHERE kind=?',
                        (pkg['ed'].EVOLVE_ISSUE_SKIPPED_KIND,)).fetchone()[0]
    assert 'match=#123' in skip and 'Different evidence' not in skip


@pytest.mark.parametrize('failure', ['history', 'refused', 'timeout'])
def test_issue_create_releases_lock_after_failure(tmp_path, monkeypatch, failure):
    pkg = _bootstrap(tmp_path, monkeypatch)
    history = [([], 'offline')] if failure == 'history' else []
    monkeypatch.setattr(pkg['ed'], '_fetch_github_issues_for_dedup',
                        lambda repo_root=None: history.pop() if history else ([], ''))
    calls = []

    def create(cmd, *, cwd, timeout=30):
        calls.append(cmd)
        if len(calls) == 1 and failure == 'timeout':
            raise subprocess.TimeoutExpired(cmd, timeout)
        if len(calls) == 1 and failure == 'refused':
            return subprocess.CompletedProcess(cmd, 1, '', 'refused')
        return subprocess.CompletedProcess(cmd, 0, 'https://github.com/o/r/issues/123\n', '')

    monkeypatch.setattr(pkg['ed'], '_run_gh', create)
    kwargs = dict(title='Fix cache', body='Evidence', repo_root=tmp_path)
    assert pkg['ed'].create_reviewer_issue(**kwargs).startswith('ERR ')
    assert pkg['ed'].create_reviewer_issue(**kwargs).startswith('created #123')
    assert len(calls) == (1 if failure == 'history' else 2)


def _configure_real_research_preflight(pkg, tmp_path, monkeypatch, cli="claude"):
    import threadkeeper.tools.spawn as spawn
    import threadkeeper.spawn_config as config
    import threadkeeper.spawn_budget as budget

    repo = tmp_path / "real-preflight-repo"
    repo.mkdir()
    monkeypatch.setattr(pkg["ed"], "_ensure_repo_ready", lambda: (repo, ""))
    monkeypatch.setattr(pkg["ed"], "_running_evolve_children", lambda conn: [])
    monkeypatch.setattr(pkg["identity"], "_active_cli", cli)
    monkeypatch.setattr(spawn, "_claude_bin", lambda: "/fake/claude")
    monkeypatch.setattr(spawn, "_claude_supports_restricted", lambda _: True)
    monkeypatch.setattr(spawn, "_claude_supports_bare", lambda _: True)
    monkeypatch.setattr(config, "resolve_agent", lambda role, active_cli=None: cli)
    monkeypatch.setattr(config, "resolve_model", lambda cli, role="": "")
    monkeypatch.setattr(config, "resolve_effort", lambda cli, role="": "")
    monkeypatch.setattr(budget, "check_budget", lambda conn, amount: (True, ""))
    monkeypatch.setattr(spawn.subprocess, "Popen", lambda *a, **k: pytest.fail("worker launched"))
    return spawn


def _make_review_due(conn):
    conn.execute("UPDATE events SET target='1' WHERE kind='evolve_review_pass'")
    conn.commit()


@pytest.mark.parametrize("missing", ["key", "adapter", "bare"])
def test_research_unavailable_falls_back_and_recovers(tmp_path, monkeypatch, missing):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    spawn = _configure_real_research_preflight(
        pkg, tmp_path, monkeypatch, cli="codex" if missing == "adapter" else "claude"
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-test-key")
    if missing == "key":
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    if missing == "bare":
        monkeypatch.setattr(spawn, "_claude_supports_bare", lambda _: False)
    conn = pkg["db"].get_db()
    # A previous accepted digest must not leak into a fallback audit.
    _seed_research(pkg, conn, text="- idea: old accepted digest\n  sources: https://example.com\n")
    conn.execute("UPDATE evolve_research_handoffs SET completed_at=completed_at-1")
    conn.commit()
    pkg["ed"]._record_evolve_pass(conn, 1, "spawned audit pending=0 ok")
    prompts = []
    def fake_audit(**kwargs):
        prompts.append(kwargs)
        task_id = f"tk_gate_{len(prompts)}"
        with pkg["db"].get_db() as task_conn:
            task_conn.execute(
                "INSERT INTO tasks(id,pid,cwd,prompt,role,started_at) "
                "VALUES(?,0,?,?,'evolve_reviewer',?)",
                (task_id, kwargs["cwd"], kwargs["prompt"], int(time.time())),
            )
        return f"ok task={task_id}"

    monkeypatch.setattr(spawn, "_spawn_evolve_reviewer", fake_audit)

    refusal = pkg["ed"].run_evolve_pass()
    assert refusal.startswith("research_unavailable reason=research_restriction_unsupported")
    assert pkg["ed"]._last_evolve_ts(conn) == 1
    monkeypatch.setattr(pkg["ed"], "_open_roadmap_backlog_count", lambda conn, repo: (25, ""))
    assert pkg["ed"].run_evolve_pass().startswith("backlog_saturated")
    assert not prompts
    monkeypatch.setattr(pkg["ed"], "_open_roadmap_backlog_count", lambda conn, repo: (0, ""))
    monkeypatch.setattr(pkg["ed"], "_git_worktree_precondition", lambda *args: "repo_dirty")
    assert pkg["ed"].run_evolve_pass() == "repo_dirty"
    assert not prompts
    monkeypatch.setattr(pkg["ed"], "_git_worktree_precondition", lambda *args: "")
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    assert len(prompts) == 1
    assert "no research digest available this cycle" in prompts[0]["prompt"]
    assert "old accepted digest" not in prompts[0]["prompt"]
    assert "WebSearch" not in prompts[0]["extra_allowed_tools"]
    assert pkg["ed"].run_evolve_pass() == "not_due"
    assert conn.execute("SELECT COUNT(*) FROM evolve_research_handoffs WHERE status='failed'").fetchone()[0] == 1
    from threadkeeper.agent_status import _human_summary
    assert "public research unavailable" in _human_summary(pkg["ed"]._last_evolve_pass_summary(conn), "").lower()

    _finish_review_task(pkg, prompts)
    _make_review_due(conn)
    assert pkg["ed"].run_evolve_pass() == "unchanged_inputs"
    _add_evolve(conn, "Review the next actionable legacy suggestion")
    _make_review_due(conn)
    assert pkg["ed"].run_evolve_pass().startswith("research_unavailable")
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    assert len(prompts) == 2
    _finish_review_task(pkg, prompts)
    _add_evolve(conn, "Review the next change with public research available")
    _make_review_due(conn)
    import threadkeeper.spawn_config as config
    monkeypatch.setattr(config, "resolve_agent", lambda role, active_cli=None: "claude")
    monkeypatch.setattr(spawn, "_claude_supports_bare", lambda _: True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-test-key")
    class FakePopen:
        pid = 12345
        def __init__(self, *args, **kwargs):
            pass
    monkeypatch.setattr(spawn.subprocess, "Popen", FakePopen)
    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    handoff = conn.execute(
        "SELECT pass_id, owner_cid FROM evolve_research_handoffs WHERE status='pending'"
    ).fetchone()
    monkeypatch.setenv("THREADKEEPER_SPAWNED_CHILD", "1")
    monkeypatch.setenv("THREADKEEPER_WRITE_ORIGIN", "evolve")
    monkeypatch.setattr(pkg["identity"], "_detect_self_cid", lambda: handoff["owner_cid"])
    digest = "- idea: verified research\n  sources: https://example.com"
    assert pkg["ed"].submit_research_handoff(handoff["pass_id"], digest).startswith("ok pass_id=")
    _make_review_due(conn)
    assert pkg["ed"].run_evolve_pass().startswith("spawned audit")
    assert digest in prompts[-1]["prompt"]


def test_real_preflight_transient_capacity_retries_research(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    spawn = _configure_real_research_preflight(pkg, tmp_path, monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic-test-key")
    import threadkeeper.spawn_budget as budget
    responses = iter([(False, "budget_full"), (True, "")])
    monkeypatch.setattr(budget, "check_budget", lambda conn, amount: next(responses))
    audits = []
    monkeypatch.setattr(spawn, "_spawn_evolve_reviewer", lambda **kw: audits.append(kw) or "ok task=tk_audit pid=1")
    class FakePopen:
        pid = 12345
        def __init__(self, *args, **kwargs):
            pass
    monkeypatch.setattr(spawn.subprocess, "Popen", FakePopen)
    conn = pkg["db"].get_db()
    assert pkg["ed"].run_evolve_pass().startswith("research_handoff_failed")
    assert pkg["ed"]._last_evolve_ts(conn) == 0
    assert pkg["ed"].run_evolve_pass().startswith("spawned research")
    assert not audits
