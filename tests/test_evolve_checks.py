"""Reviewer contract, ordering and private, bounded production evidence."""
import json
import subprocess
import time
from contextlib import closing

import pytest

CHECKS = "system=clear tokens=finding memory=unknown security=tracked coordination=clear"


@pytest.fixture
def store(mp_with_cid):
    pkg = mp_with_cid("abcd1234-5555-6666-7777-888899990000")
    with closing(pkg["db"].get_db()) as conn:
        yield conn


def test_snapshot_is_aggregate_and_checks_all_five_areas(store):
    from threadkeeper.evolve_checks import audit_snapshot, CHECKS as keys
    now = int(time.time())
    for i, age in enumerate((0, 90000, 700000)):
        store.execute(
            "INSERT INTO tasks(id,pid,cwd,prompt,started_at,ended_at,role,tokens_total,"
            "return_code,rss_kb,extra_allowed_tools,retry_of) VALUES(?,0,'','PRIVATE',"
            "?,?,?,100,1,333,'WebSearch,Read','PRIVATE')",
            (str(i), now-age, now-age, "PRIVATE" if not i else "evolve_researcher"),
        )
    store.execute("INSERT INTO caliper_usage VALUES (?,'codex',NULL,NULL,0)", (now,))
    store.execute("INSERT INTO events(session_id,kind,summary,created_at) "
                  "VALUES ('','memory_guard_warn','PRIVATE',?)", (now,))
    report = audit_snapshot(store, now)
    assert tuple(report) == keys
    assert "PRIVATE" not in json.dumps(report)
    assert report["system"]["nonzero_exits"] == 2
    assert report["tokens"]["24h"]["caliper"]["missing"] == 1
    assert report["tokens"]["24h"]["other"]["tokens"] == 100
    assert "evolve_researcher" not in report["tokens"]["24h"]
    assert report["tokens"]["7d"]["evolve_researcher"]["tokens"] == 100
    assert report["memory"]["pressure_events"] == 1
    assert report["memory"]["max_recorded_child_kb"] == 333
    assert report["security"]["local_reader_grants"] == 1
    assert report["coordination"]["retries"] == 2


def test_unavailable_evidence_is_never_an_empty_success(store):
    from threadkeeper.evolve_checks import audit_snapshot
    store.execute("DROP TABLE caliper_usage")
    report = audit_snapshot(store, int(time.time()))
    assert report["tokens"] == {"unavailable": True}
    assert "runs" in report["system"]


def test_reviewer_must_finish_checks_before_publication(store, monkeypatch):
    from threadkeeper import evolve_daemon as ed, memory_access as ma

    monkeypatch.setattr(ma, "current_access", lambda: ma.MemoryAccess("write", "*", "evolve"))
    calls = []
    monkeypatch.setattr(ed, "_fetch_github_issues_for_dedup", lambda repo: ([], ""))
    def create(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "https://github.com/o/r/issues/3", "")
    monkeypatch.setattr(ed, "_run_gh", create)
    issue = dict(title="Review spending", body="Only public evidence.")
    assert ed.create_reviewer_issue(**issue) == "ERR five_audit_checks_required"
    for checks in ("", CHECKS[:-2], CHECKS.replace("tokens=finding", "tokens=clear"),
                   CHECKS + " system=clear", CHECKS.replace("security", "system")):
        result = ed.create_reviewer_issue(**issue, checks=checks, category="tokens")
        assert result == "ERR five_audit_checks_required"
    assert not calls
    assert ed.create_reviewer_issue(**issue, category="tokens", checks=CHECKS,
                                    impact="high").startswith("created #3")
    cmd, = calls
    body = cmd[cmd.index("--body")+1]
    assert body == "<!-- thread-keeper:priority tokens high -->\nOnly public evidence."
    assert ed.create_reviewer_issue(**issue, category="tokens", checks=CHECKS,
                                    impact="normal").startswith("skipped duplicate")
    assert len(calls) == 1


def test_queue_respects_all_gates_then_priority_impact_and_age(store, monkeypatch):
    from threadkeeper import evolve_applier as ea
    from threadkeeper.evolve_checks import priority_marker
    def issue(n, category, impact="normal", label="roadmap", author="OWNER"):
        return dict(number=n, body=priority_marker(category, impact), labels=[label],
                    title="Title", authorAssociation=author)
    backlog = [issue(1, "other"), issue(2, "coordination"), issue(3, "security"),
               issue(4, "memory"), issue(8, "tokens"), issue(6, "tokens"),
               issue(7, "tokens", "high"), issue(9, "system"),
               issue(10, "system", "critical", author="NONE"),
               issue(11, "system", "high", label="blocked"),
               issue(12, "system", label="bug")]
    monkeypatch.setattr(ea, "_fetch_open_issues", lambda repo: (backlog, ""))
    issues, err = ea._open_roadmap_issues(store)
    assert not err
    assert [i["number"] for i in issues] == [9, 7, 6, 8, 4, 3, 2, 1]


def test_legacy_and_invalid_priority():
    from threadkeeper.evolve_checks import issue_priority
    assert issue_priority({"title": "Stop excess token use"}, []) == (1, 2)
    assert issue_priority({"body": "<!-- thread-keeper:priority system elite -->"}, []) == (5, 2)
    assert issue_priority({}, ["security", "bug"]) == (3, 2)


@pytest.mark.parametrize("complete", [True, False])
@pytest.mark.parametrize("stream", [True, False])
def test_zero_exit_requires_complete_five_check_report(store, complete, stream):
    from threadkeeper import _spawn_wrap as wrapper, evolve_daemon as ed
    now = int(time.time())
    store.execute("INSERT INTO tasks(id,pid,cwd,prompt,started_at,role,return_code)"
                  " VALUES('t',0,'',?,?,'evolve_reviewer',0)", (ed.EVOLVE_AUDIT_PROMPT, now))
    report = f"EVOLVE_CHECKS {CHECKS}\nEVOLVE_REVIEW_COMPLETE created=1 updated=0 roadmap_pr=none"
    output = report if complete else report.replace("memory=unknown ", "")
    if stream:
        output = json.dumps({"type": "result", "result": output})
    for _ in range(2):
        wrapper._record_reviewer_outcome(store, "t", output, now)
    row, = store.execute("SELECT kind, summary FROM events WHERE target='t'").fetchall()
    assert row[0] == ("evolve_audit_complete" if complete else "evolve_audit_incomplete")
    assert row[1] == (CHECKS if complete else "ERR incomplete five-check audit")

def _run(conn, role, task, tokens=100, ended=999, code=0, retry=None):
    conn.execute(
        "INSERT INTO tasks(id,pid,cwd,prompt,role,spawned_cid,tokens_total,started_at,"
        "ended_at,return_code,retry_of) VALUES(?,0,'','PRIVATE',?,?,?,?,?,?,?)",
        (task, role, "cid-" + task, tokens, ended - 10, ended, code, retry),
    )


def _event(conn, kind, target, summary="", when=998):
    conn.execute(
        "INSERT INTO events(session_id,kind,target,summary,created_at) VALUES('',?,?,?,?)",
        (kind, target, summary, when),
    )


def test_known_spend_includes_idle_runs_only_counts_linked_outcomes(store):
    from threadkeeper.agent_outcomes import usage_by_role

    _run(store, "shadow_observer", "a")
    _run(store, "shadow_observer", "b", 200)
    _run(store, "shadow_observer", "c", None, code=1)
    _run(store, "shadow_observer", "future", 400, ended=1001)
    _run(store, "shadow_observer", "old", 500, ended=899)
    store.executemany(
        "INSERT INTO memory_proposals(child_cid,tool_name,arguments,memory_scope,status,"
        "created_at,decided_at,result) VALUES(?,'lesson_append','PRIVATE','global',?,995,?,?)",
        [
            ("cid-a", "accepted", 997, "ok slug=PRIVATE key"),
            ("cid-a", "rejected", 996, "PRIVATE"),
            ("cid-a", "accepted", 1005, "ok"),
            ("cid-unknown", "accepted", 994, "PRIVATE"),
        ],
    )
    store.execute(
        "INSERT INTO lesson_usage(slug,created_at,last_used_at) VALUES('PRIVATE',997,998)"
    )
    stats = usage_by_role(store, 900, 1000)["shadow_observer"]
    assert stats["linked"] == {
        "proposals": 3,
        "accepted": 1,
        "rejected": 1,
        "pending": 1,
        "lessons_added": 1,
        "lesson_changes_used_later": 1,
        "runs_with_proposals": 1,
        "known_tokens_with_proposals": 100,
    }
    assert stats["known_tokens_per_accepted"] == stats["tokens"] == 300
    assert stats["tokens_per_measured_run"] == 150
    assert stats["missing"] == stats["errors"] == 1
    assert "failed_tokens" not in stats and "PRIVATE" not in json.dumps(stats)


def test_verdict_is_last_decision_for_assigned_proposal_only(store):
    from threadkeeper.agent_outcomes import usage_by_role

    _run(store, "proposal_verifier", "verifier")
    _event(store, "proposal_review_batch", "verifier", "[1,2]")
    _event(store, "memory_proposal_verdict", "cid-verifier:1", "reject: PRIVATE")
    _event(store, "memory_proposal_verdict", "cid-verifier:1", "accept: PRIVATE")
    _event(store, "memory_proposal_verdict", "cid-verifier:2", "reject: PRIVATE")
    _event(store, "memory_proposal_verdict", "cid-verifier:3", "accept: not assigned")
    _event(store, "proposal_review_batch", "verifier", "broken")
    stats = usage_by_role(store, 900, 1000)["proposal_verifier"]
    assert stats["linked"] == {"verdicts": 2, "accepts": 1, "rejects": 1}
    assert stats["known_tokens_per_verdict"] == 50


def test_audit_and_roadmap_follow_issue_numbers_through_merge(store):
    from threadkeeper.agent_outcomes import usage_by_role

    _run(store, "evolve_reviewer", "review")
    _run(store, "evolve_applier", "apply", 50, code=124)
    _run(store, "evolve_applier", "retry", 60, retry="apply")
    _event(store, "evolve_audit_complete", "review")
    for number in ("4", "4", "7", "9"):
        _event(store, "evolve_issue_filed", number)
    for issue, pr in (("4", "40"), ("7", "70"), ("5", "50")):
        _event(
            store, "roadmap_issue_applied", issue, "https://example.test/a/b/pull/" + pr
        )
    _event(store, "evolve_pr_landing", "40", "merged pr=#40")
    _event(store, "evolve_pr_landing", "50", "merged pr=#50")
    _event(store, "evolve_pr_landing", "70", "ready pr=#70")
    _event(store, "evolve_pr_landing", "70", "merged pr=#70", when=1001)
    roles = usage_by_role(store, 900, 1000)
    assert roles["evolve_reviewer"]["window"] == {
        "filed": 3,
        "with_pr": 2,
        "with_merge": 1,
    }
    assert roles["evolve_reviewer"]["linked"] == {"evolve_audit_complete": 1}
    applied = roles["evolve_applier"]
    assert applied["window"] == {"issues_with_pr": 3, "with_merge": 2}
    assert applied["failed_tokens"] == 50 and applied["retry_tokens"] == 60
    assert applied["known_tokens_per_merged"] == 55


def test_reports_handoffs_and_probes_are_distinct_from_changes(store):
    from threadkeeper.agent_outcomes import usage_by_role

    _run(store, "curator", "cur")
    _run(store, "curator", "verify")
    _run(store, "evolve_researcher", "web")
    _run(store, "probe_runner", "probe")
    store.execute(
        "INSERT INTO curator_passes(pass_id,inventory_fingerprint,expected_batches,"
        "mode,audit_manifest_path,created_at,updated_at) VALUES('p','x',1,'advisory','',990,999)"
    )
    store.execute(
        "INSERT INTO curator_batches(pass_id,batch_index,report_name,task_id,state,"
        "report_written_at,verify_task_id,verify_state) "
        "VALUES('p',1,'r','cur','complete',998,'verify','complete')"
    )
    store.execute(
        "INSERT INTO evolve_research_handoffs(pass_id,target_path,owner_cid,"
        "authorized_at,expires_at,status,completed_at) "
        "VALUES('w','PRIVATE','cid-web',989,1001,'accepted',995)"
    )
    store.execute(
        "INSERT INTO probe_results(category,success,note,created_at) "
        "VALUES('probe',0,'daemon-graded PRIVATE',995)"
    )
    stats = usage_by_role(store, 900, 1000)
    assert stats["curator"]["linked"] == {"reports": 1, "verified_batches": 1}
    assert "known_tokens_per_change" not in stats["curator"]
    assert stats["evolve_researcher"]["linked"]["handed_off"] == 1
    assert stats["probe_runner"]["window"] == {"graded": 1, "passed": 0}
    _event(store, "curator_destructive_action", "p", "PRIVATE")
    assert usage_by_role(store, 900, 1000)["curator"]["known_tokens_per_change"] == 200
