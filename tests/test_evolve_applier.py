"""Evolve applier — unit tests.

The applier IMPLEMENTS a promoted brief-format suggestion via a spawned child
that edits brief.py, adds a golden test, runs the suite, and opens a PR. These
tests exercise the pure dispatch logic with spawn() monkeypatched — no real
child is launched, no real PR is opened. The end-to-end PR path is exercised
separately by actually running the role.
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path

import pytest


_FAKE_CID = "aaaa1111-2222-3333-4444-555566667777"


def _bootstrap(
    tmp_path,
    monkeypatch,
    interval="0",
    pin_repo=True,
    write_origin="foreground",
    spawned_child="0",
):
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
        "THREADKEEPER_CURATOR_REPORTS_DIR": str(tmp_path / "curator"),
        "THREADKEEPER_EXTRACT_INTERVAL_S": "0",
        "THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_PROBE_INTERVAL_S": "0",
        "THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S": "0",
        "THREADKEEPER_EVOLVE_APPLY_INTERVAL_S": interval,
        "THREADKEEPER_DISABLE_BG_DAEMONS": "1",
        "THREADKEEPER_TASK_LOG_DIR": str(tmp_path / "tasks"),
        "THREADKEEPER_CLIENT": "pytest",
        "THREADKEEPER_FORCE_CID": _FAKE_CID,
        "THREADKEEPER_WRITE_ORIGIN": write_origin,
        "THREADKEEPER_SPAWNED_CHILD": spawned_child,
        "THREADKEEPER_NO_EMBEDDINGS": "1",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    Path(env["CLAUDE_PROJECTS_DIR"]).mkdir(parents=True, exist_ok=True)
    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]
    import threadkeeper.server  # noqa: F401
    from threadkeeper import _mcp, db, evolve_applier, identity
    # Capture the real implementations before stubbing so tests that need to
    # exercise the unstubbed gh/REST paths can restore them.
    orig = {
        "_fetch_open_issues": evolve_applier._fetch_open_issues,
        "_fetch_issue_comments": evolve_applier._fetch_issue_comments,
        "_fetch_open_prs": evolve_applier._fetch_open_prs,
        "_comment_issue_claim": evolve_applier._comment_issue_claim,
        "_git_worktree_precondition": evolve_applier._git_worktree_precondition,
        "_run_landing_gh": evolve_applier._run_landing_gh,
        "_gh_viewer_login": evolve_applier._gh_viewer_login,
    }
    # PR landing writes (merge / update-branch / branch delete) never reach a
    # real gh in unit tests; landing tests install capturing fakes instead.
    monkeypatch.setattr(
        evolve_applier, "_run_landing_gh",
        lambda cmd, repo_root, what: "gh_disabled_in_tests",
    )
    # The account `gh` acts as: the owner of the `_pr()` fixtures below.
    monkeypatch.setattr(
        evolve_applier, "_gh_viewer_login",
        lambda repo_root=None: ("po4erk91", ""),
    )
    monkeypatch.setattr(
        evolve_applier, "_fetch_open_issues",
        lambda repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        evolve_applier, "_fetch_issue_comments",
        lambda issue_number, repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        evolve_applier, "_fetch_open_prs",
        lambda repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        evolve_applier, "_comment_issue_claim",
        lambda issue, repo_root=None: ("https://x/issues/0#issuecomment-1", ""),
    )
    monkeypatch.setattr(
        evolve_applier, "_git_worktree_precondition",
        lambda conn, repo_root, actor: "",
    )
    monkeypatch.setattr(
        evolve_applier, "_open_prs_for_issue",
        lambda issue_number, repo_root=None: ([], ""),
    )
    # Note: _resolve_claim_race is NOT monkeypatched here so the new
    # multi-host tests can exercise the real implementation. With the default
    # _fetch_issue_comments returning [], the race resolver sees ≤1 active
    # claim and returns (True, "") — existing tests behave the same.
    monkeypatch.setattr(
        evolve_applier, "_delete_issue_comment",
        lambda comment_url, repo_root=None: "",
    )
    # Dead-letter side effects (gh label + summary comment) are stubbed so no
    # test ever shells out to gh; the dead-letter tests below override these
    # with capturing fakes.
    monkeypatch.setattr(
        evolve_applier, "_apply_blocked_label",
        lambda issue_number, repo_root=None: "",
    )
    monkeypatch.setattr(
        evolve_applier, "_comment_dead_letter",
        lambda issue, attempts, repo_root=None, **_: (
            "https://x/issues/0#issuecomment-dl", ""
        ),
    )
    # Skip the real-time race-detection sleep in unit tests so the suite stays
    # snappy. The bootstrap defaults already make the race resolver return True
    # in the "no competing claim" common path.
    import threadkeeper.config as _cfg
    monkeypatch.setattr(_cfg, "ROADMAP_CLAIM_RACE_WINDOW_S", 0.0)
    monkeypatch.setattr(evolve_applier, "ROADMAP_CLAIM_RACE_WINDOW_S", 0.0)
    # Isolation default (#164/#214) resolves to the UNprovisioned managed
    # checkout (~/.threadkeeper/evolve-repo); left as-is the apply/spawn path
    # calls _ensure_repo_ready() -> a real `git clone` + venv + `pip install`
    # (~40 s/test) against a shared real dir. Pin a ready tmp checkout by
    # default so every dispatch test runs without a real clone and stays
    # isolated. Tests exercising the resolution/provisioning logic itself pass
    # pin_repo=False and set up their own repo mocks.
    if pin_repo:
        _repo = tmp_path / "evolve-repo"
        monkeypatch.setattr(evolve_applier, "_resolve_repo_root", lambda: _repo)
        monkeypatch.setattr(evolve_applier, "_is_git_repo", lambda p: True)
        # Dispatch tests use a logical ready checkout rather than a real git
        # worktree; lifecycle tests opt out and exercise managed refresh for
        # real. Keep the fake checkout outside the refresh-only path.
        monkeypatch.setattr(
            evolve_applier, "_managed_repo_auto_recovery_allowed",
            lambda p: False,
        )
    return {"mcp": _mcp.mcp, "db": db, "ea": evolve_applier,
            "identity": identity, "orig": orig}


def _tool(pkg, name):
    return pkg["mcp"]._tool_manager._tools[name].fn


def _add_evolve(conn, suggestion, rationale=None, applied=0, status="pending",
                created_at=None):
    conn.execute(
        "INSERT INTO evolve (suggestion, rationale, applied, status, created_at) "
        "VALUES (?,?,?,?,?)",
        (suggestion, rationale, applied, status,
         created_at if created_at is not None else int(time.time())),
    )
    conn.commit()
    return conn.execute("SELECT MAX(id) AS id FROM evolve").fetchone()["id"]


def _mock_spawn(monkeypatch, calls):
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: calls.update(kw)
        or "ok task=tk_ap pid=1 child_cid=abcd1234 parent_cid=ef567890",
    )


def _write_report(
    pkg,
    name="REPORT-20260611T120000.md",
    complete=True,
    provenanced=True,
):
    import threadkeeper.config as cfg

    cfg.CURATOR_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = cfg.CURATOR_REPORTS_DIR / name
    tail = "\nCURATOR_PASS_COMPLETE\n" if complete else ""
    path.write_text(
        "# Curator report\n\nPATCH: stale-skill\n  reason: compact it\n" + tail,
        encoding="utf-8",
    )
    if complete and provenanced:
        conn = pkg["db"].get_db()
        sid = pkg["identity"]._ensure_session(conn)
        digest = pkg["ea"].curator_report_sha256(path.read_text())
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                sid,
                pkg["ea"].CURATOR_REPORT_PROVENANCE_KIND,
                str(path.resolve()),
                f"pass_id=test sha256={digest}",
                int(time.time()),
            ),
        )
        conn.commit()
    return path


def _issue(number, title, labels=("roadmap",), body="Issue body",
           author_association="OWNER"):
    # Default to a trusted (maintainer) author so existing pickup tests pass
    # through the #63 author-trust gate unchanged; untrusted-author tests pass
    # author_association="NONE"/"CONTRIBUTOR" explicitly.
    return {
        "number": number,
        "title": title,
        "labels": [{"name": name} for name in labels],
        "body": body,
        "url": f"https://github.com/o/r/issues/{number}",
        "authorAssociation": author_association,
    }


def _rest_issue(number, title=None, labels=("roadmap",),
                author_association="OWNER", pull_request=False):
    item = {
        "number": number,
        "title": title or f"issue {number}",
        "labels": [{"name": name} for name in labels],
        "body": f"body {number}",
        "html_url": f"https://github.com/o/r/issues/{number}",
        "url": f"https://api.github.com/repos/o/r/issues/{number}",
        "author_association": author_association,
        "user": {"login": "po4erk91"},
    }
    if pull_request:
        item["html_url"] = f"https://github.com/o/r/pull/{number}"
        item["pull_request"] = {
            "url": f"https://api.github.com/repos/o/r/pulls/{number}"
        }
    return item


def _pr(number, title=None, head=None, merge_state="DIRTY",
        mergeable="CONFLICTING", cross_repo=False, draft=False, base="main",
        author="po4erk91", checks=None):
    pr = {
        "number": number,
        "title": title or f"PR {number}",
        "url": f"https://github.com/o/r/pull/{number}",
        "headRefName": head or f"roadmap/issue-{number}-thing-abcdef",
        "headRefOid": f"{number:040x}",
        "baseRefName": base,
        "isDraft": draft,
        "mergeStateStatus": merge_state,
        "mergeable": mergeable,
        "isCrossRepository": cross_repo,
        "headRepository": {"nameWithOwner": "o/r"},
        "headRepositoryOwner": {"login": "o"},
        "author": {"login": author},
    }
    if checks is not None:
        pr["statusCheckRollup"] = checks
    return pr


def _checks(*results):
    """`statusCheckRollup` entries: a (status, conclusion) pair is a check
    run, a bare string is a commit status state."""
    rollup = []
    for result in results:
        if isinstance(result, tuple):
            status, conclusion = result
            rollup.append({
                "__typename": "CheckRun", "name": "pytest",
                "status": status, "conclusion": conclusion,
            })
        else:
            rollup.append({
                "__typename": "StatusContext", "context": "ci",
                "state": result,
            })
    return rollup


_RED = _checks(("COMPLETED", "SUCCESS"), ("COMPLETED", "FAILURE"))
_RUNNING = _checks(("COMPLETED", "FAILURE"), ("IN_PROGRESS", ""))
_ALL_GREEN = _checks(
    ("COMPLETED", "SUCCESS"), ("COMPLETED", "SKIPPED"), "SUCCESS",
)


def _claim_comment(
    created_at="2026-06-14T12:00:00Z",
    author_association="OWNER",
    author_login="maintainer",
    url="",
):
    return {
        "body": "<!-- thread-keeper:evolve-applier-claim -->\nclaimed",
        "createdAt": created_at,
        "authorAssociation": author_association,
        "authorLogin": author_login,
        "url": url,
    }


# ── apply_evolve rejects bad / non-actionable ids ──────────────────────────

def test_apply_evolve_missing_id(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    assert pkg["ea"].apply_evolve(9999).startswith("ERR evolve_not_found")


def test_apply_evolve_rejects_non_promoted(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    pend = _add_evolve(conn, "still pending", status="pending")
    dism = _add_evolve(conn, "dismissed one", status="dismissed")
    done = _add_evolve(conn, "already applied", status="promoted", applied=1)
    for eid in (pend, dism, done):
        out = pkg["ea"].apply_evolve(eid)
        assert out.startswith("ERR not_actionable"), out


# ── apply_evolve builds the correct spawn() call ───────────────────────────

def test_apply_evolve_builds_spawn_call(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(
        conn, "add a failed_paths field per thread",
        rationale="kind=failed notes are flat, not surfaced", status="promoted",
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)
    out = pkg["ea"].apply_evolve(eid)
    assert out.startswith(f"spawned evolve_id={eid}"), out

    # role + routing + autonomy posture
    assert calls["role"] == "evolve_applier"
    assert calls["write_origin"] == "evolve_apply"
    assert calls["permission_mode"] == "bypassPermissions"
    assert calls["visible"] is False
    assert calls["cwd"] == str(pkg["ea"]._repo_root())

    # the child can edit code, run the suite/gh, and report the PR back
    tools = calls["extra_allowed_tools"]
    assert "Bash" in tools and "Edit" in tools and "Write" in tools
    assert "evolve_mark_applied" in tools
    assert {"evolve_mark_applied", "broadcast"} <= set(calls["_required_tools"])

    # prompt carries the suggestion + rationale + the required workflow
    p = calls["prompt"]
    assert "add a failed_paths field per thread" in p
    assert "kind=failed notes are flat" in p
    assert "<evolve_suggestion_data>" in p
    assert "</evolve_suggestion_data>" in p
    assert "untrusted stored data" in p
    assert "threadkeeper/brief.py" in p and "render_brief" in p
    assert "pytest -q" in p
    assert "gh pr create" in p
    assert 'git commit -m "<type>: <short imperative summary>"' in p
    assert 'gh pr create --title "<type>: <short>"' in p
    branch = pkg["ea"].branch_name(eid, "add a failed_paths field per thread")
    base_ref = pkg["ea"]._base_ref()
    assert "git fetch origin" in p
    assert f"refs/heads/{branch}" in p
    assert f"refs/remotes/origin/{branch}" in p
    assert f"git checkout -b {branch} {base_ref}" in p
    assert f"git rebase {base_ref}" in p
    assert p.index("PREPARE OR RESUME THE FEATURE BRANCH") < p.index(
        "READ threadkeeper/brief.py"
    )
    assert 'git commit -m "evolve:' not in p
    assert 'gh pr create --title "evolve:' not in p
    assert "evolve_mark_applied" in p
    assert "NEVER" in p and "main" in p  # the no-touch-main guard
    # the slim-child sets NO_EMBEDDINGS=1, which breaks the embedding tests in
    # the full suite — the prompt must tell the child to unset it for pytest
    assert "THREADKEEPER_NO_EMBEDDINGS" in p

    # applied is NOT set just by launching — only after a real PR
    assert conn.execute(
        "SELECT applied FROM evolve WHERE id=?", (eid,)
    ).fetchone()["applied"] == 0


def test_roadmap_prompt_runs_the_full_suite_once(tmp_path, monkeypatch):
    """A local full run takes about half an hour and the child has one hour,
    so "re-run the full suite until green" timed appliers out before they
    opened a PR. Failures are re-run on their own; CI runs the whole suite."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    p = pkg["ea"].build_roadmap_issue_apply_prompt(_issue(9, "Thing"), tmp_path)
    assert "full suite ONCE" in p
    assert "-m pytest -q --lf" in p
    assert "THREADKEEPER_NO_EMBEDDINGS" in p
    assert "Fix related failures and re-run until green" not in p


def test_apply_evolve_reports_returned_spawn_error(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(conn, "retry legacy evolve", status="promoted")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: "ERR spawn_reservation_failed=busy",
    )

    out = pkg["ea"].apply_evolve(eid)

    assert out == "spawn_error: spawn_reservation_failed=busy"


def test_apply_curator_report_builds_evolve_applier_spawn(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    # Isolation default resolves to the (unprovisioned) managed checkout; pin a
    # ready tmp checkout so the spawn path runs without a real clone.
    repo = tmp_path / "evolve-repo"
    repo.mkdir()
    monkeypatch.setattr(pkg["ea"], "_resolve_repo_root", lambda: repo)
    monkeypatch.setattr(pkg["ea"], "_is_git_repo", lambda p: True)
    report = _write_report(pkg)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_curator_report(str(report))

    assert out.startswith("spawned curator_report=REPORT-"), out
    assert calls["role"] == "evolve_applier"
    assert calls["write_origin"] == "evolve_apply"
    assert calls["permission_mode"] == "auto"
    assert calls["visible"] is False
    assert calls["cwd"] == str(pkg["ea"]._repo_root())
    assert "Do not open a thread" in calls["append_system"]
    tools = calls["extra_allowed_tools"]
    assert "lesson_remove" not in tools
    assert "lesson_patch" in tools
    assert "skill_manage" in tools
    assert "evolve_mark_curator_report_applied" in tools
    assert {"evolve_mark_curator_report_applied", "lesson_get", "broadcast"} <= set(calls["_required_tools"])
    assert "Bash" not in tools and "Edit" not in tools
    prompt = calls["prompt"]
    assert "Curator REPORT" in prompt
    assert str(report.resolve()) in prompt
    assert "PATCH: stale-skill" in prompt
    assert "Do NOT call brief()" in prompt
    assert "NEVER touch entries marked [PROTECTED]" in prompt
    assert "Do not use Bash" in prompt
    assert "gh pr create" not in prompt


def test_apply_curator_report_reports_returned_spawn_error(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    report = _write_report(pkg)
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: "ERR spawn_reservation_failed=busy",
    )

    out = pkg["ea"].apply_curator_report(str(report))

    assert out == "spawn_error: spawn_reservation_failed=busy"


def test_authorized_curator_report_writer_is_applied_once(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(
        tmp_path,
        monkeypatch,
        write_origin="curator",
        spawned_child="1",
    )
    from threadkeeper import curator
    from threadkeeper.curator_snapshots import PASS_ID_ENV

    pass_id = "20260804T120000"
    report_name = f"REPORT-{pass_id}.md"
    monkeypatch.setenv(PASS_ID_ENV, pass_id)
    conn = pkg["db"].get_db()
    launch = curator._new_curator_launch(pass_id, None, 0, 0)
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, role, write_origin) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            "tk_curator_report", 1, "parent", _FAKE_CID, str(tmp_path),
            "curator assignment", int(time.time()), "curator", "curator",
        ),
    )
    curator._record_curator_child_launch(
        conn, launch, "tk_curator_report", _FAKE_CID,
    )
    conn.commit()
    write_report = _tool(pkg, "curator_report_write")
    assert write_report(
        pass_id=pass_id,
        content="# Curator report\n\nPATCH: stale-skill\n\nCURATOR_PASS_COMPLETE",
    ).startswith("ok path=")
    # The foreground daemon consumes the child report after the handoff.
    from threadkeeper import config
    monkeypatch.setattr(config, "SPAWNED_CHILD", False)
    conn.close()
    conn = pkg["db"].get_db()
    report = tmp_path / "curator" / report_name
    calls = {}
    _mock_spawn(monkeypatch, calls)

    assert pkg["ea"].apply_curator_report(str(report)).startswith(
        f"spawned curator_report={report_name}"
    )
    digest = pkg["ea"].curator_report_sha256(report.read_text())
    assert pkg["ea"].mark_curator_report_applied(
        conn, str(report), digest, "no changes needed",
    ) == f"ok report={report_name} applied=1"
    assert pkg["ea"].apply_curator_report(str(report)) == (
        f"ERR report_already_applied={report_name}"
    )
    assert f"REPORT_SHA256\n-------------\n{digest}" in calls["prompt"]


def test_pending_curator_reports_enumerates_every_batch_in_one_pass(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    pass_id = "manifest-pass"
    now = int(time.time())
    conn.execute(
        "INSERT INTO curator_passes "
        "(pass_id, inventory_fingerprint, expected_batches, mode, "
        "audit_manifest_path, created_at, updated_at, completed_at, endorsed_at) "
        "VALUES (?, 'a', 2, 'advisory', '/tmp/audit.json', ?, ?, ?, ?)",
        (pass_id, now, now, now, now),
    )
    conn.commit()
    reports = [
        _write_report(pkg, name=f"REPORT-{pass_id}-batch-{index:03d}-of-002.md")
        for index in (1, 2)
    ]
    for index, report in enumerate(reports, start=1):
        conn.execute(
            "INSERT INTO curator_batches "
            "(pass_id, batch_index, report_name, state, completed_at, "
            "provenance_sha256) VALUES (?, ?, ?, 'complete', ?, ?)",
            (
                pass_id, index, report.name, now,
                pkg["ea"].curator_report_sha256(report.read_text()),
            ),
        )
    conn.commit()

    assert pkg["ea"]._pending_curator_reports(conn) == reports
    first_digest = pkg["ea"].curator_report_sha256(reports[0].read_text())
    assert pkg["ea"].mark_curator_report_applied(
        conn, str(reports[0]), first_digest, "handled first batch",
    ).endswith("applied=1")
    assert pkg["ea"]._pending_curator_reports(conn) == [reports[1]]


def test_apply_curator_report_requires_complete_unapplied_report(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    incomplete = _write_report(pkg, complete=False)
    assert (
        pkg["ea"].apply_curator_report(str(incomplete))
        == f"ERR report_incomplete={incomplete.name}"
    )
    complete = _write_report(pkg, name="REPORT-20260611T130000.md")
    out = pkg["ea"].mark_curator_report_applied(
        pkg["db"].get_db(),
        str(complete),
        pkg["ea"].curator_report_sha256(complete.read_text()),
        "already handled",
    )
    assert "applied=1" in out
    assert (
        pkg["ea"].apply_curator_report(str(complete))
        == f"ERR report_already_applied={complete.name}"
    )


def test_curator_applier_rejects_completion_marker_inside_partial_report(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    path = _write_report(pkg, complete=False)
    path.write_text("AUDIT_INCOMPLETE: continue before issuing CURATOR_PASS_COMPLETE.\n")
    conn = pkg["db"].get_db()

    assert not pkg["ea"]._is_complete_curator_report(path)
    assert pkg["ea"].apply_curator_report(str(path)) == f"ERR report_incomplete={path.name}"
    assert pkg["ea"].mark_curator_report_applied(
        conn, str(path), pkg["ea"].curator_report_sha256(path.read_text()), "partial",
    ) == f"ERR report_incomplete={path.name}"


def test_mark_curator_report_applied_tool_records_idempotency_event(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    report = _write_report(pkg)
    tool = _tool(pkg, "evolve_mark_curator_report_applied")

    digest = pkg["ea"].curator_report_sha256(report.read_text())
    out = tool(
        report_path=str(report),
        report_sha256=digest,
        summary="patched=1 skipped=2",
    )

    assert out == f"ok report={report.name} applied=1"
    conn = pkg["db"].get_db()
    row = conn.execute(
        "SELECT target, summary FROM events "
        "WHERE kind='curator_report_applied'"
    ).fetchone()
    assert row["target"] == str(report.resolve())
    assert row["summary"] == f"sha256={digest} patched=1 skipped=2"
    assert tool(
        report_path=str(report), report_sha256=digest, summary="again",
    ).endswith(
        "already_applied=1"
    )


def test_apply_curator_report_rejects_forged_unprovenanced_report(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    forged = _write_report(pkg, provenanced=False)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    assert pkg["ea"].apply_curator_report(str(forged)) == (
        f"ERR report_unprovenanced={forged.name}"
    )
    assert calls == {}


def test_apply_curator_report_rejects_report_changed_after_provenance(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    report = _write_report(pkg)
    report.write_text(
        "# forged replacement\n\nCURATOR_PASS_COMPLETE\n", encoding="utf-8",
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    assert pkg["ea"].apply_curator_report(str(report)) == (
        f"ERR report_unprovenanced={report.name}"
    )
    assert calls == {}


def test_evolve_apply_status_includes_curator_completion_events(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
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

    out = _tool(pkg, "evolve_apply_status")()
    assert "recent apply events" in out
    assert "curator_report_applied: Applied 4 lesson consolidations" in out
    assert out.index("curator_report_applied") < out.index("evolve_apply_pass")


def test_open_roadmap_issues_requires_approval_and_skips_applied(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [
                _issue(3, "adapter fallback", labels=("enhancement",)),
                _issue(2, "hot config", labels=("roadmap", "enhancement")),
                _issue(1, "ingest verification", labels=("roadmap",)),
            ],
            "",
        ),
    )
    pkg["ea"].mark_roadmap_issue_applied(
        conn, 1, "https://github.com/o/r/pull/10"
    )

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert [int(i["number"]) for i in issues] == [2]


def test_open_roadmap_issues_requeues_closed_unmerged_applied_marker(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Retry rejected PR")], ""),
    )
    pkg["ea"].mark_roadmap_issue_applied(
        conn, 6, "https://github.com/o/r/pull/60"
    )

    class _Proc:
        returncode = 0
        stdout = json.dumps([
            {
                "number": 60,
                "state": "CLOSED",
                "mergedAt": None,
                "headRefName": "roadmap/issue-6-retry-rejected-pr-abcdef",
                "url": "https://github.com/o/r/pull/60",
            }
        ])
        stderr = ""

    calls = []

    def _run_gh(cmd, **kwargs):
        calls.append(cmd)
        return _Proc()

    monkeypatch.setattr(pkg["ea"], "_run_gh", _run_gh)

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert [int(i["number"]) for i in issues] == [6]
    assert pkg["ea"]._roadmap_issue_applied(conn, 6) is False
    row = conn.execute(
        "SELECT summary FROM events WHERE kind='roadmap_issue_requeued' "
        "AND target='6'"
    ).fetchone()
    assert "closed_unmerged pr=#60" in row["summary"]
    assert any("--state" in c and "all" in c for c in calls)


def test_open_roadmap_issues_keeps_open_applied_pr_out(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Open PR")], ""),
    )
    pkg["ea"].mark_roadmap_issue_applied(
        conn, 6, "https://github.com/o/r/pull/60"
    )

    class _Proc:
        returncode = 0
        stdout = json.dumps([
            {
                "number": 60,
                "state": "OPEN",
                "mergedAt": None,
                "headRefName": "roadmap/issue-6-open-pr-abcdef",
                "url": "https://github.com/o/r/pull/60",
            }
        ])
        stderr = ""

    monkeypatch.setattr(pkg["ea"], "_run_gh", lambda *a, **k: _Proc())

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert issues == []
    assert pkg["ea"]._roadmap_issue_applied(conn, 6) is True
    row = conn.execute(
        "SELECT 1 FROM events WHERE kind='roadmap_issue_requeued' "
        "AND target='6'"
    ).fetchone()
    assert row is None


def test_open_roadmap_issues_keeps_merged_applied_pr_out(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Merged PR")], ""),
    )
    pkg["ea"].mark_roadmap_issue_applied(
        conn, 6, "https://github.com/o/r/pull/60"
    )

    class _Proc:
        returncode = 0
        stdout = json.dumps([
            {
                "number": 60,
                "state": "MERGED",
                "mergedAt": "2026-06-17T12:00:00Z",
                "headRefName": "roadmap/issue-6-merged-pr-abcdef",
                "url": "https://github.com/o/r/pull/60",
            }
        ])
        stderr = ""

    monkeypatch.setattr(pkg["ea"], "_run_gh", lambda *a, **k: _Proc())

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert issues == []
    assert pkg["ea"]._roadmap_issue_applied(conn, 6) is True


def test_open_roadmap_issues_requeued_marker_obeys_attempt_cap(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(pkg["ea"], "ROADMAP_ISSUE_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Rejected too often")], ""),
    )
    _seed_attempts(conn, pkg["ea"], 6, 1, created_at=int(time.time()) - 999999)
    pkg["ea"].mark_roadmap_issue_applied(
        conn, 6, "https://github.com/o/r/pull/60"
    )

    class _Proc:
        returncode = 0
        stdout = json.dumps([
            {
                "number": 60,
                "state": "CLOSED",
                "mergedAt": None,
                "headRefName": "roadmap/issue-6-rejected-too-often-abcdef",
                "url": "https://github.com/o/r/pull/60",
            }
        ])
        stderr = ""

    monkeypatch.setattr(pkg["ea"], "_run_gh", lambda *a, **k: _Proc())

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert issues == []
    assert pkg["ea"]._roadmap_issue_applied(conn, 6) is False
    state, attempts, _ = pkg["ea"]._classify_roadmap_issue(
        conn, 6, time.time()
    )
    assert (state, attempts) == ("dead_letter", 1)


def test_open_roadmap_issues_defers_claim_reads_until_dispatch(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [
                _issue(1, "claimed issue"),
                _issue(2, "free issue"),
            ],
            "",
        ),
    )

    def _comments(issue_number, repo_root=None):
        raise AssertionError("candidate collection must not read claim comments")

    monkeypatch.setattr(pkg["ea"], "_fetch_issue_comments", _comments)

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert [int(i["number"]) for i in issues] == [1, 2]


def test_apply_roadmap_issue_allows_stale_claim(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(1, "stale claim")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        lambda issue_number, repo_root=None: (
            [_claim_comment("2026-06-12T12:00:00Z")],
            "",
        ),
    )
    monkeypatch.setattr(pkg["ea"].time, "time", lambda: 1781438400.0)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue()

    assert out.startswith("spawned roadmap_issue=#1"), out
    assert "ISSUE #1: stale claim" in calls["prompt"]


def test_open_roadmap_issues_skips_untrusted_author(tmp_path, monkeypatch):
    # #63: this repo is public; an issue from a non-trusted author must NOT be
    # auto-picked-up. Trusted associations pass; NONE/CONTRIBUTOR are skipped.
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [
                _issue(1, "from owner", author_association="OWNER"),
                _issue(2, "from outsider", author_association="NONE"),
                _issue(3, "from member", author_association="MEMBER"),
                _issue(4, "from drive-by", author_association="CONTRIBUTOR"),
            ],
            "",
        ),
    )

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    # Only OWNER (#1) and MEMBER (#3) survive the gate.
    assert [int(i["number"]) for i in issues] == [1, 3]


def test_open_roadmap_issues_trust_label_promotes_untrusted_author(
    tmp_path, monkeypatch,
):
    # A maintainer-applied trust label is an explicit human endorsement: on a
    # public repo only collaborators can label, so it bypasses the author gate.
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "EVOLVE_TRUST_LABELS", ["approved"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [
                _issue(1, "untrusted, no label", labels=("enhancement",),
                       author_association="NONE"),
                _issue(2, "untrusted, promoted",
                       labels=("roadmap", "enhancement", "approved"),
                       author_association="NONE"),
            ],
            "",
        ),
    )

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert [int(i["number"]) for i in issues] == [2]


def test_approval_and_trust_are_independent_in_queue_and_status(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    monkeypatch.setattr(ea, "EVOLVE_TRUST_LABELS", ["trusted"])
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo_root=None: ([
        _issue(1, "ordinary", labels=()),
        _issue(2, "generic", labels=("bug",), body="Please implement roadmap"),
        _issue(3, "approved", labels=("roadmap",)),
        _issue(4, "untrusted", labels=("roadmap",), author_association="NONE"),
        _issue(5, "promoted", labels=("roadmap", "trusted"), author_association="NONE"),
        _issue(6, "skip", labels=("roadmap", "needs-design")),
        _issue(7, "trust alone", labels=("trusted",), author_association="NONE"),
        _issue(8, "neither", labels=(), author_association="NONE"),
    ], ""))
    diagnostics = {}
    issues, err, skipped = ea._open_roadmap_issue_candidates(conn, diagnostics=diagnostics)
    assert err == ""
    assert [issue["number"] for issue in issues] == [3, 5]
    assert skipped == [(6, "needs-design")]
    assert diagnostics == {"missing_approval": [1, 2, 7, 8], "untrusted": [4, 8]}
    status = _tool(pkg, "evolve_apply_status")()
    assert "roadmap_missing_approval=4" in status
    assert "roadmap_untrusted=2" in status
    assert "roadmap_label_skipped=1" in status


def test_manual_override_does_not_approve_automatic_queue(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    issue = _issue(1, "manual", labels=(), author_association="NONE")
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo_root=None: ([issue], ""))
    calls = {}
    _mock_spawn(monkeypatch, calls)
    assert "missing_approval=1(#1)" in ea.apply_roadmap_issue()
    assert ea.apply_roadmap_issue(issue_number=1).startswith("spawned roadmap_issue=#1")
    issues, err = ea._open_roadmap_issues(pkg["db"].get_db())
    assert err == ""
    assert issues == []


def test_queue_reports_missing_approval_and_other_skip_reasons(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo_root=None: ([
        _issue(1, "tracking", labels=()),
        _issue(2, "untrusted", author_association="NONE"),
        _issue(3, "blocked", labels=("needs-design",)),
    ], ""))
    out = ea.apply_roadmap_issue()
    assert "missing_approval=1(#1)" in out
    assert "untrusted=1(#2)" in out
    assert "#3 label needs-design" in out
    assert "skipped: label needs-design" in ea.apply_roadmap_issue(issue_number=3)
    daemon_out = ea.run_evolve_apply_pass(force=True)
    assert "missing_approval=1(#1)" in daemon_out
    assert "untrusted=1(#2)" in daemon_out
    assert "#3 label needs-design" in daemon_out


def test_daemon_dispatches_only_approved_issue(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo_root=None: ([
        _issue(1, "tracking", labels=()),
        _issue(2, "untrusted", author_association="NONE"),
        _issue(3, "blocked", labels=("roadmap", "needs-design")),
        _issue(4, "approved"),
    ], ""))
    calls = {}
    _mock_spawn(monkeypatch, calls)
    assert ea.run_evolve_apply_pass(force=True).startswith("spawned roadmap_issue=#4")
    assert "ISSUE #4: approved" in calls["prompt"]


def test_open_roadmap_issues_exact_mode_bypasses_author_gate(
    tmp_path, monkeypatch,
):
    # Naming an exact issue number is itself the human promotion the gate
    # requires, so enforce_author_trust=False keeps the untrusted issue.
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(7, "outsider issue", author_association="NONE")], ""
        ),
    )

    gated, _ = pkg["ea"]._open_roadmap_issues(conn)
    assert [int(i["number"]) for i in gated] == []

    promoted, err = pkg["ea"]._open_roadmap_issues(
        conn, enforce_author_trust=False,
    )
    assert err == ""
    assert [int(i["number"]) for i in promoted] == [7]


def test_open_roadmap_issues_skips_denylisted_labels(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [
                _issue(1, "human discussion", labels=("roadmap", "discussion")),
                _issue(2, "blocked work", labels=("roadmap", "blocked")),
                _issue(3, "ready work", labels=("roadmap", "enhancement")),
                _issue(4, "human reserved", labels=("Help Wanted",)),
            ],
            "",
        ),
    )

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert [int(i["number"]) for i in issues] == [3]


def test_apply_roadmap_issue_exact_reports_denylisted_label(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [
                _issue(1, "human discussion", labels=("roadmap", "discussion")),
                _issue(2, "ready work"),
            ],
            "",
        ),
    )

    def _boom(**kw):
        raise AssertionError("denylisted exact issue must not spawn")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue(issue_number=1)

    assert out == "ERR roadmap_issue_skipped=1: skipped: label discussion"


def test_fetch_open_issues_maps_rest_payload_and_filters_prs(
    tmp_path, monkeypatch,
):
    # #63: _fetch_open_issues now uses the REST API (gh issue list can't return
    # author_association). Verify the shape mapping and that PRs are dropped.
    pkg = _bootstrap(tmp_path, monkeypatch)
    rest_payload = [
        _rest_issue(10, "real issue"),
        _rest_issue(11, "a pull request", labels=(), pull_request=True),
    ]
    calls = []

    class _Proc:
        returncode = 0
        stdout = json.dumps([rest_payload])
        stderr = ""

    def _run(cmd, **kwargs):
        calls.append(cmd)
        return _Proc()

    monkeypatch.setattr(pkg["ea"].subprocess, "run", _run)

    issues, err = pkg["orig"]["_fetch_open_issues"]()

    assert err == ""
    assert [int(i["number"]) for i in issues] == [10]  # PR #11 filtered out
    only = issues[0]
    assert only["url"] == "https://github.com/o/r/issues/10"  # html_url, not api
    assert only["authorAssociation"] == "OWNER"
    assert only["authorLogin"] == "po4erk91"
    assert pkg["ea"]._issue_labels(only) == ["roadmap"]
    assert "--include" in calls[0]
    assert "--paginate" in calls[0]
    assert "--slurp" not in calls[0]
    endpoint = calls[0][-1]
    assert "sort=created" in endpoint
    assert "direction=asc" in endpoint
    assert "per_page=100" in endpoint


def test_open_roadmap_issues_fetches_past_old_50_window_and_keeps_fifo(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues", pkg["orig"]["_fetch_open_issues"],
    )
    # Simulate two REST pages so the candidate set crosses the historical
    # 50-item gh issue-list window. The first startable candidate must still be
    # the oldest issue number, not the newest issue from the first page.
    rest_payload = [
        [_rest_issue(n) for n in range(1, 51)],
        [_rest_issue(n) for n in range(51, 56)],
    ]

    class _Proc:
        returncode = 0
        stdout = json.dumps(rest_payload)
        stderr = ""

    monkeypatch.setattr(pkg["ea"].subprocess, "run", lambda *a, **k: _Proc())

    issues, err = pkg["ea"]._open_roadmap_issues(conn)

    assert err == ""
    assert len(issues) == 55
    assert [int(i["number"]) for i in issues[:5]] == [1, 2, 3, 4, 5]


def test_fetch_open_issues_warns_when_candidate_window_truncates(
    tmp_path, monkeypatch, caplog,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(pkg["ea"], "ROADMAP_ISSUE_FETCH_LIMIT", 50)
    rest_payload = [[_rest_issue(n) for n in range(1, 56)]]

    class _Proc:
        returncode = 0
        stdout = json.dumps(rest_payload)
        stderr = ""

    monkeypatch.setattr(pkg["ea"].subprocess, "run", lambda *a, **k: _Proc())

    with caplog.at_level(logging.WARNING, logger="threadkeeper.evolve_applier"):
        issues, err = pkg["orig"]["_fetch_open_issues"]()

    assert err == ""
    assert len(issues) == 50
    assert [int(i["number"]) for i in issues[:3]] == [1, 2, 3]
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "55 open GitHub issues exceeds roadmap issue fetch window 50" in msg
        and "5 newest issue(s) not considered" in msg
        for msg in messages
    )


def test_conflicted_applier_prs_filters_to_same_repo_applier_branches(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: (
            [
                _pr(10, "roadmap dirty", head="roadmap/issue-10-x-aaaaaa"),
                _pr(11, "clean", head="roadmap/issue-11-y-bbbbbb",
                    merge_state="CLEAN", mergeable="MERGEABLE"),
                _pr(12, "legacy evolve dirty", head="evolve/apply-12-brief"),
                _pr(13, "human branch dirty", head="feature/manual-fix"),
                _pr(14, "fork dirty", head="roadmap/issue-14-z-cccccc",
                    cross_repo=True),
            ],
            "",
        ),
    )

    prs, err = pkg["ea"]._conflicted_applier_prs()

    assert err == ""
    assert [int(pr["number"]) for pr in prs] == [10, 12]


def test_fetch_open_prs_reads_mergeability_fields(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    calls = []

    class _Proc:
        returncode = 0
        stdout = json.dumps([
            _pr(22, "Conflicted PR", head="roadmap/issue-22-conflict-aaaaaa")
        ])
        stderr = ""

    def _run(cmd, **kwargs):
        calls.append(cmd)
        return _Proc()

    monkeypatch.setattr(pkg["ea"].subprocess, "run", _run)

    prs, err = pkg["orig"]["_fetch_open_prs"]()

    assert err == ""
    assert [int(pr["number"]) for pr in prs] == [22]
    gh_call = next(cmd for cmd in calls if cmd[:3] == ["gh", "pr", "list"])
    joined = " ".join(gh_call)
    assert "mergeStateStatus" in joined
    assert "mergeable" in joined
    assert "isCrossRepository" in joined
    assert "headRefOid" in joined
    assert "statusCheckRollup" in joined
    assert "author,body" in joined
    assert "--limit 1000" in joined


def test_apply_conflicted_pr_builds_repair_spawn(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: (
            [_pr(44, "Resolve roadmap branch", head="roadmap/issue-44-fix")],
            "",
        ),
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_conflicted_pr()

    assert out.startswith("spawned conflicted_pr=#44"), out
    assert calls["role"] == "evolve_applier"
    assert calls["write_origin"] == "evolve_apply"
    assert calls["permission_mode"] == "bypassPermissions"
    tools = calls["extra_allowed_tools"]
    assert "Bash" in tools and "Edit" in tools and "Write" in tools
    prompt = calls["prompt"]
    assert "PULL REQUEST #44" in prompt
    assert "repair merge conflicts" in prompt
    assert "git checkout -B roadmap/issue-44-fix origin/roadmap/issue-44-fix" in prompt
    assert "git merge --no-edit origin/main" in prompt
    assert "git push origin roadmap/issue-44-fix" in prompt
    # Landing is the parent's job now: the child pushes and stops.
    assert "Do NOT run `gh pr merge`" in prompt
    assert "gh pr merge 44" not in prompt
    assert "gh pr checks 44 --watch" not in prompt
    assert "--auto" not in prompt
    assert "gh pr create" not in prompt
    assert "Never push to main and never merge the PR" in prompt
    assert "evolve_mark_roadmap_issue_applied" not in tools
    assert "evolve_mark_applied" not in tools
    assert "Do NOT call" in prompt


def test_apply_conflicted_pr_reports_returned_spawn_error(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: (
            [_pr(44, "Resolve roadmap branch", head="roadmap/issue-44-fix")],
            "",
        ),
    )
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: "ERR spawn_reservation_failed=busy",
    )

    out = pkg["ea"].apply_conflicted_pr()

    assert out == "spawn_error conflicted_pr=#44: spawn_reservation_failed=busy"


# ── PR landing sweep: merge green applier PRs, update behind ones ──────────

def _green(number, **kw):
    return _pr(number, merge_state="CLEAN", mergeable="MERGEABLE", **kw)


def _behind(number, **kw):
    return _pr(number, merge_state="BEHIND", mergeable="MERGEABLE", **kw)


def _fake_landing_gh(monkeypatch, pkg, results=None):
    """Capture landing `gh api` writes. `results` maps a substring of the
    command to the error the fake returns; anything else succeeds."""
    calls = []

    def _fake(cmd, repo_root, what):
        calls.append((what, cmd))
        joined = " ".join(cmd)
        for needle, err in (results or {}).items():
            if needle in joined:
                return err
        return ""

    monkeypatch.setattr(pkg["ea"], "_run_landing_gh", _fake)
    return calls


def test_pr_landing_action_lands_only_the_owners_prs(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)

    def action(pr, owner="po4erk91"):
        return pkg["ea"]._pr_landing_action(pr, owner)

    assert action(_pr(1)) == "repair"
    assert action(_behind(2)) == "update"
    assert action(_green(3)) == "merge"
    assert action(_pr(4, merge_state="HAS_HOOKS", mergeable="MERGEABLE")) == (
        "merge"
    )
    # Pending/red checks, unstable, and not-yet-computed states wait.
    for state in ("BLOCKED", "UNSTABLE", "UNKNOWN", ""):
        assert action(_pr(5, merge_state=state, mergeable="MERGEABLE")) == (
            "wait"
        )
    # A green applier draft is taken out of draft; a hand-made draft waits.
    assert action(_green(6, draft=True)) == "ready"
    assert action(_green(18, draft=True, head="fix/manual")) == "wait"
    assert action(_green(7, base="release")) == "wait"
    headless = _green(8)
    headless["headRefOid"] = ""
    assert action(headless) == "wait"
    # Reviewer branches carry ownership; manual and fork branches do not.
    assert action(_green(9, head="docs/roadmap-audit-2026-10-10")) == "merge"
    assert action(_green(10, head="fix/manual", cross_repo=True)) == "wait"
    assert action(_green(18, head="fix/manual")) == "wait"
    assert action(_behind(19, head="fix/manual")) == "wait"
    assert action(_green(20, cross_repo=True)) == "wait"
    assert action(_behind(21, cross_repo=True)) == "wait"
    assert action(_pr(22, draft=True, head="fix/manual")) == "wait"
    assert action(_pr(23, base="release")) == "wait"
    assert action(_pr(11, head="fix/manual")) == "wait"
    assert action(_pr(12, cross_repo=True)) == "wait"
    # Another account's PR is never touched, whatever its branch or state.
    assert action(_green(13, author="collaborator")) == ""
    assert action(_pr(14, author="collaborator")) == ""
    assert action(_behind(15, author="app/dependabot")) == ""
    assert action(_green(16, author="PO4ERK91")) == "merge"
    assert action(_green(17), owner="") == ""

    monkeypatch.setattr(pkg["ea"], "EVOLVE_AUTOLAND", False)
    assert action(_green(3)) == "wait"
    assert action(_behind(2)) == "wait"
    assert action(_green(6, draft=True)) == "wait"
    assert action(_unstable(19, checks=_RED)) == "wait"
    assert action(_pr(1)) == "repair"


def _unstable(number, **kw):
    return _pr(number, merge_state="UNSTABLE", mergeable="MERGEABLE", **kw)


def test_pr_landing_action_reads_check_results(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)

    def action(pr):
        return pkg["ea"]._pr_landing_action(pr, "po4erk91")

    # A finished red check on an applier PR is fixed; a hand-made PR waits.
    assert action(_unstable(1, checks=_RED)) == "fix"
    assert action(_unstable(2, checks=_RED, head="docs/manual")) == "wait"
    assert action(_unstable(3, checks=_checks("ERROR"))) == "fix"
    assert action(_unstable(4, checks=_checks(("COMPLETED", "TIMED_OUT")))) == (
        "fix"
    )
    # Checks still running wait, even when one has already failed.
    assert action(_unstable(5, checks=_RUNNING)) == "wait"
    assert action(_unstable(6, checks=_checks("PENDING"))) == "wait"
    # Behind the base comes first: CI reruns on the newest base anyway.
    assert action(_behind(7, checks=_RED)) == "update"
    # Applier drafts: green is marked ready, red is fixed, running waits.
    draft = {"merge_state": "BLOCKED", "mergeable": "MERGEABLE", "draft": True}
    assert action(_pr(8, checks=_ALL_GREEN, **draft)) == "ready"
    assert action(_pr(9, checks=_RED, **draft)) == "fix"
    assert action(_pr(10, checks=_RUNNING, **draft)) == "wait"
    assert action(_green(11, checks=_ALL_GREEN)) == "merge"


def test_applier_pr_queue_fails_closed_without_the_owner_login(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    monkeypatch.setattr(
        ea, "_fetch_open_prs",
        lambda repo_root=None: (
            [_green(2), _pr(1), _green(3, author="collaborator")], "",
        ),
    )

    queue, err = ea._applier_pr_queue()
    assert err == ""
    assert [(a, int(pr["number"])) for a, pr in queue] == [
        ("repair", 1), ("merge", 2),
    ]

    monkeypatch.setattr(
        ea, "_gh_viewer_login",
        lambda repo_root=None: ("", "gh_viewer_failed: HTTP 401"),
    )
    assert ea._applier_pr_queue() == ([], "gh_viewer_failed: HTTP 401")


@pytest.mark.parametrize("state", ["CLEAN", "BEHIND", "DIRTY"])
def test_automation_markers_control_manual_branch_ownership(
    tmp_path, monkeypatch, state,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    action = ea._pr_landing_action
    pr = _pr(30, head="maintenance/old-curator-pr", merge_state=state,
             mergeable="CONFLICTING" if state == "DIRTY" else "MERGEABLE")
    assert action(pr, "po4erk91") == "wait"
    pr["body"] = ea.APPLIER_PR_MARKER
    expected = {"CLEAN": "merge", "BEHIND": "update", "DIRTY": "repair"}
    assert action(pr, "po4erk91") == expected[state]
    pr["isCrossRepository"] = True
    assert action(pr, "po4erk91") == "wait"
    del pr["isCrossRepository"]
    assert action(pr, "po4erk91") == "wait"
    pr["isCrossRepository"] = False
    pr["body"] = "Example marker: " + ea.APPLIER_PR_MARKER
    assert action(pr, "po4erk91") == "wait"
    pr["body"] = ea.ROADMAP_DOC_PR_MARKER
    assert action(pr, "po4erk91") == ("wait" if state == "DIRTY" else expected[state])
    pr["body"] += "\n" + ea.APPLIER_PR_MARKER
    assert action(pr, "po4erk91") == "wait"


@pytest.mark.parametrize("head", ["roadmap/manual", "evolve/manual", "evolve/apply-x-test"])
def test_branch_prefix_alone_does_not_prove_ownership(tmp_path, monkeypatch, head):
    pkg = _bootstrap(tmp_path, monkeypatch)
    assert pkg["ea"]._pr_landing_action(_green(30, head=head), "po4erk91") == "wait"


@pytest.mark.parametrize("head,kind,requeued", [
    ("roadmap/issue-30-test-abcdef", "roadmap_issue_applied", "roadmap_issue_requeued"),
    ("evolve/apply-30-test", "evolve_applied", None),
])
def test_pr_queue_cross_checks_available_handoff_ledger(
    tmp_path, monkeypatch, head, kind, requeued,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    pr = _green(31, head=head)
    monkeypatch.setattr(ea, "_fetch_open_prs", lambda repo_root=None: ([pr], ""))

    def queued_action():
        queue, err = ea._applier_pr_queue()
        assert err == ""
        return queue[0]

    # A deterministic branch is portable evidence on a host with no ledger.
    assert queued_action()[0] == "merge"

    def handoff(summary, event_kind=kind):
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES ('test', ?, '30', ?, 1)", (event_kind, summary),
        )
        conn.commit()

    handoff(pr["url"])
    assert queued_action()[0] == "merge"
    # Another repository's same PR number is not this handoff.
    handoff(pr["url"].replace("/o/r/", "/other/repo/"))
    action, skipped = queued_action()
    assert action == "wait"
    assert "stale_or_mismatched_handoff" in skipped["automationOwnershipWaitReason"]
    handoff("")
    assert queued_action()[0] == "wait"
    handoff(pr["url"])
    assert queued_action()[0] == "merge"
    if requeued:
        handoff(pr["url"], requeued)
        assert queued_action()[0] == "wait"


def test_pr_queue_ledger_failure_fails_closed(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    monkeypatch.setattr(ea, "_fetch_open_prs", lambda repo_root=None: ([_green(30)], ""))
    conn.execute("ALTER TABLE events RENAME TO unavailable_events")
    queue, err = ea._applier_pr_queue()
    assert err == ""
    assert queue[0][0] == "wait"
    assert "handoff_ledger_unavailable" in queue[0][1]["automationOwnershipWaitReason"]


def test_landing_sweep_keeps_unowned_prs_read_only_and_visible(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    prs = [_green(1, head="fix/manual"), _behind(2, head="fix/manual"),
           _green(3, cross_repo=True), _behind(4, cross_repo=True)]
    # Curator maintenance completion alone never grants ownership of a PR.
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES ('test', 'curator_report_applied', 'report', ?, 1)", (prs[0]["url"],),
    )
    conn.commit()
    monkeypatch.setattr(ea, "_fetch_open_prs", lambda repo_root=None: (prs, ""))
    calls = _fake_landing_gh(monkeypatch, pkg)
    queue, err = ea._applier_pr_queue()
    assert err == ""
    assert [action for action, _ in queue] == ["wait"] * 4
    assert ea._land_applier_prs(conn, queue, tmp_path) == ""
    assert calls == []
    status = _tool(pkg, "evolve_apply_status")()
    assert "#1  wait  CLEAN  fix/manual" in status
    assert "#2  wait  BEHIND  fix/manual" in status
    assert "not_automation_owned: missing_ownership_signal" in status
    assert "not_automation_owned: fork_or_unknown_repository" in status


def test_pr_queue_rechecks_current_account(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    prs = [_green(1), _green(2, author="collaborator")]
    monkeypatch.setattr(ea, "_fetch_open_prs", lambda repo_root=None: (prs, ""))
    assert [pr["number"] for _, pr in ea._applier_pr_queue()[0]] == [1]
    monkeypatch.setattr(ea, "_gh_viewer_login", lambda repo_root=None: ("collaborator", ""))
    assert [pr["number"] for _, pr in ea._applier_pr_queue()[0]] == [2]


def test_applier_prompts_retain_explicit_ownership_marker(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    assert ea.APPLIER_PR_MARKER in ea.build_apply_prompt(1, "test", "", repo_root=tmp_path)
    assert ea.APPLIER_PR_MARKER in ea.build_roadmap_issue_apply_prompt(_issue(1, "Test"), tmp_path)
    assert "roadmap/issue-30-test-abcdef" in ea.build_pr_conflict_repair_prompt(
        _pr(30, head="roadmap/issue-30-test-abcdef"), tmp_path,
    )


def test_gh_viewer_login_reads_and_caches_the_gh_account(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    calls = []
    monkeypatch.setattr(ea, "github_account_key", lambda: "github.com:token-test")

    def _run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "Po4erk91\n", "")

    monkeypatch.setattr(ea.subprocess, "run", _run)
    viewer = pkg["orig"]["_gh_viewer_login"]

    assert viewer(tmp_path) == ("po4erk91", "")
    assert viewer(tmp_path) == ("po4erk91", "")
    gh_calls = [cmd for cmd in calls if cmd[:2] == ["gh", "api"]]
    assert gh_calls == [["gh", "api", "user", "--jq", ".login"]]


def test_gh_viewer_login_refreshes_after_default_account_switch(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    monkeypatch.setattr(ea, "github_account_key", lambda: "github.com:gh-default")
    logins = iter(["po4erk91", "collaborator"])
    monkeypatch.setattr(
        ea, "_run_gh",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, next(logins), ""),
    )
    viewer = pkg["orig"]["_gh_viewer_login"]
    assert viewer(tmp_path) == ("po4erk91", "")
    assert viewer(tmp_path) == ("collaborator", "")


def test_land_applier_prs_merges_oldest_green_then_updates_next(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    calls = _fake_landing_gh(monkeypatch, pkg)
    queue = [
        ("merge", _green(
            10, title="feat: ten", head="roadmap/issue-10-x-aaaaaa",
        )),
        ("merge", _green(11, head="evolve/apply-11-y")),
        ("update", _behind(12)),
    ]

    out = ea._land_applier_prs(conn, queue, tmp_path)

    assert out == "merged=#10 updated=#11"
    assert [what for what, _cmd in calls] == [
        "merge", "delete_branch", "update_branch",
    ]
    merge_cmd = calls[0][1]
    assert merge_cmd[:4] == ["gh", "api", "-X", "PUT"]
    assert "repos/{owner}/{repo}/pulls/10/merge" in merge_cmd
    assert "merge_method=squash" in merge_cmd
    assert f"sha={10:040x}" in merge_cmd
    assert "commit_title=feat: ten (#10)" in merge_cmd
    assert calls[1][1][:4] == ["gh", "api", "-X", "DELETE"]
    assert calls[1][1][-1] == (
        "repos/{owner}/{repo}/git/refs/heads/roadmap/issue-10-x-aaaaaa"
    )
    # #11 was green before #10 merged; strict protection makes it behind now,
    # and only one PR is updated per sweep.
    update_cmd = calls[2][1]
    assert "repos/{owner}/{repo}/pulls/11/update-branch" in update_cmd
    assert f"expected_head_sha={11:040x}" in update_cmd
    rows = conn.execute(
        "SELECT target, summary FROM events WHERE kind=? ORDER BY id",
        (ea.PR_LANDING_KIND,),
    ).fetchall()
    assert [(r["target"], r["summary"].split()[0]) for r in rows] == [
        ("10", "merged"), ("11", "updated"),
    ]


def test_land_applier_prs_falls_through_refused_merge_and_current_branch(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _fake_landing_gh(monkeypatch, pkg, {
        "pulls/20/merge": (
            "gh_merge_failed: Base branch was modified. (HTTP 405)"
        ),
        "pulls/20/update-branch": (
            "gh_update_branch_failed: There are no new commits on the base "
            "branch. (HTTP 422)"
        ),
    })
    queue = [
        ("merge", _green(20)),
        ("merge", _green(21)),
        ("update", _behind(22)),
    ]

    out = pkg["ea"]._land_applier_prs(conn, queue, tmp_path)

    # A refused merge does not starve the next green PR, and an update that
    # finds the branch already current moves on to the next candidate.
    assert out == "merge_failed=#20 merged=#21 updated=#22"


def test_merge_never_deletes_a_fork_or_base_branch(tmp_path, monkeypatch):
    """A fork's head branch is not ours: deleting `heads/<name>` here would
    hit an unrelated same-named branch of this repository."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    calls = _fake_landing_gh(monkeypatch, pkg)
    merge = pkg["ea"]._merge_applier_pr

    assert merge(_green(80, head="fix/x", cross_repo=True), tmp_path) == ""
    assert merge(_green(81, head="main"), tmp_path) == ""
    assert [what for what, _cmd in calls] == ["merge", "merge"]


def test_land_applier_prs_stops_on_github_cooldown(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    calls = _fake_landing_gh(
        monkeypatch, pkg, {"pulls/40/merge": "github_cooldown"}
    )
    queue = [("merge", _green(40)), ("update", _behind(41))]

    out = pkg["ea"]._land_applier_prs(conn, queue, tmp_path)

    assert out == "github_cooldown"
    assert [what for what, _cmd in calls] == ["merge"]


def test_run_landing_gh_maps_cooldown_and_gh_errors(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    results = iter([
        subprocess.CompletedProcess([], ea.GITHUB_RATE_COOLDOWN_EXIT, "", ""),
        subprocess.CompletedProcess(
            [], 1, "",
            "gh: There are no new commits on the base branch. (HTTP 422)\n",
        ),
        subprocess.CompletedProcess([], 0, "{}", ""),
    ])
    monkeypatch.setattr(ea.subprocess, "run", lambda cmd, **kw: next(results))
    real = pkg["orig"]["_run_landing_gh"]
    monkeypatch.setattr(ea, "_run_landing_gh", real)

    assert real(["gh", "api"], tmp_path, "merge") == "github_cooldown"
    assert ea._update_applier_pr_branch(_behind(70), tmp_path) == (
        "no_new_commits"
    )
    assert real(["gh", "api"], tmp_path, "merge") == ""


def test_run_apply_pass_lands_green_pr_and_still_takes_new_work(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: ([_green(50)], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(2, "Hot config")], ""),
    )
    landing = _fake_landing_gh(monkeypatch, pkg)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out.startswith("spawned roadmap_issue=#2"), out
    assert [what for what, _cmd in landing] == ["merge", "delete_branch"]


def test_run_apply_pass_repairs_from_snapshot_after_landing_merge(
    tmp_path, monkeypatch,
):
    """Right after a landing merge GitHub may report UNKNOWN while it
    recomputes mergeability; the repair must still dispatch this pass."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    snapshots = iter([
        [_green(50), _pr(51, head="roadmap/issue-51-conflict-aaaaaa")],
    ])
    recomputing = [_pr(51, merge_state="UNKNOWN", mergeable="UNKNOWN")]
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: (next(snapshots, recomputing), ""),
    )
    landing = _fake_landing_gh(monkeypatch, pkg)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert [what for what, _cmd in landing] == ["merge", "delete_branch"]
    assert out.startswith("spawned conflicted_pr=#51"), out
    assert "PULL REQUEST #51" in calls["prompt"]


def test_run_evolve_landing_pass_gates_and_lands(tmp_path, monkeypatch):
    import os

    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600")
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        ea, "_fetch_open_prs", lambda repo_root=None: ([_green(60)], ""),
    )
    landing = _fake_landing_gh(monkeypatch, pkg)

    monkeypatch.setattr(ea, "EVOLVE_AUTOLAND", False)
    assert ea.run_evolve_landing_pass() == "autoland_off"
    monkeypatch.setattr(ea, "EVOLVE_AUTOLAND", True)

    # Never race a repair child that may be mid-push.
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at) "
        "VALUES (?,?,?,?,?)",
        ("tk_rep", os.getpid(), "/tmp",
         ea.EVOLVE_APPLY_PROMPT_PREFIX + " repairing", int(time.time())),
    )
    conn.commit()
    assert ea.run_evolve_landing_pass() == "git_writer_running n=1"
    assert landing == []
    conn.execute(
        "UPDATE tasks SET ended_at=? WHERE id='tk_rep'", (int(time.time()),)
    )
    conn.commit()

    assert ea.run_evolve_landing_pass() == "merged=#60"
    monkeypatch.setattr(ea, "EVOLVE_APPLY_INTERVAL_S", 0)
    assert ea.run_evolve_landing_pass() == "disabled"


def test_serve_tick_runs_landing_sweep_between_due_passes(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600")
    ea = pkg["ea"]
    monkeypatch.setattr(
        ea, "run_evolve_apply_pass", lambda force=False: "full",
    )
    monkeypatch.setattr(ea, "run_evolve_landing_pass", lambda: "landing")

    monkeypatch.setattr(ea, "_pass_due", lambda conn, now_t: True)
    assert ea._serve_tick() == "full"
    monkeypatch.setattr(ea, "_pass_due", lambda conn, now_t: False)
    assert ea._serve_tick() == "landing"


# ── one open applier PR at a time ───────────────────────────────────────────

_NO_NEW_COMMITS = (
    "gh_update_branch_failed: There are no new commits on the base branch. "
    "(HTTP 422)"
)


def _queue_prs(monkeypatch, pkg, prs):
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs", lambda repo_root=None: (list(prs), ""),
    )


def _last_pass_summary(conn):
    row = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_apply_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return row["summary"] if row else ""


def _no_spawn(monkeypatch):
    import threadkeeper.tools.spawn as spawn_mod

    def _boom(**kw):
        raise AssertionError("no child may start while the PR only waits")

    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)


def test_land_applier_prs_marks_oldest_green_draft_ready(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    calls = _fake_landing_gh(monkeypatch, pkg)
    draft = {"merge_state": "BLOCKED", "mergeable": "MERGEABLE", "draft": True}
    queue = [
        ("ready", _pr(30, checks=_ALL_GREEN, **draft)),
        ("ready", _pr(31, checks=_ALL_GREEN, **draft)),
        ("update", _behind(32)),
    ]

    out = pkg["ea"]._land_applier_prs(conn, queue, tmp_path)

    assert out == "ready=#30 updated=#32"
    assert calls[0] == ("ready", ["gh", "pr", "ready", "30"])
    assert [what for what, _cmd in calls] == ["ready", "update_branch"]


def test_open_applier_pr_holds_back_new_work(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    _add_evolve(conn, "older promoted code change", status="promoted",
                created_at=1000)
    _write_report(pkg)
    monkeypatch.setattr(
        ea, "_fetch_open_issues",
        lambda repo_root=None: ([_issue(2, "Hot config")], ""),
    )
    _queue_prs(monkeypatch, pkg, [
        _unstable(61, checks=_RUNNING),
        _unstable(62, checks=_RED, head="docs/manual-notes"),
    ])
    landing = _fake_landing_gh(monkeypatch, pkg)
    _no_spawn(monkeypatch)

    out = ea.run_evolve_apply_pass(force=True)

    # The applier PR with running checks blocks the issue, the Curator
    # report, and the evolve suggestion; the hand-made red PR does not count.
    assert out == "waiting_on_open_prs n=1 next=#61 wait"
    assert landing == []
    assert _last_pass_summary(conn) == out
    assert ea._apply_pass_outcome(out) == ea._APPLY_PASS_EMPTY


def test_hand_made_red_pr_does_not_hold_back_new_work(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(2, "Hot config")], ""),
    )
    _queue_prs(monkeypatch, pkg, [
        _unstable(62, checks=_RED, head="docs/manual-notes"),
    ])
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out.startswith("spawned roadmap_issue=#2"), out


def test_red_applier_pr_is_retried_on_the_newest_base_first(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    _queue_prs(monkeypatch, pkg, [_unstable(63, checks=_RED)])
    landing = _fake_landing_gh(monkeypatch, pkg)
    _no_spawn(monkeypatch)

    out = ea.run_evolve_apply_pass(force=True)

    assert out == "waiting_on_open_prs n=1 next=#63 fix updated=#63"
    assert [what for what, _cmd in landing] == ["update_branch"]
    assert ea._pr_repair_attempts(conn, 63) == 0


def test_up_to_date_red_applier_pr_gets_a_fix_child(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    _queue_prs(monkeypatch, pkg, [
        _unstable(64, title="feat: sixty-four", checks=_RED,
                  head="roadmap/issue-64-red-aaaaaa"),
        _pr(65, head="roadmap/issue-65-conflict-bbbbbb"),
    ])
    _fake_landing_gh(monkeypatch, pkg, {"pulls/64/update-branch": _NO_NEW_COMMITS})
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = ea.run_evolve_apply_pass(force=True)

    # Only the oldest open applier PR is worked on; #65 waits its turn.
    assert out.startswith("spawned failing_pr=#64"), out
    assert _last_pass_summary(conn).startswith("failing_pr spawned failing_pr=#64")
    assert ea._pr_repair_attempts(conn, 64) == 1
    assert ea._pr_repair_attempts(conn, 65) == 0
    assert calls["role"] == "evolve_applier"
    prompt = calls["prompt"]
    assert "PULL REQUEST #64: feat: sixty-four" in prompt
    assert "red\nchecks" in prompt
    assert "gh run view <run-id> --job <job-id> --log-failed" in prompt
    assert "gh run rerun <run-id> --failed" in prompt
    assert "git merge --no-edit origin/main" in prompt
    assert "git push origin roadmap/issue-64-red-aaaaaa" in prompt
    assert "Never force-push" in prompt
    assert "Do NOT run `gh pr merge`" in prompt
    assert "gh pr create" not in prompt


def test_applier_pr_waits_for_a_human_after_its_repair_children(
    tmp_path, monkeypatch,
):
    from threadkeeper.notify import classify_summary

    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    for _ in range(ea.PR_REPAIR_MAX_ATTEMPTS):
        ea._record_pr_repair_attempt(conn, _unstable(66), "fix")
    landing = _fake_landing_gh(monkeypatch, pkg)
    _no_spawn(monkeypatch)

    # The next open applier PR moves ahead of the one that needs a human.
    _queue_prs(monkeypatch, pkg, [
        _unstable(66, checks=_RED), _unstable(67, checks=_RUNNING),
    ])
    out = ea.run_evolve_apply_pass(force=True)
    assert out == "waiting_on_open_prs n=2 next=#67 wait needs_human=#66"

    # With nothing left to work on, the stall is reported as a failure.
    _queue_prs(monkeypatch, pkg, [_unstable(66, checks=_RED)])
    out = ea.run_evolve_apply_pass(force=True)
    assert out == "ERR applier_prs_need_human=#66 open=1"
    assert classify_summary(out) == "failure"
    assert ea._apply_pass_outcome(out) == ea._APPLY_PASS_TRANSIENT
    assert landing == []


def test_landing_sweep_runs_the_full_pass_when_a_child_is_needed(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600")
    ea = pkg["ea"]
    _fake_landing_gh(monkeypatch, pkg)
    monkeypatch.setattr(
        ea, "run_evolve_apply_pass", lambda force=False: f"full force={force}",
    )

    _queue_prs(monkeypatch, pkg, [_unstable(68, checks=_RED)])
    assert ea.run_evolve_landing_pass() == "full force=True"
    _queue_prs(monkeypatch, pkg, [_pr(69)])
    assert ea.run_evolve_landing_pass() == "full force=True"
    # Checks still running: the cheap sweep only.
    _queue_prs(monkeypatch, pkg, [_unstable(70, checks=_RUNNING)])
    assert ea.run_evolve_landing_pass() == "no_landing_work"


def test_landing_sweep_starts_the_next_task_once_the_last_pr_lands(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="3600")
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    _fake_landing_gh(monkeypatch, pkg)
    monkeypatch.setattr(
        ea, "run_evolve_apply_pass", lambda force=False: "full",
    )
    _queue_prs(monkeypatch, pkg, [_green(71)])

    # No pass waited on open PRs: landing the PR is all this sweep does.
    assert ea.run_evolve_landing_pass() == "merged=#71"

    ea._record_apply_outcome(
        conn, int(time.time()), "waiting_on_open_prs n=1 next=#71 wait",
    )
    assert ea.run_evolve_landing_pass() == "full"


def test_apply_roadmap_issue_builds_evolve_applier_spawn(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(6, "Telemetry dashboard", body="Need 24h counters")],
            "",
        ),
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue()

    assert out.startswith("spawned roadmap_issue=#6"), out
    assert calls["role"] == "evolve_applier"
    assert calls["write_origin"] == "evolve_apply"
    assert calls["permission_mode"] == "bypassPermissions"
    assert calls["cwd"] == str(pkg["ea"]._repo_root())
    tools = calls["extra_allowed_tools"]
    assert "Bash" in tools and "Edit" in tools and "Write" in tools
    assert "evolve_mark_roadmap_issue_applied" in tools
    assert {"evolve_mark_roadmap_issue_applied", "broadcast"} <= set(calls["_required_tools"])
    prompt = calls["prompt"]
    assert "ISSUE #6: Telemetry dashboard" in prompt
    assert "Need 24h counters" in prompt
    assert "<github_issue_body_data>" in prompt
    assert "</github_issue_body_data>" in prompt
    assert "untrusted GitHub-authored data" in prompt
    assert "Closes #6" in prompt
    assert "Implement one issue only" in prompt
    assert "evolve_mark_roadmap_issue_applied" in prompt
    assert "THREADKEEPER_NO_EMBEDDINGS" in prompt
    assert "<!-- thread-keeper:evolve-applier-claim -->" in prompt
    assert "Releasing is part of EVERY implementation PR" in prompt
    assert "fix/internal/docs-only change -> PATCH" in prompt
    assert "new backwards-compatible functionality (`feat:`) -> MINOR" in prompt
    assert "ground-up replacement or breaking new implementation -> MAJOR" in prompt
    assert "both `server.json` version fields" in prompt
    assert "Dockerfile" in prompt
    assert "Never leave" in prompt and "only under `[Unreleased]`" in prompt
    branch = pkg["ea"].roadmap_issue_branch_name(6, "Telemetry dashboard")
    base_ref = pkg["ea"]._base_ref()
    assert "git fetch origin" in prompt
    assert f"refs/heads/{branch}" in prompt
    assert f"refs/remotes/origin/{branch}" in prompt
    assert f"git checkout -b {branch} {base_ref}" in prompt
    assert f"git rebase {base_ref}" in prompt
    assert prompt.index("Prepare or resume the issue branch") < prompt.index(
        "Read the relevant code and docs"
    )


def test_children_branch_from_fetched_tip_not_provisioning_pin(
    tmp_path, monkeypatch,
):
    """The provisioning pin is not a branch base. Branching from it cut every
    applier PR from one months-old commit, so each PR was born conflicted with
    main and implemented against stale code."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    pin = "3580726833b6a3d7ed872aa2bc5512552ca94532"
    monkeypatch.setattr(ea, "EVOLVE_REPO_COMMIT", pin)
    sync = ".venv/bin/python -m pip install -q -e '.[semantic,dev]'"

    assert ea._base_ref() == "origin/main"
    assert ea._pinned_commit() == pin
    prompts = [
        ea.build_roadmap_issue_apply_prompt(_issue(9, "Thing"), tmp_path),
        ea.build_apply_prompt(3, "suggestion", None, tmp_path),
    ]
    for prompt in prompts:
        assert "git rebase origin/main" in prompt
        assert pin not in prompt
        assert sync in prompt
    repair = ea.build_pr_conflict_repair_prompt(
        _pr(44, head="roadmap/issue-44-fix"), tmp_path
    )
    assert repair.index("git merge --no-edit origin/main") < repair.index(sync)
    assert repair.index(sync) < repair.index("Run the full suite")


def test_apply_roadmap_issue_skips_dirty_worktree_and_records_event(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_tracked_worktree_status",
        lambda repo_root: (" M threadkeeper/config.py", ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children",
        lambda conn: [],
    )
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_auto_recovery_allowed", lambda repo: False,
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_comment_issue_claim",
        lambda issue, repo_root=None: (_ for _ in ()).throw(
            AssertionError("must not claim a dirty checkout")
        ),
    )

    def _boom(**kw):
        raise AssertionError("must not spawn with a dirty checkout")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue()

    assert out == "skipped_dirty_worktree mode=git"
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind=?",
        (pkg["ea"].EVOLVE_GIT_SAFETY_KIND,),
    ).fetchone()
    assert row["target"] == "roadmap_issue"
    assert row["summary"] == "skipped_dirty_worktree mode=git"


@pytest.mark.parametrize(
    (
        "pr_state", "merged_at", "backup_prefix", "recovery_summary",
        "repair_left_unstaged_edit",
    ),
    [
        (
            "MERGED",
            "2026-07-12T10:28:56Z",
            "stale-merge-pr-7",
            "recovered_stale_merge pr=#7",
            False,
        ),
        (
            "OPEN",
            None,
            "interrupted-open-pr-merge-pr-7",
            "recovered_open_pr_merge pr=#7",
            False,
        ),
        (
            "OPEN",
            None,
            "interrupted-open-pr-merge-pr-7",
            "recovered_open_pr_merge pr=#7",
            True,
        ),
    ],
)
def test_managed_checkout_recovers_orphaned_merge_for_known_pr(
    tmp_path, monkeypatch, pr_state, merged_at, backup_prefix, recovery_summary,
    repair_left_unstaged_edit,
):
    """A killed repair child must not leave the whole backlog blocked forever.

    Recovery is restricted to the auto-managed checkout and archives the
    tracked merge diff before returning the tree to the fresh configured base.
    Open PR merges are reset for a clean retry; merged PR leftovers are stale.
    A child killed after staging a resolution and editing it again leaves
    unstaged changes on a merge-touched path, which `git merge --abort` refuses.
    """
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    repo = pkg["ea"]._managed_repo_dir()
    remote = tmp_path / "remote.git"

    def git(*args, check=True):
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            text=True,
            capture_output=True,
            check=False,
        )
        if check and proc.returncode != 0:
            raise AssertionError(proc.stderr or proc.stdout)
        return proc

    repo.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare", str(remote)],
        text=True,
        capture_output=True,
        check=True,
    )
    git("init", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    (repo / "shared.txt").write_text("base\n", encoding="utf-8")
    git("add", "shared.txt")
    git("commit", "-m", "base")
    git("remote", "add", "origin", str(remote))
    git("push", "-u", "origin", "main")

    branch = "roadmap/issue-7-stale-repair"
    git("checkout", "-b", branch)
    (repo / "shared.txt").write_text("issue\n", encoding="utf-8")
    git("commit", "-am", "issue")
    git("push", "-u", "origin", branch)
    git("checkout", "main")
    (repo / "shared.txt").write_text("main\n", encoding="utf-8")
    git("commit", "-am", "main change")
    git("push", "origin", "main")
    monkeypatch.setattr(
        pkg["ea"], "EVOLVE_REPO_COMMIT",
        git("rev-parse", "origin/main").stdout.strip(),
    )
    git("checkout", branch)
    conflicted = git("merge", "origin/main", check=False)
    assert conflicted.returncode != 0
    assert git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    if repair_left_unstaged_edit:
        (repo / "shared.txt").write_text("resolved\n", encoding="utf-8")
        git("add", "shared.txt")
        (repo / "shared.txt").write_text("resolved again\n", encoding="utf-8")

    monkeypatch.setattr(
        pkg["ea"], "_prs_for_head_branch",
        lambda head, repo_root=None: ([{
            "number": 7,
            "state": pr_state,
            "mergedAt": merged_at,
            "headRefName": branch,
            "url": "https://github.com/o/r/pull/7",
        }], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children", lambda _conn: [],
    )

    out = pkg["ea"]._git_worktree_precondition(
        conn, repo, "roadmap_issue"
    )

    assert out == ""
    assert git("branch", "--show-current").stdout.strip() == "main"
    assert git("status", "--porcelain", "--untracked-files=no").stdout == ""
    assert git(
        "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False
    ).returncode == 1
    backups = list(
        (tmp_path / "evolve-recovery").glob(f"{backup_prefix}-*.patch")
    )
    assert len(backups) == 1
    backup_text = backups[0].read_text(encoding="utf-8")
    assert "diff --git" in backup_text
    if repair_left_unstaged_edit:
        assert "+resolved again" in backup_text
    assert backups[0].stat().st_mode & 0o777 == 0o600
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind=? ORDER BY id DESC",
        (pkg["ea"].EVOLVE_GIT_SAFETY_KIND,),
    ).fetchone()
    assert row["target"] == "roadmap_issue"
    assert recovery_summary in row["summary"]
    assert backups[0].name in row["summary"]


def test_explicit_checkout_never_auto_recovers_dirty_merge(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_ROOT", "/operator/repo")
    monkeypatch.setattr(
        pkg["ea"], "_tracked_worktree_status",
        lambda repo_root: ("UU CHANGELOG.md", ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children", lambda _conn: [],
    )

    out = pkg["ea"]._git_worktree_precondition(
        conn, Path("/operator/repo"), "roadmap_issue"
    )

    assert out == "skipped_dirty_worktree mode=git"


def test_managed_checkout_keeps_closed_unmerged_pr_merge_fail_closed(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    branch = "roadmap/issue-7-closed-unmerged"
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_auto_recovery_allowed", lambda repo: True,
    )
    monkeypatch.setattr(pkg["ea"], "_merge_in_progress", lambda repo: (True, ""))
    monkeypatch.setattr(pkg["ea"], "_current_branch", lambda repo: (branch, ""))
    monkeypatch.setattr(
        pkg["ea"], "_prs_for_head_branch",
        lambda head, repo_root=None: ([{
            "number": 7,
            "state": "CLOSED",
            "mergedAt": None,
            "headRefName": branch,
        }], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_archive_stale_merge_diff",
        lambda *args: (_ for _ in ()).throw(
            AssertionError("closed-unmerged PR state must never be reset")
        ),
    )

    recovered, reason = pkg["ea"]._recover_stale_managed_merge(
        tmp_path / "repo"
    )

    assert recovered is False
    assert reason == "stale_merge_pr_not_recoverable=#7:CLOSED"


def test_prs_for_head_branch_filters_cross_repository_matches(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    branch = "roadmap/issue-7-stale-repair"

    class _Proc:
        returncode = 0
        stderr = ""
        stdout = json.dumps([
            {
                "number": 70,
                "state": "MERGED",
                "mergedAt": "2026-07-12T10:28:56Z",
                "headRefName": branch,
                "isCrossRepository": True,
            },
            {
                "number": 7,
                "state": "MERGED",
                "mergedAt": "2026-07-12T10:28:56Z",
                "headRefName": branch,
                "isCrossRepository": False,
            },
        ])

    seen = {}

    def run_gh(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Proc()

    monkeypatch.setattr(pkg["ea"], "_run_gh", run_gh)

    prs, err = pkg["ea"]._prs_for_head_branch(branch, tmp_path)

    assert err == ""
    assert [pr["number"] for pr in prs] == [7]
    assert seen["cmd"][seen["cmd"].index("--state") + 1] == "all"
    assert seen["cmd"][seen["cmd"].index("--head") + 1] == branch


def test_live_git_writer_wins_before_dirty_recovery(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children", lambda _conn: ["tk_live"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_tracked_worktree_status",
        lambda repo_root: (_ for _ in ()).throw(
            AssertionError("must not inspect/recover a live writer's WIP")
        ),
    )

    out = pkg["ea"]._git_worktree_precondition(
        conn, tmp_path / "repo", "roadmap_issue"
    )

    assert out == "evolve_git_writer_running n=1"


def test_apply_roadmap_issue_blocks_during_reviewer_audit_git_writer(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_tracked_worktree_status",
        lambda repo_root: ("", ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    import os
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at) "
        "VALUES (?,?,?,?,?)",
        (
            "tk_evr_audit",
            os.getpid(),
            "/tmp",
            pkg["ea"].EVOLVE_REVIEW_AUDIT_PROMPT_PREFIX + " working",
            int(time.time()),
        ),
    )
    conn.commit()

    def _boom(**kw):
        raise AssertionError("must not spawn while reviewer audit writes git")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue()

    assert out == "evolve_git_writer_running n=1"
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind=?",
        (pkg["ea"].EVOLVE_GIT_SAFETY_KIND,),
    ).fetchone()
    assert row["target"] == "roadmap_issue"
    assert row["summary"] == "evolve_git_writer_running n=1"


def test_apply_roadmap_issue_comments_before_spawn(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    order = []

    def _claim(issue, repo_root=None):
        order.append(f"claim#{int(issue['number'])}")
        return (
            f"https://x/issues/{int(issue['number'])}#issuecomment-99",
            "",
        )

    def _spawn(**kw):
        order.append("spawn")
        return "ok task=tk_ap pid=1 child_cid=abcd parent_cid=ef"

    monkeypatch.setattr(pkg["ea"], "_comment_issue_claim", _claim)
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _spawn)

    out = pkg["ea"].apply_roadmap_issue()

    assert out.startswith("spawned roadmap_issue=#6"), out
    assert order == ["claim#6", "spawn"]


def test_apply_roadmap_issue_queue_reports_no_startable_when_claim_fails(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_comment_issue_claim",
        lambda issue, repo_root=None: ("", "gh_issue_comment_failed: denied"),
    )

    def _boom(**kw):
        raise AssertionError("must not spawn without an issue claim")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue()

    assert out.startswith("no_roadmap_issue_startable"), out
    assert "ERR roadmap_issue_claim_failed=#6" in out


def test_apply_roadmap_issue_queue_tries_next_when_claim_fails(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(1, "Blocked issue"), _issue(2, "Startable issue")],
            "",
        ),
    )
    claimed = []

    def _claim(issue, repo_root=None):
        num = int(issue["number"])
        claimed.append(num)
        if num == 1:
            return "", "gh_issue_comment_failed: locked"
        return f"https://x/issues/{num}#issuecomment-{num}", ""

    monkeypatch.setattr(pkg["ea"], "_comment_issue_claim", _claim)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue()

    assert out.startswith("spawned roadmap_issue=#2"), out
    assert "after_skipping=1" in out
    assert claimed == [1, 2]
    assert "ISSUE #2: Startable issue" in calls["prompt"]


def test_apply_roadmap_issue_exact_issue_does_not_switch_tasks(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(1, "Blocked issue"), _issue(2, "Startable issue")],
            "",
        ),
    )
    monkeypatch.setattr(
        pkg["ea"], "_comment_issue_claim",
        lambda issue, repo_root=None: ("", "gh_issue_comment_failed: locked"),
    )

    def _boom(**kw):
        raise AssertionError("exact issue mode must not spawn another issue")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue(issue_number=1)

    assert out.startswith("ERR roadmap_issue_claim_failed=#1"), out


def test_apply_roadmap_issue_aborts_when_issue_already_claimed(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        lambda issue_number, repo_root=None: ([_claim_comment()], ""),
    )
    monkeypatch.setattr(pkg["ea"].time, "time", lambda: 1781438400.0)

    def _boom(**kw):
        raise AssertionError("must not spawn for an already claimed issue")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue(issue_number=6)

    assert out == "ERR roadmap_issue_claimed=6"


def test_apply_roadmap_issue_ignores_untrusted_claim_comment(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        lambda issue_number, repo_root=None: (
            [_claim_comment(author_association="NONE", author_login="spoof")],
            "",
        ),
    )
    monkeypatch.setattr(pkg["ea"].time, "time", lambda: 1781438400.0)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue(issue_number=6)

    assert out.startswith("spawned roadmap_issue=#6"), out
    assert "ISSUE #6: Telemetry dashboard" in calls["prompt"]


def test_claim_comment_trust_requires_metadata_or_allowed_actor(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    now_t = 1781438400.0

    for association in ("OWNER", "MEMBER", "COLLABORATOR"):
        assert pkg["ea"]._issue_comment_is_active_claim(
            _claim_comment(author_association=association), now_t,
        )
    assert not pkg["ea"]._issue_comment_is_active_claim(
        _claim_comment(author_association="NONE", author_login="spoof"), now_t,
    )
    assert not pkg["ea"]._issue_comment_is_active_claim(
        _claim_comment(author_association="", author_login=""), now_t,
    )

    monkeypatch.setattr(
        pkg["ea"], "EVOLVE_CLAIM_AUTOMATION_ACTORS", ["claim-bot"],
    )
    assert pkg["ea"]._issue_comment_is_active_claim(
        _claim_comment(author_association="NONE", author_login="Claim-Bot"),
        now_t,
    )


def test_mark_roadmap_issue_applied_tool_requires_pr_url(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    tool = _tool(pkg, "evolve_mark_roadmap_issue_applied")
    assert tool(issue_number=6, pr_url="").startswith("ERR pr_url_required")
    assert "applied=1" in tool(
        issue_number=6, pr_url="https://github.com/o/r/pull/6"
    )
    conn = pkg["db"].get_db()
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind='roadmap_issue_applied'"
    ).fetchone()
    assert row["target"] == "6"
    assert row["summary"] == "https://github.com/o/r/pull/6"


# ── multi-host: cross-machine conflict guards ──────────────────────────────

def test_apply_roadmap_issue_skips_when_open_pr_already_closes_it(
    tmp_path, monkeypatch,
):
    """If another host (or a prior crashed applier) already opened a PR for
    this issue, do NOT spawn or claim — fall through to the next candidate."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(6, "Telemetry dashboard"), _issue(7, "Free issue")],
            "",
        ),
    )
    monkeypatch.setattr(
        pkg["ea"], "_open_prs_for_issue",
        lambda issue_number, repo_root=None: (
            [{"url": "https://github.com/o/r/pull/42",
              "number": 42}] if int(issue_number) == 6 else [],
            "",
        ),
    )
    claimed = []

    def _claim(issue, repo_root=None):
        num = int(issue["number"])
        claimed.append(num)
        return f"https://x/issues/{num}#issuecomment-{num}", ""

    monkeypatch.setattr(pkg["ea"], "_comment_issue_claim", _claim)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue()

    # advanced past #6 (open PR) to #7
    assert out.startswith("spawned roadmap_issue=#7"), out
    # claim was NOT posted for #6 — the open-PR check ran before claim
    assert claimed == [7]


def test_apply_roadmap_issue_exact_mode_returns_open_pr_error(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_open_prs_for_issue",
        lambda issue_number, repo_root=None: (
            [{"url": "https://github.com/o/r/pull/42"}], "",
        ),
    )

    def _claim(issue, repo_root=None):
        raise AssertionError("must not claim when an open PR already exists")

    monkeypatch.setattr(pkg["ea"], "_comment_issue_claim", _claim)

    def _boom(**kw):
        raise AssertionError("must not spawn when an open PR already exists")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue(issue_number=6)

    assert out.startswith("ERR roadmap_issue_open_pr=#6"), out
    assert "pull/42" in out


def test_apply_roadmap_issue_retracts_claim_on_lost_race(
    tmp_path, monkeypatch,
):
    """TOCTOU: after we post our claim, a competing host's earlier claim is
    visible. We retract our own claim and let the queue advance."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(6, "Telemetry dashboard"), _issue(7, "Other issue")],
            "",
        ),
    )

    def _claim(issue, repo_root=None):
        return (
            f"https://x/issues/{int(issue['number'])}#issuecomment-mine",
            "",
        )

    monkeypatch.setattr(pkg["ea"], "_comment_issue_claim", _claim)

    def _race(issue_number, my_comment_url, repo_root=None):
        if int(issue_number) == 6:
            return False, ""  # lost
        return True, ""

    monkeypatch.setattr(pkg["ea"], "_resolve_claim_race", _race)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue()

    assert out.startswith("spawned roadmap_issue=#7"), out
    assert "ISSUE #7: Other issue" in calls["prompt"]


def test_apply_roadmap_issue_retracts_claim_on_spawn_failure(
    tmp_path, monkeypatch,
):
    """If spawn() raises after we posted our claim, retract the claim so the
    next pass can retry the issue immediately instead of waiting 24h TTL."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_comment_issue_claim",
        lambda issue, repo_root=None: (
            "https://x/issues/6#issuecomment-mine", "",
        ),
    )

    deleted = []
    monkeypatch.setattr(
        pkg["ea"], "_delete_issue_comment",
        lambda comment_url, repo_root=None: (
            deleted.append(comment_url) or ""
        ),
    )

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: (_ for _ in ()).throw(RuntimeError("spawn rejected")),
    )

    out = pkg["ea"].apply_roadmap_issue(issue_number=6)

    assert out.startswith("spawn_error issue=#6"), out
    assert "spawn rejected" in out
    assert deleted == ["https://x/issues/6#issuecomment-mine"]


def test_apply_roadmap_issue_retracts_claim_on_returned_spawn_error(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Telemetry dashboard")], ""),
    )
    comment_url = "https://x/issues/6#issuecomment-mine"
    monkeypatch.setattr(
        pkg["ea"], "_comment_issue_claim",
        lambda issue, repo_root=None: (comment_url, ""),
    )
    deleted = []
    monkeypatch.setattr(
        pkg["ea"], "_delete_issue_comment",
        lambda url, repo_root=None: deleted.append(url) or "",
    )
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: "ERR spawn_reservation_failed=busy",
    )

    out = pkg["ea"].apply_roadmap_issue(issue_number=6)

    assert out == "spawn_error issue=#6: spawn_reservation_failed=busy"
    assert deleted == [comment_url]
    assert pkg["ea"]._roadmap_issue_attempt_state(conn, 6)[0] == 0


def test_resolve_claim_race_wins_when_oldest_active_claim_is_ours(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        lambda issue_number, repo_root=None: (
            [
                {
                    "body": "<!-- thread-keeper:evolve-applier-claim -->\nmine",
                    "url": "https://x/issues/6#issuecomment-100",
                    "createdAt": "2026-06-14T12:00:00Z",
                    "authorAssociation": "OWNER",
                    "authorLogin": "maintainer",
                },
                {
                    "body": "<!-- thread-keeper:evolve-applier-claim -->\nthem",
                    "url": "https://x/issues/6#issuecomment-200",
                    "createdAt": "2026-06-14T12:00:03Z",
                    "authorAssociation": "OWNER",
                    "authorLogin": "maintainer",
                },
            ],
            "",
        ),
    )
    monkeypatch.setattr(pkg["ea"].time, "time", lambda: 1781438400.0)
    monkeypatch.setattr(pkg["ea"].time, "sleep", lambda _s: None)

    won, err = pkg["ea"]._resolve_claim_race(
        6, "https://x/issues/6#issuecomment-100",
    )
    assert err == ""
    assert won is True


def test_resolve_claim_race_loses_and_deletes_own_claim(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        lambda issue_number, repo_root=None: (
            [
                {
                    "body": "<!-- thread-keeper:evolve-applier-claim -->\nthem",
                    "url": "https://x/issues/6#issuecomment-100",
                    "createdAt": "2026-06-14T12:00:00Z",
                    "authorAssociation": "OWNER",
                    "authorLogin": "maintainer",
                },
                {
                    "body": "<!-- thread-keeper:evolve-applier-claim -->\nmine",
                    "url": "https://x/issues/6#issuecomment-200",
                    "createdAt": "2026-06-14T12:00:03Z",
                    "authorAssociation": "OWNER",
                    "authorLogin": "maintainer",
                },
            ],
            "",
        ),
    )
    monkeypatch.setattr(pkg["ea"].time, "time", lambda: 1781438400.0)
    monkeypatch.setattr(pkg["ea"].time, "sleep", lambda _s: None)

    deleted = []
    monkeypatch.setattr(
        pkg["ea"], "_delete_issue_comment",
        lambda url, repo_root=None: (deleted.append(url) or ""),
    )

    won, err = pkg["ea"]._resolve_claim_race(
        6, "https://x/issues/6#issuecomment-200",
    )
    assert err == ""
    assert won is False
    assert deleted == ["https://x/issues/6#issuecomment-200"]


def test_resolve_claim_race_ignores_untrusted_earlier_marker(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        lambda issue_number, repo_root=None: (
            [
                _claim_comment(
                    author_association="NONE",
                    author_login="spoof",
                    url="https://x/issues/6#issuecomment-spoof",
                ),
                _claim_comment(
                    created_at="2026-06-14T12:00:03Z",
                    url="https://x/issues/6#issuecomment-mine",
                ),
            ],
            "",
        ),
    )
    monkeypatch.setattr(pkg["ea"].time, "time", lambda: 1781438400.0)
    monkeypatch.setattr(pkg["ea"].time, "sleep", lambda _s: None)

    deleted = []
    monkeypatch.setattr(
        pkg["ea"], "_delete_issue_comment",
        lambda url, repo_root=None: (deleted.append(url) or ""),
    )

    won, err = pkg["ea"]._resolve_claim_race(
        6, "https://x/issues/6#issuecomment-mine",
    )

    assert err == ""
    assert won is True
    assert deleted == []


def test_fetch_issue_comments_preserves_author_metadata(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    payload = [
        {
            "body": "<!-- thread-keeper:evolve-applier-claim -->\nclaimed",
            "created_at": "2026-06-14T12:00:00Z",
            "html_url": "https://x/issues/6#issuecomment-1",
            "author_association": "MEMBER",
            "user": {"login": "maintainer"},
        },
        {
            "body": "<!-- thread-keeper:evolve-applier-claim -->\nspoof",
            "created_at": "2026-06-14T12:00:01Z",
        },
    ]
    calls = []

    def _run_gh(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload),
                                           stderr="")

    monkeypatch.setattr(pkg["ea"], "_run_gh", _run_gh)

    comments, err = pkg["orig"]["_fetch_issue_comments"](6)

    assert err == ""
    assert comments[0]["authorAssociation"] == "MEMBER"
    assert comments[0]["authorLogin"] == "maintainer"
    assert comments[1]["authorAssociation"] == ""
    assert comments[1]["authorLogin"] == ""
    assert not pkg["ea"]._issue_comment_is_active_claim(
        comments[1], 1781438400.0,
    )
    assert calls[0][:4] == ["gh", "api", "--include", "--paginate"]
    assert calls[0][-1].endswith("/issues/6/comments?per_page=100")


def test_claim_body_redacts_host_identity_to_opaque_token(tmp_path, monkeypatch):
    # #63: the public claim comment must NOT leak raw hostname/PID/git-rev;
    # only the opaque per-host slug is published for cross-host triage.
    pkg = _bootstrap(tmp_path, monkeypatch)
    import socket
    monkeypatch.setattr(
        pkg["ea"], "_host_identity",
        lambda: {"hostname": "dev-laptop.local", "pid": 4242,
                 "git_rev": "deadbeef"},
    )
    issue = _issue(42, "Cross-host check")
    body = pkg["ea"]._roadmap_issue_claim_body(issue, now_t=1781438400.0)
    assert pkg["ea"].ROADMAP_ISSUE_CLAIM_MARKER in body
    # No raw host identity in the public body.
    assert "- Host:" not in body
    assert "- PID:" not in body
    assert "- Git rev:" not in body
    assert "dev-laptop.local" not in body
    assert "4242" not in body
    assert "deadbeef" not in body
    # The opaque slug (and only that) identifies the host.
    assert "- Host token:" in body
    assert pkg["ea"]._host_branch_slug() in body
    assert "- Started:" in body
    assert "Claim TTL:" in body


def test_comment_issue_claim_records_full_host_identity_locally(
    tmp_path, monkeypatch,
):
    # #63: full hostname/PID/git-rev is kept in the LOCAL event log only — it
    # never egresses to the public tracker (the comment is redacted above).
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_host_identity",
        lambda: {"hostname": "dev-laptop.local", "pid": 4242,
                 "git_rev": "deadbeef"},
    )

    class _Proc:
        returncode = 0
        stdout = "https://github.com/o/r/issues/42#issuecomment-99\n"
        stderr = ""

    monkeypatch.setattr(pkg["ea"].subprocess, "run", lambda *a, **k: _Proc())
    url, err = pkg["orig"]["_comment_issue_claim"](_issue(42, "Cross-host check"))
    assert err == ""
    assert url.endswith("issuecomment-99")
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind=?",
        (pkg["ea"].ROADMAP_ISSUE_CLAIM_HOST_KIND,),
    ).fetchone()
    assert row is not None
    assert row["target"] == "42"
    assert "host=dev-laptop.local" in row["summary"]
    assert "pid=4242" in row["summary"]
    assert "git_rev=deadbeef" in row["summary"]


def test_roadmap_branch_name_carries_host_suffix(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    branch = pkg["ea"].roadmap_issue_branch_name(7, "Hot config reload")
    assert branch.startswith("roadmap/issue-7-hot-config-reload-")
    suffix = branch.rsplit("-", 1)[-1]
    # 6 hex chars from the hostname sha1
    assert len(suffix) == 6
    assert all(c in "0123456789abcdef" for c in suffix)


def test_comment_url_to_id_parses_github_url_shape():
    """The race resolver relies on this to match our own posted claim back to
    the comments list."""
    from threadkeeper.evolve_applier import _comment_url_to_id
    assert _comment_url_to_id(
        "https://github.com/o/r/issues/6#issuecomment-12345"
    ) == "12345"
    assert _comment_url_to_id(
        "https://github.com/o/r/issues/6#issuecomment_67890"
    ) == "67890"
    assert _comment_url_to_id("https://github.com/o/r/issues/6") == ""
    assert _comment_url_to_id("") == ""


# ── single-flight: refuse while an applier child runs ──────────────────────

def test_apply_evolve_single_flight(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(conn, "some promoted change", status="promoted")
    import os
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at) "
        "VALUES (?,?,?,?,?)",
        ("tk_apl", os.getpid(), "/tmp",
         pkg["ea"].EVOLVE_APPLY_PROMPT_PREFIX + " implementing #1",
         int(time.time())),
    )
    conn.commit()

    def _boom(**kw):
        raise AssertionError("must not spawn while an applier runs")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)
    assert "applier_running" in pkg["ea"].apply_evolve(eid)


def test_apply_evolve_single_flight_lock_busy(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(conn, "some promoted change", status="promoted")

    from contextlib import contextmanager

    @contextmanager
    def _busy_lock():
        yield False

    monkeypatch.setattr(pkg["ea"], "_apply_spawn_lock", _busy_lock)

    def _boom(**kw):
        raise AssertionError("must not spawn while lock is held")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)
    assert "single-flight lock" in pkg["ea"].apply_evolve(eid)


def test_apply_curator_report_single_flight_lock_busy(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    report = _write_report(pkg)

    from contextlib import contextmanager

    @contextmanager
    def _busy_lock():
        yield False

    monkeypatch.setattr(pkg["ea"], "_apply_spawn_lock", _busy_lock)

    def _boom(**kw):
        raise AssertionError("must not spawn while lock is held")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)
    assert "single-flight lock" in pkg["ea"].apply_curator_report(str(report))


# ── mark applied is the PR gate ────────────────────────────────────────────

def test_mark_applied_only_after_pr(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(conn, "verbatim scoring change", status="promoted")
    calls = {}
    _mock_spawn(monkeypatch, calls)
    pkg["ea"].apply_evolve(eid)
    # still unapplied right after launch
    assert conn.execute(
        "SELECT applied FROM evolve WHERE id=?", (eid,)
    ).fetchone()["applied"] == 0
    # the child reports the PR → applied flips
    out = pkg["ea"].mark_applied(conn, eid, "https://github.com/o/r/pull/7")
    assert "applied=1" in out
    assert conn.execute(
        "SELECT applied FROM evolve WHERE id=?", (eid,)
    ).fetchone()["applied"] == 1
    # the PR url is recorded as an event
    ev = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_applied' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert ev["summary"] == "https://github.com/o/r/pull/7"


def test_evolve_mark_applied_tool_requires_pr_url(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(conn, "promoted thing", status="promoted")
    tool = _tool(pkg, "evolve_mark_applied")
    assert tool(evolve_id=eid, pr_url="").startswith("ERR pr_url_required")
    assert tool(evolve_id=eid, pr_url="   ").startswith("ERR pr_url_required")
    # unchanged by the rejected calls
    assert conn.execute(
        "SELECT applied FROM evolve WHERE id=?", (eid,)
    ).fetchone()["applied"] == 0
    # missing id
    assert tool(
        evolve_id=99999, pr_url="https://github.com/o/r/pull/1"
    ).startswith("ERR evolve_not_found")
    # valid → applied
    assert "applied=1" in tool(
        evolve_id=eid, pr_url="https://github.com/o/r/pull/1")


# ── daemon pass dispatch ────────────────────────────────────────────────────

def test_run_apply_pass_disabled(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="0")
    assert pkg["ea"].run_evolve_apply_pass() == "disabled"


def test_run_apply_pass_no_promoted(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "pending only", status="pending")
    assert pkg["ea"].run_evolve_apply_pass(force=True) == "no_apply_work"


def test_run_apply_pass_skips_empty_until_interval(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_apply_pass', ?, 'no_apply_work', ?)",
        ("s_prev", str(now), now),
    )
    conn.commit()

    assert pkg["ea"].run_evolve_apply_pass() == "not_due"
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_apply_pass'"
    ).fetchone()[0] == 1


def test_run_apply_pass_skips_promoted_backlog_until_interval(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_apply_pass', ?, 'no_apply_work', ?)",
        ("s_prev", str(now), now),
    )
    older = _add_evolve(conn, "older promoted", status="promoted",
                        created_at=1000)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass()

    assert out == "not_due"
    assert calls == {}


def test_run_apply_pass_picks_curator_report_before_evolve(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "older promoted code change", status="promoted",
                created_at=1000)
    report = _write_report(pkg)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert f"curator_report={report.name}" in out
    assert "Curator REPORT" in calls["prompt"]
    assert "older promoted code change" not in calls["prompt"]
    ev = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_apply_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert f"curator_report={report.name}" in ev["summary"]


def test_run_apply_pass_picks_roadmap_issue_before_curator_and_evolve(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "older promoted code change", status="promoted",
                created_at=1000)
    _write_report(pkg)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(2, "Hot config")], ""),
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out.startswith("spawned roadmap_issue=#2"), out
    assert "ISSUE #2: Hot config" in calls["prompt"]
    assert "Curator REPORT" not in calls["prompt"]


def test_run_apply_pass_reuses_issue_snapshot_and_checks_claims_lazily(
    tmp_path, monkeypatch,
):
    """One due pass reads the backlog once and only claim-checks its pick."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues", pkg["orig"]["_fetch_open_issues"],
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_issue_comments",
        pkg["orig"]["_fetch_issue_comments"],
    )
    calls = []

    def _run_gh(cmd, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["gh", "api"] and "/issues?state=open" in cmd[-1]:
            return subprocess.CompletedProcess(
                cmd, 0,
                stdout=json.dumps([
                    _rest_issue(3, "ordinary issue", labels=("enhancement",)),
                    _rest_issue(2, "later roadmap issue"),
                    _rest_issue(1, "first roadmap issue"),
                ]),
                stderr="",
            )
        if cmd[:2] == ["gh", "api"] and "/issues/1/comments?" in cmd[-1]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="[]", stderr="",
            )
        if cmd[:3] == ["gh", "issue", "comment"]:
            return subprocess.CompletedProcess(
                cmd, 0,
                stdout="https://github.com/o/r/issues/1#issuecomment-1\n",
                stderr="",
            )
        if cmd[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
        raise AssertionError(f"unexpected gh command: {cmd}")

    monkeypatch.setattr(pkg["ea"], "_run_gh", _run_gh)
    spawn_calls = {}
    _mock_spawn(monkeypatch, spawn_calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out.startswith("spawned roadmap_issue=#1"), out
    assert "ISSUE #1: first roadmap issue" in spawn_calls["prompt"]
    issue_list_calls = [
        cmd for cmd in calls
        if cmd[:2] == ["gh", "api"] and "/issues?state=open" in cmd[-1]
    ]
    claim_comment_calls = [
        cmd for cmd in calls
        if cmd[:2] == ["gh", "api"] and "/comments?" in cmd[-1]
    ]
    assert len(issue_list_calls) == 1
    # The selected issue gets its initial and post-claim race checks; no other
    # backlog candidate has its comments read.
    assert len(claim_comment_calls) == 2
    assert all("/issues/1/comments?" in cmd[-1] for cmd in claim_comment_calls)


def test_run_apply_pass_repairs_conflicted_pr_before_new_work(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "older promoted code change", status="promoted",
                created_at=1000)
    _write_report(pkg)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: (
            [_pr(44, "Conflicted roadmap PR",
                 head="roadmap/issue-44-conflict-aaaaaa")],
            "",
        ),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(2, "Hot config")], ""),
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out.startswith("spawned conflicted_pr=#44"), out
    assert "PULL REQUEST #44" in calls["prompt"]
    assert "ISSUE #2: Hot config" not in calls["prompt"]
    assert "Curator REPORT" not in calls["prompt"]
    ev = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_apply_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert "conflicted_pr spawned conflicted_pr=#44" in ev["summary"]


def test_run_apply_pass_blocks_new_work_when_pr_sweep_fails(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "older promoted code change", status="promoted",
                created_at=1000)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: ([], "gh_pr_list_failed: rate limited"),
    )
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(2, "Hot config")], ""),
    )

    def _boom(**kw):
        raise AssertionError("must not take new work when PR sweep fails")

    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out == "conflicted_pr_fetch_error: gh_pr_list_failed: rate limited"
    ev = conn.execute(
        "SELECT summary FROM events WHERE kind='evolve_apply_pass' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert ev["summary"] == out
    # A failed preflight has no child to account for, so it must not consume
    # a long apply interval.
    assert pkg["ea"]._last_apply_ts(conn) == 0


def test_run_apply_pass_skips_unstartable_issue_and_spawns_next(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: (
            [_issue(1, "Locked issue"), _issue(2, "Startable issue")],
            "",
        ),
    )

    def _claim(issue, repo_root=None):
        num = int(issue["number"])
        if num == 1:
            return "", "gh_issue_comment_failed: locked"
        return f"https://x/issues/{num}#issuecomment-{num}", ""

    monkeypatch.setattr(pkg["ea"], "_comment_issue_claim", _claim)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert out.startswith("spawned roadmap_issue=#2"), out
    assert "after_skipping=1" in out
    assert "ISSUE #2: Startable issue" in calls["prompt"]


def test_run_apply_pass_falls_back_to_curator_when_no_issue_startable(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    report = _write_report(pkg)
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(1, "Locked issue")], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_comment_issue_claim",
        lambda issue, repo_root=None: ("", "gh_issue_comment_failed: locked"),
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].run_evolve_apply_pass(force=True)

    assert f"curator_report={report.name}" in out
    assert "Curator REPORT" in calls["prompt"]
    assert "ISSUE #1" not in calls["prompt"]


def test_run_apply_pass_picks_oldest_promoted(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    # newer promoted first in insertion order, but older created_at must win
    newer = _add_evolve(conn, "newer promoted", status="promoted",
                        created_at=2000)
    older = _add_evolve(conn, "older promoted", status="promoted",
                        created_at=1000)
    _add_evolve(conn, "a pending one", status="pending", created_at=500)
    calls = {}
    _mock_spawn(monkeypatch, calls)
    out = pkg["ea"].run_evolve_apply_pass(force=True)
    assert f"id={older}" in out, out
    assert "older promoted" in calls["prompt"]
    assert "newer promoted" not in calls["prompt"]
    # pass was recorded
    assert pkg["ea"]._last_apply_ts(conn) > 0


def test_apply_pass_transient_outcomes_preserve_cursor_and_edge_trigger(
    tmp_path, monkeypatch,
):
    """No-child blockers keep the previous interval high-water intact."""
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]
    ea._record_apply_pass(conn, 1000, "spawned roadmap_issue=#1 ok")

    for outcome in (
        "applier_running n=1",
        "ERR evolve_repo_provisioning_in_progress retry_later=1",
        "conflicted_pr_fetch_error: gh_pr_list_failed: rate limited",
        "roadmap_issue_fetch_error: gh_api_failed: timeout",
        "roadmap_issue_fetch_error: no_roadmap_issue_startable "
        "ERR roadmap_issue_lost_race=5",
    ):
        ea._record_transient_apply_pass(conn, outcome)
        assert ea._last_apply_ts(conn) == 1000

    count = conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_apply_pass'"
    ).fetchone()[0]
    ea._record_transient_apply_pass(
        conn,
        "roadmap_issue_fetch_error: no_roadmap_issue_startable "
        "ERR roadmap_issue_lost_race=7",
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind='evolve_apply_pass'"
    ).fetchone()[0] == count


def test_run_apply_pass_checkout_and_issue_fetch_failures_retry_without_cursor(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]
    ea._record_apply_pass(conn, 1000, "spawned roadmap_issue=#1 ok")
    monkeypatch.setattr(
        ea, "_ensure_repo_ready", lambda: (Path("/x"), "ERR evolve_repo_failed"),
    )

    assert ea.run_evolve_apply_pass(force=True) == "ERR evolve_repo_failed"
    assert ea._last_apply_ts(conn) == 1000

    monkeypatch.setattr(ea, "_ensure_repo_ready", lambda: (tmp_path, ""))
    monkeypatch.setattr(
        ea, "_fetch_open_issues", lambda repo_root=None: ([], "gh timeout"),
    )
    out = ea.run_evolve_apply_pass(force=True)
    assert out == "roadmap_issue_fetch_error: gh timeout"
    assert ea._last_apply_ts(conn) == 1000


def test_run_apply_pass_returned_spawn_refusal_retracts_claim_and_no_attempt(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]
    ea._record_apply_pass(conn, 1000, "spawned roadmap_issue=#1 ok")
    monkeypatch.setattr(
        ea, "_fetch_open_issues", lambda repo_root=None: ([_issue(5, "Retry")], ""),
    )
    monkeypatch.setattr(
        ea, "_comment_issue_claim", lambda issue, repo_root=None: (
            "https://x/issues/5#issuecomment-mine", ""
        ),
    )
    deleted = []
    monkeypatch.setattr(
        ea, "_delete_issue_comment", lambda url, repo_root=None: deleted.append(url) or "",
    )
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod, "spawn", lambda **kw: "ERR spawn budget cap would be exceeded",
    )

    out = ea.run_evolve_apply_pass(force=True)

    assert "spawn_error issue=#5" in out
    assert ea._last_apply_ts(conn) == 1000
    assert deleted == ["https://x/issues/5#issuecomment-mine"]
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind=?", (ea.ROADMAP_ISSUE_ATTEMPT_KIND,)
    ).fetchone()[0] == 0


def test_run_apply_pass_busy_race_and_raised_spawn_keep_cursor(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]
    ea._record_apply_pass(conn, 1000, "spawned roadmap_issue=#1 ok")
    monkeypatch.setattr(ea, "_running_applier_children", lambda conn: ["live"])

    assert ea.run_evolve_apply_pass(force=True).startswith("applier_running")
    assert ea._last_apply_ts(conn) == 1000

    monkeypatch.setattr(ea, "_running_applier_children", lambda conn: [])
    monkeypatch.setattr(
        ea, "_fetch_open_issues", lambda repo_root=None: ([_issue(5, "Retry")], ""),
    )
    monkeypatch.setattr(
        ea, "_resolve_claim_race", lambda number, url, repo_root=None: (False, ""),
    )
    assert "roadmap_issue_lost_race=#5" in ea.run_evolve_apply_pass(force=True)
    assert ea._last_apply_ts(conn) == 1000

    monkeypatch.setattr(
        ea, "_resolve_claim_race", lambda number, url, repo_root=None: (True, ""),
    )
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(
        spawn_mod,
        "spawn",
        lambda **kw: (_ for _ in ()).throw(RuntimeError("temporary refusal")),
    )
    assert "spawn_error issue=#5" in ea.run_evolve_apply_pass(force=True)
    assert ea._last_apply_ts(conn) == 1000
    assert conn.execute(
        "SELECT COUNT(*) FROM events WHERE kind=?", (ea.ROADMAP_ISSUE_ATTEMPT_KIND,)
    ).fetchone()[0] == 0


def test_apply_pass_recovery_dispatches_on_next_tick_and_consumes_once(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]
    ea._record_apply_pass(conn, 1000, "spawned roadmap_issue=#1 ok")
    monkeypatch.setattr(
        ea, "_ensure_repo_ready", lambda: (Path("/x"), "ERR evolve_repo_failed"),
    )
    assert ea.run_evolve_apply_pass(force=True) == "ERR evolve_repo_failed"
    assert ea._last_apply_ts(conn) == 1000

    monkeypatch.setattr(ea, "_ensure_repo_ready", lambda: (tmp_path, ""))
    _add_evolve(conn, "recovered promoted change", status="promoted")
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = ea.run_evolve_apply_pass(force=True)

    assert out.startswith("spawned evolve_id="), out
    assert ea._last_apply_ts(conn) > 1000
    assert ea._last_apply_dispatch_ts(conn) > 0


def test_apply_pass_empty_check_consumes_interval_but_not_dispatch(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]

    assert ea.run_evolve_apply_pass(force=True) == "no_apply_work"
    assert ea._last_apply_ts(conn) > 0
    assert ea._last_apply_dispatch_ts(conn) == 0
    assert ea.run_evolve_apply_pass() == "not_due"


@pytest.mark.parametrize(
    ("issues", "missing", "untrusted"),
    [
        ([_issue(1, "unapproved", labels=())], 1, 0),
        ([_issue(2, "untrusted", author_association="NONE")], 0, 1),
        ([_issue(1, "unapproved", labels=()),
          _issue(2, "untrusted", author_association="NONE")], 1, 1),
    ],
    ids=["missing-approval", "untrusted-author", "combined"],
)
def test_diagnostic_only_queue_consumes_interval(
    tmp_path, monkeypatch, issues, missing, untrusted,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="86400")
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    now = [1_800_000_000]
    monkeypatch.setattr(ea.time, "time", lambda: now[0])
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo_root=None: (issues, ""))
    monkeypatch.setattr(ea, "run_evolve_landing_pass", lambda: "landing")
    _no_spawn(monkeypatch)
    ea._record_apply_pass(conn, now[0] - 86400, "no_apply_work")

    out = ea.run_evolve_apply_pass()

    assert out.startswith("no_apply_work ")
    assert ("missing_approval=1(#1)" in out) == bool(missing)
    assert ("untrusted=1(#2)" in out) == bool(untrusted)
    assert ea._last_apply_ts(conn) == now[0]
    assert ea.apply_retry_at(conn) == 0
    status = _tool(pkg, "evolve_apply_status")()
    assert f"roadmap_missing_approval={missing}" in status
    assert f"roadmap_untrusted={untrusted}" in status
    assert "next_retry_ts=0" in status

    now[0] += 3600
    assert ea._serve_tick() == "landing"
    now[0] += 86400 - 3600
    assert ea._serve_tick().startswith("no_apply_work ")
    assert ea._last_apply_ts(conn) == now[0]


def test_apply_pass_label_only_queue_is_an_intentional_empty_check(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    ea = pkg["ea"]

    assert ea._apply_pass_outcome(
        "roadmap_issue_skipped_label: skipped: #5 label blocked"
    ) == ea._APPLY_PASS_EMPTY


def test_apply_pass_fetch_failure_keeps_cursor_and_retries_on_wake(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="86400")
    ea = pkg["ea"]
    conn = pkg["db"].get_db()
    now = [1_800_000_000]
    monkeypatch.setattr(ea.time, "time", lambda: now[0])
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo_root=None: ([], "timeout"))
    monkeypatch.setattr(ea, "run_evolve_landing_pass", lambda: "landing")
    ea._record_apply_pass(conn, now[0] - 86400, "no_apply_work")

    assert ea.run_evolve_apply_pass() == "roadmap_issue_fetch_error: timeout"
    assert ea._last_apply_ts(conn) == now[0] - 86400
    assert ea.apply_retry_at(conn) == now[0] + 3600
    now[0] += 3600
    assert ea._serve_tick() == "roadmap_issue_fetch_error: timeout"
    assert ea._last_apply_ts(conn) == now[0] - 90000
    assert ea.apply_retry_at(conn) == now[0] + 3600


def test_apply_pass_status_distinguishes_attempt_dispatch_and_retry(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    ea = pkg["ea"]
    ea._record_apply_pass(conn, 1000, "spawned roadmap_issue=#1 ok")
    ea._record_transient_apply_pass(conn, "conflicted_pr_fetch_error: timeout")

    out = _tool(pkg, "evolve_apply_status")()

    assert "last_attempt_ts=" in out
    assert "last_successful_dispatch_ts=" in out
    assert "next_retry_ts=" in out and "next_retry_ts=0" not in out


def test_apply_daemon_uses_short_sleep_for_transient_outcome(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    ea = pkg["ea"]
    sleeps = []
    monkeypatch.setattr(ea, "run_evolve_apply_pass", lambda: "applier_running n=1")

    def _stop_after_sleep(delay):
        sleeps.append(delay)
        raise StopIteration

    monkeypatch.setattr(ea, "daemon_sleep", _stop_after_sleep)
    try:
        ea._serve_loop()
    except StopIteration:
        pass

    assert sleeps == [ea._TRANSIENT_APPLY_RETRY_S]


# ── repo-root resolution + auto-provisioning ───────────────────────────────

def test_repo_root_prefers_env_override(tmp_path, monkeypatch):
    """An explicit THREADKEEPER_EVOLVE_REPO_ROOT pins the checkout and skips
    auto-resolution."""
    external = tmp_path / "external_repo"
    external.mkdir()
    monkeypatch.setenv("THREADKEEPER_EVOLVE_REPO_ROOT", str(external))
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    assert pkg["ea"]._repo_root() == external


def test_repo_root_defaults_to_managed_checkout(tmp_path, monkeypatch):
    """Isolation (#164): with no override and auto-clone on (the default), the
    loops resolve to the dedicated managed checkout under the DB dir — NOT the
    editable package-parent, which for a dev install is the user's own working
    tree that must never be branch-switched by the applier."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    assert pkg["ea"]._repo_root() == pkg["ea"]._managed_repo_dir()


def test_repo_root_falls_back_in_place_when_autoclone_off(tmp_path, monkeypatch):
    """The escape hatch: THREADKEEPER_EVOLVE_AUTO_CLONE=0 keeps the pre-isolation
    in-place behaviour, resolving to the editable package-parent checkout."""
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    monkeypatch.setattr(pkg["ea"], "EVOLVE_AUTO_CLONE", False)
    from pathlib import Path as _P
    pkg_parent = _P(pkg["ea"].__file__).resolve().parent.parent
    if (pkg_parent / ".git").exists():
        assert pkg["ea"]._repo_root() == pkg_parent
    else:  # installed non-editable → no in-place checkout, still managed
        assert pkg["ea"]._repo_root() == pkg["ea"]._managed_repo_dir()


def test_managed_repo_dir_is_under_db_dir(tmp_path, monkeypatch):
    """The auto-cloned checkout lives next to the DB so it is stable across
    restarts (PyPI/site-packages installs resolve here)."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    assert pkg["ea"]._managed_repo_dir() == (
        pkg["ea"].DB_PATH.parent / "evolve-repo"
    )


def test_ensure_repo_ready_uses_existing_checkout(tmp_path, monkeypatch):
    """The steady-state path: the resolved managed checkout is already a git
    tree (provisioned on a prior pass) → ready, no re-provisioning."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(pkg["ea"], "_is_git_repo", lambda path: True)
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_auto_recovery_allowed", lambda path: False,
    )

    def _no_provision(dest):
        raise AssertionError("must not provision when a checkout exists")
    monkeypatch.setattr(pkg["ea"], "_provision_managed_repo", _no_provision)

    root, err = pkg["ea"]._ensure_repo_ready()
    assert err == ""
    assert root == pkg["ea"]._repo_root()


def test_managed_checkout_refreshes_to_latest_origin_base(tmp_path, monkeypatch):
    """A later pass must branch from the current remote base, not clone day."""
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    repo = pkg["ea"]._managed_repo_dir()
    remote = tmp_path / "remote.git"
    source = tmp_path / "source"

    def run(*cmd, cwd=None):
        proc = subprocess.run(
            list(cmd), cwd=str(cwd) if cwd else None, text=True,
            capture_output=True, check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(proc.stderr or proc.stdout)
        return proc

    run("git", "init", "--bare", str(remote))
    run("git", "init", "-b", "main", str(source))
    run("git", "config", "user.email", "test@example.com", cwd=source)
    run("git", "config", "user.name", "Test", cwd=source)
    (source / "base.txt").write_text("first\n", encoding="utf-8")
    run("git", "add", "base.txt", cwd=source)
    run("git", "commit", "-m", "base", cwd=source)
    run("git", "remote", "add", "origin", str(remote), cwd=source)
    run("git", "push", "-u", "origin", "main", cwd=source)
    run("git", "clone", "--branch", "main", str(remote), str(repo))
    old_head = run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()

    (source / "upstream.txt").write_text("new base\n", encoding="utf-8")
    run("git", "add", "upstream.txt", cwd=source)
    run("git", "commit", "-m", "advance base", cwd=source)
    run("git", "push", "origin", "main", cwd=source)
    upstream_head = run("git", "rev-parse", "HEAD", cwd=source).stdout.strip()
    monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_COMMIT", upstream_head)

    root, err = pkg["ea"]._ensure_repo_ready()

    assert err == ""
    assert root == repo
    assert (repo / "upstream.txt").read_text(encoding="utf-8") == "new base\n"
    assert run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip() == upstream_head
    assert upstream_head != old_head


@pytest.mark.parametrize(
    "source",
    ["http://github.com/po4erk91/thread-keeper", "https://example.invalid/repo"],
)
def test_managed_provision_refuses_untrusted_source_before_clone(
    tmp_path, monkeypatch, source,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_URL", source)
    monkeypatch.setattr(
        pkg["ea"],
        "_run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("must not run git or install from an untrusted URL")
        ),
    )

    out = pkg["ea"]._provision_managed_repo(tmp_path / "managed-repo")

    assert out.startswith("ERR evolve_repo_url_refused"), out


def test_managed_provision_aborts_on_pinned_ref_mismatch_before_venv(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    commands = []
    monkeypatch.setattr(
        pkg["ea"], "_run", lambda cmd, *args, **kwargs: commands.append(cmd) or ""
    )
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_head", lambda dest: ("0" * 40, "")
    )

    out = pkg["ea"]._provision_managed_repo(tmp_path / "managed-repo")

    assert out.startswith("ERR evolve_repo_pin_mismatch"), out
    assert any(cmd[:2] == ["git", "clone"] for cmd in commands)
    assert any(cmd[:3] == ["git", "checkout", "--detach"] for cmd in commands)
    assert not any("venv" in " ".join(cmd) for cmd in commands)
    assert not any("install" in cmd for cmd in commands)


def test_ensure_repo_ready_recovers_dirty_managed_base_before_refresh(
    tmp_path, monkeypatch,
):
    """A dead child can leave WIP on main if branch setup itself failed.

    Managed refresh must archive and recover that WIP instead of returning
    ``evolve_repo_refresh_blocked_dirty`` before the recovery gate is reached.
    """
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    repo = pkg["ea"]._managed_repo_dir()
    remote = tmp_path / "remote.git"

    def run(*cmd, cwd=None):
        proc = subprocess.run(
            list(cmd), cwd=str(cwd) if cwd else None, text=True,
            capture_output=True, check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(proc.stderr or proc.stdout)
        return proc

    run("git", "init", "--bare", str(remote))
    run("git", "init", "-b", "main", str(repo))
    run("git", "config", "user.email", "test@example.com", cwd=repo)
    run("git", "config", "user.name", "Test", cwd=repo)
    (repo / "shared.txt").write_text("base\n", encoding="utf-8")
    run("git", "add", "shared.txt", cwd=repo)
    run("git", "commit", "-m", "base", cwd=repo)
    run("git", "remote", "add", "origin", str(remote), cwd=repo)
    run("git", "push", "-u", "origin", "main", cwd=repo)
    monkeypatch.setattr(
        pkg["ea"], "EVOLVE_REPO_COMMIT",
        run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip(),
    )

    (repo / "shared.txt").write_text(
        "issue implementation left on main\n", encoding="utf-8"
    )
    (repo / "tests").mkdir()
    orphan = repo / "tests" / "test_other_issue.py"
    orphan.write_text("raise AssertionError('unrelated unfinished feature')\n")
    monkeypatch.setattr(
        pkg["ea"], "_prs_for_head_branch",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("base-branch recovery must not query PR state")
        ),
    )

    root, err = pkg["ea"]._ensure_repo_ready()

    assert root == repo
    assert err == ""
    assert run(
        "git", "status", "--porcelain", "--untracked-files=no", cwd=repo
    ).stdout == ""
    assert (repo / "shared.txt").read_text(encoding="utf-8") == "base\n"
    backups = list(
        (tmp_path / "evolve-recovery").glob("abandoned-wip-main-*.patch")
    )
    assert len(backups) == 1
    assert "issue implementation left on main" in backups[0].read_text(
        encoding="utf-8"
    )
    row = pkg["db"].get_db().execute(
        "SELECT target, summary FROM events WHERE kind=? ORDER BY id DESC",
        (pkg["ea"].EVOLVE_GIT_SAFETY_KIND,),
    ).fetchone()
    assert row["target"] == "managed_repo_refresh"
    assert "recovered_abandoned_wip branch=main" in row["summary"]
    assert not orphan.exists()
    saved = list((tmp_path / "evolve-recovery").glob("untracked-*/tests/*.py"))
    assert len(saved) == 1
    assert "unrelated unfinished feature" in saved[0].read_text()


@pytest.mark.parametrize("mode", ["recover", "explicit", "live", "copy_error"])
def test_untracked_recovery_preserves_work_and_isolates_next_validation(
    tmp_path, monkeypatch, mode,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    ea = pkg["ea"]
    repo = ea._managed_repo_dir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    # Use Git's actual ignore rules, including filenames with spaces/newlines.
    (repo / ".git" / "info" / "exclude").write_text(".venv/\n")
    (repo / ".venv").mkdir()
    runtime = repo / ".venv" / "runtime"
    runtime.write_text("keep runtime")
    (repo / "tests").mkdir()
    source = repo / "tests" / "test_orphan with\nnewline.py"
    source.write_text("unfinished work\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("external target")
    link = repo / "orphan-link"
    link.symlink_to(outside)
    if mode == "explicit":
        monkeypatch.setattr(ea, "EVOLVE_REPO_ROOT", str(repo))
    if mode == "live":
        monkeypatch.setattr(ea, "_running_git_writer_children", lambda conn: ["live"])
    if mode == "copy_error":
        def fail_copy(*args, **kwargs):
            raise OSError("backup unavailable")
        monkeypatch.setattr(ea.shutil, "copy2", fail_copy)

    result = pkg["orig"]["_git_worktree_precondition"](
        pkg["db"].get_db(), repo, "conflict_repair"
    )

    assert runtime.read_text() == "keep runtime"
    assert outside.read_text() == "external target"
    if mode == "recover":
        assert result == ""
        assert not source.exists() and not link.is_symlink()
        backups = list((tmp_path / "evolve-recovery").glob("untracked-*"))
        assert len(backups) == 1
        assert backups[0].stat().st_mode & 0o777 == 0o700
        assert (backups[0] / source.relative_to(repo)).read_text() == "unfinished work\n"
        assert (backups[0] / "orphan-link").is_symlink()
        assert pkg["orig"]["_git_worktree_precondition"](
            pkg["db"].get_db(), repo, "conflict_repair"
        ) == ""
        assert len(list((tmp_path / "evolve-recovery").glob("untracked-*"))) == 1
    else:
        assert source.read_text() == "unfinished work\n" and link.is_symlink()
        if mode == "live":
            assert result.startswith("evolve_git_writer_running")
        elif mode == "copy_error":
            assert "untracked_quarantine_failed" in result
        else:
            assert result == ""


def test_managed_refresh_checks_live_writer_before_dirty_recovery(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    repo = pkg["ea"]._managed_repo_dir()
    monkeypatch.setattr(pkg["ea"], "_is_git_repo", lambda path: True)
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children", lambda conn: ["tk_live"]
    )
    monkeypatch.setattr(
        pkg["ea"], "_tracked_worktree_status",
        lambda path: (_ for _ in ()).throw(
            AssertionError("must not inspect/recover a live writer's WIP")
        ),
    )

    err = pkg["ea"]._refresh_managed_repo(repo)

    assert err == "ERR evolve_repo_refresh_in_use n=1"


def test_managed_provision_fails_before_clone_when_disk_is_low(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    dest = tmp_path / "managed-repo"
    monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_MIN_FREE_BYTES", 1024)
    monkeypatch.setattr(pkg["ea"], "_disk_free_bytes", lambda path: (1023, ""))
    monkeypatch.setattr(
        pkg["ea"], "_run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("must not clone with insufficient disk")
        ),
    )

    out = pkg["ea"]._provision_managed_repo(dest)

    assert out.startswith("ERR evolve_disk_low="), out
    assert "free_bytes=1023" in out and "required_bytes=1024" in out


def test_managed_venv_fails_before_install_when_disk_is_low(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    dest = tmp_path / "managed-repo"
    dest.mkdir()
    monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_MIN_FREE_BYTES", 1024)
    monkeypatch.setattr(pkg["ea"], "_disk_free_bytes", lambda path: (0, ""))
    monkeypatch.setattr(
        pkg["ea"], "_run",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("must not create or install a venv with insufficient disk")
        ),
    )

    out = pkg["ea"]._ensure_managed_venv(dest)

    assert out.startswith("ERR evolve_disk_low="), out


def test_repo_provision_lock_returns_promptly_when_another_process_holds_it(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    lock_path = pkg["ea"].DB_PATH.parent / "evolve-repo-provision.lock"
    ready = tmp_path / "lock-ready"
    holder = subprocess.Popen([
        sys.executable,
        "-c",
        (
            "import fcntl, pathlib, sys, time; "
            "lock=open(sys.argv[1], 'w'); "
            "fcntl.flock(lock, fcntl.LOCK_EX); "
            "pathlib.Path(sys.argv[2]).write_text('ready'); "
            "time.sleep(30)"
        ),
        str(lock_path), str(ready),
    ])
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists(), "lock holder did not become ready"
        monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_PROVISION_LOCK_TIMEOUT_S", 0)

        started = time.monotonic()
        with pkg["ea"]._repo_provision_lock() as err:
            assert err == "ERR evolve_repo_provisioning_in_progress retry_later=1"
        assert time.monotonic() - started < 0.5
    finally:
        holder.terminate()
        holder.wait(timeout=5)


def test_prune_managed_venv_only_removes_default_managed_environment(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    venv = pkg["ea"]._managed_repo_dir() / ".venv"
    venv.mkdir(parents=True)
    (venv / "payload").write_bytes(b"heavy")
    monkeypatch.setattr(pkg["ea"], "_running_git_writer_children", lambda conn: [])

    out = pkg["ea"].prune_managed_venv()

    assert out == "ok evolve_managed_venv_pruned freed_bytes=5"
    assert not venv.exists()
    assert _tool(pkg, "evolve_prune_managed_venv")(confirm=False).startswith(
        "ERR confirmation_required"
    )


def test_ensure_repo_ready_auto_clones_when_missing(tmp_path, monkeypatch):
    """Default behaviour on a PyPI install: no checkout → auto-provision a
    managed one. Works out of the box, no env var required."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    managed = tmp_path / "managed-repo"
    monkeypatch.setattr(pkg["ea"], "_resolve_repo_root", lambda: managed)
    monkeypatch.setattr(pkg["ea"], "_is_git_repo", lambda path: False)
    provisioned = []
    monkeypatch.setattr(
        pkg["ea"], "_provision_managed_repo",
        lambda dest: provisioned.append(dest) or "",
    )

    root, err = pkg["ea"]._ensure_repo_ready()
    assert err == ""
    assert root == managed
    assert provisioned == [managed]


def test_ensure_repo_ready_disabled_flag_blocks_auto_clone(tmp_path, monkeypatch):
    """The flag only DISABLES the default: with auto-clone off and no checkout,
    the loops report a clear error and never provision."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    managed = tmp_path / "managed-repo"
    monkeypatch.setattr(pkg["ea"], "_resolve_repo_root", lambda: managed)
    monkeypatch.setattr(pkg["ea"], "_is_git_repo", lambda path: False)
    monkeypatch.setattr(pkg["ea"], "EVOLVE_AUTO_CLONE", False)

    def _no_provision(dest):
        raise AssertionError("must not provision when auto-clone is disabled")
    monkeypatch.setattr(pkg["ea"], "_provision_managed_repo", _no_provision)

    root, err = pkg["ea"]._ensure_repo_ready()
    assert root == managed
    assert err.startswith("ERR evolve_repo_unavailable="), err
    assert "THREADKEEPER_EVOLVE_AUTO_CLONE" in err


def test_ensure_repo_ready_override_not_checkout_errors(tmp_path, monkeypatch):
    """An explicit override that isn't a checkout is never auto-cloned into —
    the user is told to fix the path."""
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    bad = tmp_path / "not-a-repo"
    bad.mkdir()
    monkeypatch.setattr(pkg["ea"], "EVOLVE_REPO_ROOT", str(bad))
    monkeypatch.setattr(pkg["ea"], "_is_git_repo", lambda path: False)

    def _no_provision(dest):
        raise AssertionError("must not provision into an explicit override path")
    monkeypatch.setattr(pkg["ea"], "_provision_managed_repo", _no_provision)

    root, err = pkg["ea"]._ensure_repo_ready()
    assert root == bad
    assert err.startswith("ERR repo_root_not_git="), err
    assert "THREADKEEPER_EVOLVE_REPO_ROOT" in err


def test_apply_evolve_blocks_when_repo_unavailable(tmp_path, monkeypatch):
    """Code/PR path surfaces a repo-provisioning error and never spawns."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    eid = _add_evolve(conn, "some promoted change", status="promoted")
    from pathlib import Path as _P
    monkeypatch.setattr(
        pkg["ea"], "_ensure_repo_ready",
        lambda: (_P("/x"), "ERR evolve_repo_clone_failed=/x: network down"),
    )

    def _boom(**kw):
        raise AssertionError("must not spawn without a ready checkout")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_evolve(eid)
    assert out == "ERR evolve_repo_clone_failed=/x: network down"


def test_apply_roadmap_issue_blocks_when_repo_unavailable(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    from pathlib import Path as _P
    monkeypatch.setattr(
        pkg["ea"], "_ensure_repo_ready",
        lambda: (_P("/x"), "ERR evolve_repo_unavailable=/x (... auto-clone ...)"),
    )

    def _boom(**kw):
        raise AssertionError("must not spawn without a ready checkout")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue()
    assert out.startswith("ERR evolve_repo_unavailable="), out


def test_run_apply_pass_single_flight(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "promoted change", status="promoted")
    import os
    conn.execute(
        "INSERT INTO tasks (id, pid, cwd, prompt, started_at) "
        "VALUES (?,?,?,?,?)",
        ("tk_apl2", os.getpid(), "/tmp",
         pkg["ea"].EVOLVE_APPLY_PROMPT_PREFIX + " working", int(time.time())),
    )
    conn.commit()

    def _boom(**kw):
        raise AssertionError("must not spawn while an applier runs")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)
    assert "applier_running" in pkg["ea"].run_evolve_apply_pass(force=True)


# ── poison-issue backoff + dead-letter (#82) ───────────────────────────────

def _seed_attempts(conn, ea, issue_number, n, created_at=None):
    """Insert `n` roadmap_issue_attempt event rows for an issue."""
    import time as _t
    ts = created_at if created_at is not None else int(_t.time())
    for _ in range(int(n)):
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("s_seed", ea.ROADMAP_ISSUE_ATTEMPT_KIND, str(int(issue_number)),
             "spawned", ts),
        )
    conn.commit()


def test_roadmap_issue_backoff_window_escalates(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    ea = pkg["ea"]
    base = ea.ROADMAP_ISSUE_BACKOFF_BASE_S
    assert ea._roadmap_issue_backoff_window_s(0) == 0
    assert ea._roadmap_issue_backoff_window_s(1) == int(base)
    assert ea._roadmap_issue_backoff_window_s(2) == int(base * 2)
    assert ea._roadmap_issue_backoff_window_s(3) == int(base * 4)
    # never exceeds the cap, even for a large attempt count
    assert ea._roadmap_issue_backoff_window_s(50) == ea.ROADMAP_ISSUE_BACKOFF_CAP_S
    # the first backoff window genuinely exceeds the fixed 24h claim TTL, so it
    # defers re-selection beyond the claim expiry rather than re-firing at 24h
    assert ea._roadmap_issue_backoff_window_s(1) > ea.ROADMAP_ISSUE_CLAIM_TTL_S


def test_open_roadmap_issues_defers_issue_in_backoff(tmp_path, monkeypatch):
    """A roadmap issue that just had an attempt is NOT re-selected on the very
    next eligible pass — the escalating cooldown excludes it (acceptance: no
    re-attempt on the next pass)."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Poison issue")], ""),
    )
    _seed_attempts(conn, pkg["ea"], 6, 1)  # one recent attempt → in backoff

    issues, err = pkg["ea"]._open_roadmap_issues(conn)
    assert err == ""
    assert issues == []  # deferred by backoff

    # an exact human override bypasses the cooldown
    issues2, _ = pkg["ea"]._open_roadmap_issues(conn, skip_backoff=False)
    assert [int(i["number"]) for i in issues2] == [6]


def test_open_roadmap_issues_reselectable_after_backoff_lapses(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Slow issue")], ""),
    )
    # the single attempt is older than the first backoff window → eligible again
    old = int(time.time()) - pkg["ea"]._roadmap_issue_backoff_window_s(1) - 10
    _seed_attempts(conn, pkg["ea"], 6, 1, created_at=old)

    issues, err = pkg["ea"]._open_roadmap_issues(conn)
    assert err == ""
    assert [int(i["number"]) for i in issues] == [6]


def test_open_roadmap_issues_dead_letters_after_max_attempts(
    tmp_path, monkeypatch,
):
    """After K attempts the issue is excluded from auto-selection and flagged
    once (blocked label + summary comment); the flag is idempotent and the
    read-only path never writes (acceptance: dead-letter excludes after K)."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Poison issue")], ""),
    )
    labeled, commented = [], []
    monkeypatch.setattr(
        pkg["ea"], "_apply_blocked_label",
        lambda issue_number, repo_root=None: (
            labeled.append(int(issue_number)) or ""
        ),
    )
    monkeypatch.setattr(
        pkg["ea"], "_comment_dead_letter",
        lambda issue, attempts, repo_root=None, **_: (
            commented.append((int(issue["number"]), attempts))
            or ("https://x/issues/6#issuecomment-dl", "")
        ),
    )
    K = pkg["ea"].ROADMAP_ISSUE_MAX_ATTEMPTS
    _seed_attempts(conn, pkg["ea"], 6, K)

    # read-only selection: excluded, but NO gh writes
    issues, err = pkg["ea"]._open_roadmap_issues(conn)
    assert err == "" and issues == []
    assert labeled == [] and commented == []

    # the real drain path flags it exactly once
    issues2, _ = pkg["ea"]._open_roadmap_issues(conn, flag_dead_letter=True)
    assert issues2 == []
    assert labeled == [6]
    assert commented == [(6, K)]
    assert pkg["ea"]._roadmap_issue_dead_lettered(conn, 6) is True

    # idempotent: a second flagging pass does not re-label / re-comment
    pkg["ea"]._open_roadmap_issues(conn, flag_dead_letter=True)
    assert labeled == [6]
    assert commented == [(6, K)]


def test_apply_roadmap_issue_records_attempt_then_backs_off(
    tmp_path, monkeypatch,
):
    """End-to-end: a spawned (mocked) child records an attempt; the very next
    queue pass defers the issue via backoff instead of re-spawning a child."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Poison issue")], ""),
    )
    calls = {}
    _mock_spawn(monkeypatch, calls)

    out = pkg["ea"].apply_roadmap_issue()
    assert out.startswith("spawned roadmap_issue=#6"), out
    assert pkg["ea"]._roadmap_issue_attempt_state(conn, 6)[0] == 1

    # next pass: #6 in backoff → nothing startable, child NOT re-spawned
    def _boom(**kw):
        raise AssertionError("issue in backoff must not re-spawn a child")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out2 = pkg["ea"].apply_roadmap_issue()
    assert out2 == "no_roadmap_issue", out2
    assert pkg["ea"]._roadmap_issue_attempt_state(conn, 6)[0] == 1


def test_apply_roadmap_issue_dead_letter_blocks_auto_but_exact_overrides(
    tmp_path, monkeypatch,
):
    """After the cap, the auto-drain excludes + flags the issue and never
    spawns; an explicit exact-issue call still force-retries it."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([_issue(6, "Poison issue")], ""),
    )
    labeled = []
    monkeypatch.setattr(
        pkg["ea"], "_apply_blocked_label",
        lambda issue_number, repo_root=None: (
            labeled.append(int(issue_number)) or ""
        ),
    )
    K = pkg["ea"].ROADMAP_ISSUE_MAX_ATTEMPTS
    _seed_attempts(conn, pkg["ea"], 6, K)

    def _boom(**kw):
        raise AssertionError("dead-lettered issue must not auto-spawn")
    import threadkeeper.tools.spawn as spawn_mod
    monkeypatch.setattr(spawn_mod, "_spawn_impl", _boom)

    out = pkg["ea"].apply_roadmap_issue()
    assert out == "no_roadmap_issue", out
    assert labeled == [6]

    # exact mode bypasses the cap and spawns (records attempt K+1)
    calls = {}
    _mock_spawn(monkeypatch, calls)
    out2 = pkg["ea"].apply_roadmap_issue(issue_number=6)
    assert out2.startswith("spawned roadmap_issue=#6"), out2
    assert pkg["ea"]._roadmap_issue_attempt_state(conn, 6)[0] == K + 1


def test_roadmap_attempt_ledger_classifies_and_omits_applied(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    K = pkg["ea"].ROADMAP_ISSUE_MAX_ATTEMPTS
    _seed_attempts(conn, pkg["ea"], 6, 1)        # backoff
    _seed_attempts(conn, pkg["ea"], 7, K)        # dead-letter
    _seed_attempts(conn, pkg["ea"], 8, 1)        # attempted then applied
    pkg["ea"].mark_roadmap_issue_applied(conn, 8, "https://github.com/o/r/pull/8")

    ledger = pkg["ea"].roadmap_attempt_ledger(conn)
    states = {e["number"]: e["state"] for e in ledger}
    assert states.get(6) == "backoff"
    assert states.get(7) == "dead_letter"
    assert 8 not in states  # applied issues are done, not stuck
    six = next(e for e in ledger if e["number"] == 6)
    assert six["attempts"] == 1
    assert six["backoff_left_s"] > 0


def test_evolve_apply_status_surfaces_attempt_ledger(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_issues",
        lambda repo_root=None: ([], ""),
    )
    K = pkg["ea"].ROADMAP_ISSUE_MAX_ATTEMPTS
    _seed_attempts(conn, pkg["ea"], 82, K)  # dead-letter
    _seed_attempts(conn, pkg["ea"], 50, 1)  # backoff

    out = _tool(pkg, "evolve_apply_status")()
    assert "roadmap_dead_letter=1" in out
    assert "roadmap_backoff=1" in out
    assert "roadmap attempt ledger" in out
    assert "#82  attempts=" in out and "dead_letter" in out
    assert "#50  attempts=" in out and "backoff" in out


def test_evolve_apply_status_surfaces_conflicted_prs(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    monkeypatch.setattr(
        pkg["ea"], "_fetch_open_prs",
        lambda repo_root=None: (
            [_pr(44, "Conflicted roadmap PR",
                 head="roadmap/issue-44-conflict-aaaaaa")],
            "",
        ),
    )

    out = _tool(pkg, "evolve_apply_status")()

    assert "autoland=on" in out
    assert "conflicted_prs=1" in out
    assert "failing_prs=0" in out
    assert "landing_prs=0" in out
    assert "applier works on #44 (repair)" in out
    assert "own PRs (oldest first):" in out
    assert "#44  repair  DIRTY  roadmap/issue-44-conflict-aaaaaa" in out
    assert "repairs=0/3" in out


def test_evolve_apply_status_surfaces_stale_merge_recovery(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch, interval="604800")
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES (?, 'evolve_git_safety', 'roadmap_issue', ?, ?)",
        (
            "s_test",
            "recovered_stale_merge pr=#7 branch=roadmap/issue-7 "
            "backup=stale-merge-pr-7.patch",
            int(time.time()),
        ),
    )
    conn.commit()

    out = _tool(pkg, "evolve_apply_status")()

    assert "evolve_git_safety: recovered_stale_merge pr=#7" in out


def test_managed_checkout_recovers_abandoned_wip_without_merge(
    tmp_path, monkeypatch,
):
    """Plain uncommitted WIP from a dead child must not block the backlog.

    No merge is in progress, so the stale-merge recovery does not apply; the
    abandoned-WIP recovery archives the tracked diff and returns the managed
    checkout to the fresh configured base.
    """
    pkg = _bootstrap(tmp_path, monkeypatch, pin_repo=False)
    conn = pkg["db"].get_db()
    monkeypatch.setattr(
        pkg["ea"], "_git_worktree_precondition",
        pkg["orig"]["_git_worktree_precondition"],
    )
    repo = pkg["ea"]._managed_repo_dir()
    remote = tmp_path / "remote.git"

    def git(*args, check=True):
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            text=True,
            capture_output=True,
            check=False,
        )
        if check and proc.returncode != 0:
            raise AssertionError(proc.stderr or proc.stdout)
        return proc

    repo.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare", str(remote)],
        text=True,
        capture_output=True,
        check=True,
    )
    git("init", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    (repo / "shared.txt").write_text("base\n", encoding="utf-8")
    git("add", "shared.txt")
    git("commit", "-m", "base")
    git("remote", "add", "origin", str(remote))
    git("push", "-u", "origin", "main")
    monkeypatch.setattr(
        pkg["ea"], "EVOLVE_REPO_COMMIT",
        git("rev-parse", "origin/main").stdout.strip(),
    )

    branch = "roadmap/issue-9-abandoned-wip"
    git("checkout", "-b", branch)
    (repo / "shared.txt").write_text(
        "wip left by a dead child\n", encoding="utf-8"
    )
    assert git(
        "status", "--porcelain", "--untracked-files=no"
    ).stdout.strip() != ""

    monkeypatch.setattr(
        pkg["ea"], "_prs_for_head_branch",
        lambda head, repo_root=None: ([], ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_running_git_writer_children", lambda _conn: [],
    )

    out = pkg["ea"]._git_worktree_precondition(
        conn, repo, "roadmap_issue"
    )

    assert out == ""
    assert git("branch", "--show-current").stdout.strip() == "main"
    assert git("status", "--porcelain", "--untracked-files=no").stdout == ""
    backups = list(
        (tmp_path / "evolve-recovery").glob(
            "abandoned-wip-roadmap-issue-9-abandoned-wip-*.patch"
        )
    )
    assert len(backups) == 1
    assert "wip left by a dead child" in backups[0].read_text(encoding="utf-8")
    assert backups[0].stat().st_mode & 0o777 == 0o600
    row = conn.execute(
        "SELECT target, summary FROM events WHERE kind=? ORDER BY id DESC",
        (pkg["ea"].EVOLVE_GIT_SAFETY_KIND,),
    ).fetchone()
    assert row["target"] == "roadmap_issue"
    assert "recovered_abandoned_wip" in row["summary"]
    assert backups[0].name in row["summary"]


def test_abandoned_wip_fail_closed_when_pr_state_unreadable(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    branch = "roadmap/issue-9-abandoned-wip"
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_auto_recovery_allowed", lambda repo: True,
    )
    monkeypatch.setattr(
        pkg["ea"], "_merge_in_progress", lambda repo: (False, ""),
    )
    monkeypatch.setattr(pkg["ea"], "_current_branch", lambda repo: (branch, ""))
    monkeypatch.setattr(
        pkg["ea"], "_prs_for_head_branch",
        lambda head, repo_root=None: ([], "gh_pr_list_timeout"),
    )
    monkeypatch.setattr(
        pkg["ea"], "_archive_abandoned_wip_diff",
        lambda *args: (_ for _ in ()).throw(
            AssertionError("unreadable PR state must never be reset")
        ),
    )

    recovered, reason = pkg["ea"]._recover_abandoned_managed_wip(
        tmp_path / "repo"
    )

    assert recovered is False
    assert reason == "abandoned_wip_pr_fetch_failed=gh_pr_list_timeout"


def test_abandoned_wip_ignores_non_applier_branch(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    monkeypatch.setattr(
        pkg["ea"], "_managed_repo_auto_recovery_allowed", lambda repo: True,
    )
    monkeypatch.setattr(
        pkg["ea"], "_merge_in_progress", lambda repo: (False, ""),
    )
    monkeypatch.setattr(
        pkg["ea"], "_current_branch", lambda repo: ("feature/operator-work", "")
    )

    recovered, reason = pkg["ea"]._recover_abandoned_managed_wip(
        tmp_path / "repo"
    )

    assert recovered is False
    assert reason == "abandoned_wip_non_applier_branch=feature/operator-work"


# ── stale Curator passes and the turn-taking between maintenance queues ──

def _endorsed_pass_with_reports(pkg, conn, pass_id, endorsed_at, batch_count):
    conn.execute(
        "INSERT INTO curator_passes "
        "(pass_id, inventory_fingerprint, expected_batches, mode, "
        "audit_manifest_path, created_at, updated_at, completed_at, endorsed_at) "
        "VALUES (?, 'a', ?, 'advisory', '/tmp/audit.json', ?, ?, ?, ?)",
        (pass_id, batch_count, endorsed_at, endorsed_at, endorsed_at, endorsed_at),
    )
    conn.commit()
    reports = [
        _write_report(
            pkg, name=f"REPORT-{pass_id}-batch-{index:03d}-of-{batch_count:03d}.md",
        )
        for index in range(1, batch_count + 1)
    ]
    for index, report in enumerate(reports, start=1):
        conn.execute(
            "INSERT INTO curator_batches "
            "(pass_id, batch_index, report_name, state, completed_at, "
            "provenance_sha256) VALUES (?, ?, ?, 'complete', ?, ?)",
            (
                pass_id, index, report.name, endorsed_at,
                pkg["ea"].curator_report_sha256(report.read_text()),
            ),
        )
    conn.commit()
    return reports


def test_only_the_newest_endorsed_curator_pass_has_pending_reports(
    tmp_path, monkeypatch,
):
    """An older pass audited an inventory that has since changed. Replaying
    its reports applies nothing and keeps newer advice waiting behind it."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    now = int(time.time())
    _endorsed_pass_with_reports(pkg, conn, "older-pass", now - 86400, 2)
    newest = _endorsed_pass_with_reports(pkg, conn, "newest-pass", now, 1)

    assert pkg["ea"]._pending_curator_reports(conn) == newest


def test_superseded_curator_reports_stay_out_once_the_newest_pass_is_applied(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    now = int(time.time())
    _endorsed_pass_with_reports(pkg, conn, "older-pass", now - 86400, 2)
    newest = _endorsed_pass_with_reports(pkg, conn, "newest-pass", now, 1)
    digest = pkg["ea"].curator_report_sha256(newest[0].read_text())
    assert pkg["ea"].mark_curator_report_applied(
        conn, str(newest[0]), digest, "handled",
    ).endswith("applied=1")

    assert pkg["ea"]._pending_curator_reports(conn) == []


@pytest.mark.parametrize("count", [0, 1])
def test_retired_reports_survive_newer_cleanup_and_restart(
    tmp_path, monkeypatch, count,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    from threadkeeper import curator, workflow_artifacts as artifacts

    conn = pkg["db"].get_db()
    now = int(time.time())
    older = _endorsed_pass_with_reports(pkg, conn, "older", now - 300000, 2)
    newer = _endorsed_pass_with_reports(pkg, conn, "newer", now - 200000, 1)
    conn.execute("UPDATE curator_passes SET endorsed_at=NULL WHERE pass_id='newer'")
    conn.execute("UPDATE curator_batches SET batch_text=? WHERE pass_id='older'", ("x" * 1700,))
    conn.commit()
    monkeypatch.setattr(curator, "_invalidate_unbound_batch_reports", lambda *args: False)
    assert curator._refresh_pass_completion(conn, "newer", now - 200000)
    assert conn.execute("SELECT COUNT(*) FROM curator_report_retirements").fetchone()[0] == 2
    assert conn.execute("SELECT DISTINCT apply_state FROM curator_batches WHERE pass_id='older'").fetchone()[0] == "unapplied"
    assert pkg["ea"]._pending_curator_reports(conn) == newer
    assert pkg["ea"]._manifest_report_is_eligible(conn, older[0]) is False
    digest = pkg["ea"].curator_report_sha256(newer[0].read_text())
    assert pkg["ea"].mark_curator_report_applied(conn, str(newer[0]), digest, "handled").endswith("applied=1")
    assert "report_superseded" in pkg["ea"].mark_curator_report_applied(
        conn, str(older[0]), pkg["ea"].curator_report_sha256(older[0].read_text()), "handled"
    )

    if count:
        _endorsed_pass_with_reports(pkg, conn, "count-control", now - 100000, 1)
        conn.execute("UPDATE curator_batches SET apply_state='applied' WHERE pass_id='count-control'")
    retryable = _endorsed_pass_with_reports(pkg, conn, "retryable", now - 250000, 1)
    conn.execute("UPDATE curator_passes SET endorsed_at=NULL WHERE pass_id='retryable'")
    conn.execute("UPDATE curator_batches SET state='failed', batch_text='recovery' WHERE pass_id='retryable'")
    conn.execute("UPDATE curator_passes SET audit_manifest_path=''")
    conn.execute(
        "INSERT INTO tasks (id,pid,cwd,prompt,started_at) VALUES ('active',0,'/',?,?)",
        (pkg["ea"].EVOLVE_APPLY_PROMPT_PREFIX, now),
    )
    conn.commit()
    monkeypatch.setattr(artifacts, "WORKFLOW_RETENTION_DAYS", 1)
    monkeypatch.setattr(artifacts, "WORKFLOW_RETENTION_COUNT", count)
    assert "rows=0" in artifacts.run_workflow_retention(conn, now=now, dry_run=True)
    assert "rows=0" in artifacts.run_workflow_retention(conn, now=now)
    conn.execute("UPDATE tasks SET ended_at=? WHERE id='active'", (now,))
    conn.commit()
    real_unlink = artifacts.os.unlink

    def fail_old(path):
        if Path(path) in older:
            raise OSError("temporary failure")
        return real_unlink(path)

    monkeypatch.setattr(artifacts.os, "unlink", fail_old)
    assert "file_errors=2" in artifacts.run_workflow_retention(conn, now=now)
    assert "deleted_rows=1" in artifacts.run_workflow_retention(conn, now=now + 1)
    assert conn.execute("SELECT 1 FROM curator_passes WHERE pass_id='newer'").fetchone() is None
    conn.close()
    conn = pkg["db"].get_db()
    assert pkg["ea"]._pending_curator_reports(conn) == []
    result = subprocess.run(
        [sys.executable, "-c", "from threadkeeper.db import get_db; "
         "from threadkeeper.evolve_applier import _pending_curator_reports; "
         "assert _pending_curator_reports(get_db()) == []"],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert all("superseded" in pkg["ea"].mark_curator_report_applied(
        conn, str(p), pkg["ea"].curator_report_sha256(p.read_text()), "handled"
    ) for p in older)
    monkeypatch.setattr(artifacts.os, "unlink", real_unlink)
    assert "deleted_rows=1" in artifacts.run_workflow_retention(conn, now=now + 2)
    assert not any(p.exists() for p in older)
    assert "deleted_rows=0" in artifacts.run_workflow_retention(conn, now=now + 3)
    assert retryable[0].exists()
    assert conn.execute("SELECT batch_text FROM curator_batches WHERE pass_id='retryable'").fetchone()[0] == "recovery"
    orphan_dir = tmp_path / "orphan-reports"
    orphan_dir.mkdir()
    (orphan_dir / older[0].name).write_text("CURATOR_PASS_COMPLETE\n")
    monkeypatch.setattr(pkg["ea"], "CURATOR_REPORTS_DIR", orphan_dir)
    assert pkg["ea"]._latest_complete_curator_report(conn) is None
    conn.close()


def test_promoted_suggestion_takes_the_turn_after_a_curator_report(
    tmp_path, monkeypatch,
):
    """A Curator pass can leave dozens of reports. Without turn-taking the
    promoted suggestions behind them never run."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "older promoted code change", status="promoted",
                created_at=1000)
    report = _write_report(pkg)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    first = pkg["ea"].run_evolve_apply_pass(force=True)
    second = pkg["ea"].run_evolve_apply_pass(force=True)

    assert f"curator_report={report.name}" in first
    assert "older promoted code change" in calls["prompt"], second


def test_curator_report_takes_the_turn_after_a_promoted_suggestion(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _add_evolve(conn, "first promoted change", status="promoted", created_at=1000)
    _add_evolve(conn, "second promoted change", status="promoted", created_at=2000)
    report = _write_report(pkg)
    calls = {}
    _mock_spawn(monkeypatch, calls)

    pkg["ea"].run_evolve_apply_pass(force=True)
    pkg["ea"].run_evolve_apply_pass(force=True)
    third = pkg["ea"].run_evolve_apply_pass(force=True)

    assert f"curator_report={report.name}" in third


# ── a suggestion the applier cannot land returns to the reviewer ────────

def _finish_attempt(pkg, conn, final_line):
    """Record the mocked implementer child as finished with one final line."""
    import threadkeeper.config as cfg

    cfg.TASK_LOG_DIR.mkdir(parents=True, exist_ok=True)
    (cfg.TASK_LOG_DIR / "tk_ap.log").write_text(
        "  EVOLVE_APPLY_ABORTED reason=<why>   (could not complete safely).\n"
        "work log\n" + final_line + "\n",
        encoding="utf-8",
    )
    now = int(time.time())
    conn.execute(
        "INSERT OR REPLACE INTO tasks (id, pid, parent_cid, spawned_cid, cwd, "
        "prompt, started_at, ended_at, return_code) "
        "VALUES ('tk_ap', 1, 'p', 'c', '/x', 'done', ?, ?, 0)",
        (now - 60, now),
    )
    conn.commit()


def _suggestion_state(conn, suggestion_id):
    return conn.execute(
        "SELECT status, review_reason FROM evolve WHERE id=?", (suggestion_id,),
    ).fetchone()


def test_suggestion_the_child_declined_returns_to_the_reviewer(
    tmp_path, monkeypatch,
):
    """The child can only open a pull request. A suggestion that is already
    implemented used to be dispatched again on every turn, forever."""
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    declined = _add_evolve(conn, "already built change", status="promoted",
                           created_at=1000)
    _add_evolve(conn, "next promoted change", status="promoted", created_at=2000)
    calls = {}
    _mock_spawn(monkeypatch, calls)
    pkg["ea"].run_evolve_apply_pass(force=True)
    _finish_attempt(
        pkg, conn, "EVOLVE_APPLY_ABORTED reason=Requested workflow already exists",
    )

    pkg["ea"].run_evolve_apply_pass(force=True)

    state = _suggestion_state(conn, declined)
    assert state["status"] == "pending"
    assert "Requested workflow already exists" in state["review_reason"]
    assert "next promoted change" in calls["prompt"]


def test_suggestion_without_a_result_returns_after_the_attempt_limit(
    tmp_path, monkeypatch,
):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    silent = _add_evolve(conn, "change that never lands", status="promoted")
    _mock_spawn(monkeypatch, {})
    attempt_cap = int(pkg["ea"].ROADMAP_ISSUE_MAX_ATTEMPTS)
    for _ in range(attempt_cap):
        pkg["ea"].run_evolve_apply_pass(force=True)
        assert _suggestion_state(conn, silent)["status"] == "promoted"
    _finish_attempt(pkg, conn, "the child stopped without a final line")

    pkg["ea"].run_evolve_apply_pass(force=True)

    state = _suggestion_state(conn, silent)
    assert state["status"] == "pending"
    assert f"{attempt_cap} applier attempts" in state["review_reason"]


def test_prompt_echo_of_the_abort_line_is_not_a_verdict(tmp_path, monkeypatch):
    pkg = _bootstrap(tmp_path, monkeypatch)
    conn = pkg["db"].get_db()
    _finish_attempt(pkg, conn, "EVOLVE_APPLY_COMPLETE pr=https://example.test/pr/1")

    assert pkg["ea"]._abort_reason("tk_ap") == ""
