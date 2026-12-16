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
