"""CI parallelism: deterministic --forked shards instead of xdist workers."""
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest
import yaml

_spec = importlib.util.spec_from_file_location(
    "_tk_conftest", Path(__file__).with_name("conftest.py"),
)
_conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_conftest)
shard_of = _conftest.shard_of


def test_shards_partition_every_test_exactly_once():
    ids = [f"tests/test_mod_{i % 37}.py::test_case_{i}" for i in range(2000)]
    counts = {1: 0, 2: 0, 3: 0}
    for nodeid in ids:
        shard = shard_of(nodeid, 3)
        assert shard in counts
        assert shard == shard_of(nodeid, 3)  # stable
        counts[shard] += 1
    assert sum(counts.values()) == len(ids)
    assert min(counts.values()) > len(ids) / 3 * 0.85  # roughly balanced


@pytest.fixture
def jobs():
    workflow = yaml.safe_load(
        (Path(__file__).parents[1] / ".github" / "workflows" / "test.yml").read_text()
    )
    return workflow["jobs"]


def test_ci_runs_forked_shards_and_keeps_required_check_names(jobs):
    shard_job = jobs["pytest-shard"]
    assert shard_job["strategy"]["matrix"]["shard"] == [1, 2, 3]
    run_step = next(
        step for step in shard_job["steps"] if step.get("name") == "Run pytest"
    )
    assert run_step["env"]["THREADKEEPER_TEST_SHARD"] == "${{ matrix.shard }}/3"
    command = [
        line.strip() for line in run_step["run"].splitlines()
        if line.strip().startswith("python -m pytest")
    ]
    assert command == ["python -m pytest --forked --tb=short"]

    gate = jobs["pytest"]
    assert gate["name"] == "pytest (py${{ matrix.python }})"
    assert gate["needs"] == ["pytest-shard", "pytest-compat"]
    assert gate["if"] == "always()"
    assert gate["strategy"]["matrix"]["python"] == ["3.11", "3.12", "3.13"]


def test_pr_runs_full_suite_only_on_313_and_main_covers_all_versions(jobs):
    matrix = jobs["pytest-shard"]["strategy"]["matrix"]
    assert matrix["event"] == ["${{ github.event_name }}"]
    assert matrix["python"] == ["3.11", "3.12", "3.13"]
    assert matrix["exclude"] == [
        {"event": "pull_request", "python": "3.11"},
        {"event": "pull_request", "python": "3.12"},
    ]
    compat = jobs["pytest-compat"]
    assert compat["if"] == "github.event_name == 'pull_request'"
    assert compat["strategy"]["matrix"]["python"] == ["3.11", "3.12"]
    command = compat["steps"][-1]["run"]
    assert "python -m pytest" in command
    for suite in ("mcp_sdk_compat", "db_schema", "threads", "brief_performance"):
        assert f"tests/test_{suite}.py" in command


@pytest.mark.parametrize("event", ["pull_request", "push"])
@pytest.mark.parametrize("version", ["3.11", "3.12", "3.13"])
def test_required_checks_reject_failed_or_missing_tests(jobs, event, version):
    step = jobs["pytest"]["steps"][0]
    assert step["env"] == {
        "SHARDS": "${{ needs.pytest-shard.result }}",
        "COMPAT": "${{ needs.pytest-compat.result }}",
        "PYTHON_VERSION": "${{ matrix.python }}",
    }
    compatibility = event == "pull_request" and version != "3.13"
    required = "COMPAT" if compatibility else "SHARDS"
    env = dict(os.environ, GITHUB_EVENT_NAME=event, PYTHON_VERSION=version,
               COMPAT="skipped", SHARDS="skipped")
    for result in ("success", "failure", "cancelled", "skipped"):
        env[required] = result
        check = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", step["run"]], env=env, check=False,
        )
        assert (check.returncode == 0) == (result == "success")
