from datetime import date
from pathlib import Path
import tomllib

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
DOCKERFILE = ROOT / "Dockerfile"
DEPENDABOT = ROOT / ".github" / "dependabot.yml"
PIP_AUDIT_IGNORES = ROOT / ".github" / "pip-audit-ignores.txt"


def _assert_reviewed_pip_audit_suppressions(text: str) -> None:
    """Every active suppression names a tracker, a rationale and a review date."""
    assert "Keep this file empty unless an advisory is demonstrably inapplicable" in text
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        advisory, tracking, rationale, review_by = (
            field.strip() for field in line.split("|")
        )
        assert advisory and tracking.startswith("https://") and rationale, line
        date.fromisoformat(review_by)

BOT_TAGGER_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _workflow_text(name: str) -> str:
    return (WORKFLOWS / name).read_text()


def test_release_tag_escalates_only_inside_the_tag_job():
    data = _workflow("release-tag.yml")
    text = _workflow_text("release-tag.yml")

    # Workflow-level permissions stay read-only; only the tag job may
    # create the tag ref and dispatch publish.yml.
    assert data["permissions"] == {"contents": "read"}
    tag_job = data["jobs"]["tag"]
    assert tag_job["permissions"] == {"contents": "write", "actions": "write"}

    # Fires only after a successful tests run for a push to main.
    assert 'workflows: ["tests"]' in text
    assert "branches: [main]" in text
    assert "conclusion == 'success'" in tag_job["if"]
    assert "event == 'push'" in tag_job["if"]


def test_release_tag_gates_on_version_and_changelog_before_dispatch():
    text = _workflow_text("release-tag.yml")

    # Never re-tags an existing version, never tags without release
    # notes, creates an annotated bot tag via the API, and hands off to
    # publish.yml explicitly (GITHUB_TOKEN tag pushes don't start
    # push-triggered runs).
    assert "git ls-remote --exit-code --tags origin" in text
    assert "^## v${VERSION} " in text
    assert "git/tags" in text
    assert "refs/tags/$TAG" in text
    assert BOT_TAGGER_EMAIL in text
    assert "gh workflow run publish.yml" in text


def test_publish_requires_signed_or_bot_main_tag_and_pypi_environment():
    data = _workflow("publish.yml")
    text = _workflow_text("publish.yml")
    jobs = data["jobs"]

    assert data["permissions"] == {"contents": "read"}
    assert jobs["build"]["needs"] == "authorize"
    assert jobs["publish-pypi"]["needs"] == "build"
    assert jobs["publish-pypi"]["environment"]["name"] == "pypi"
    assert jobs["publish-pypi"]["permissions"] == {
        "contents": "read",
        "id-token": "write",
    }

    assert "Require v* tag ref" in text
    assert "Verify release tag" in text
    assert ".verification.verified" in text
    assert "must be an annotated tag" in text
    assert "Validate release metadata" in text

    # The unsigned path is narrow: explicit dispatch + github-actions[bot]
    # tagger + tag commit already merged to main. Pushed unsigned tags
    # must keep failing authorization.
    assert '"$EVENT" != "workflow_dispatch"' in text
    assert BOT_TAGGER_EMAIL in text
    assert "compare/main..." in text


def test_automatic_release_checks_readme_before_building():
    docs = (ROOT / "docs" / "RELEASING.md").read_text()

    assert "release-tag.yml" in docs
    assert "leave required reviewers unset" in docs
    check = "python scripts/update_readme.py --check"
    assert check in docs
    steps = _workflow("publish.yml")["jobs"]["build"]["steps"]
    metadata = next(s for s in steps if "Validate release metadata" in s.get("name", ""))
    assert check in metadata["run"]
    # The manual signed-tag path stays documented as backfill/override.
    assert "git tag -s" in docs
    assert "Dockerfile Glama-eval pin" in docs


def test_glama_dockerfile_pin_matches_the_project_release():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]

    assert f"threadkeeper=={version}" in DOCKERFILE.read_text()


def test_mcp_requirement_supports_the_skills_and_tasks_extension_surface():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    mcp_req = next(d for d in deps if d.split(">")[0].split("<")[0].strip() == "mcp")
    assert mcp_req == "mcp>=2.3.0,<2.4"

    for importer in (
        ROOT / "threadkeeper" / "_mcp.py",
        ROOT / "threadkeeper" / "elicitation.py",
        ROOT / "threadkeeper" / "tools" / "dialectic.py",
    ):
        text = importer.read_text()
        assert "mcp.server.fastmcp" not in text
    assert "mcp.server.mcpserver" in (ROOT / "threadkeeper" / "_mcp.py").read_text()


def test_ci_matrix_covers_the_supported_mcp_sdk_surface():
    matrix = _workflow("test.yml")["jobs"]["pytest-shard"]["strategy"]["matrix"]
    assert matrix["mcp"] == [">=2.3.0,<3"]
    assert "include" not in matrix
    assert '"mcp${{ matrix.mcp }}"' in _workflow_text("test.yml")

def test_ci_security_scanning_covers_code_and_resolved_dependencies():
    codeql = _workflow("codeql.yml")
    codeql_text = _workflow_text("codeql.yml")
    pip_audit_job = _workflow("test.yml")["jobs"]["pip-audit"]
    dependabot = yaml.safe_load(DEPENDABOT.read_text())

    assert codeql["permissions"] == {
        "contents": "read",
        "security-events": "write",
    }
    assert "branches: [main]" in codeql_text
    assert "cron:" in codeql_text
    assert "github/codeql-action/init@" in codeql_text
    assert "github/codeql-action/analyze@" in codeql_text
    assert "languages: python" in codeql_text
    assert "build-mode: none" in codeql_text
    assert "queries:" not in codeql_text  # Keep the default suite for now.

    audit_text = _workflow_text("test.yml")
    assert pip_audit_job["name"] == "pip-audit (resolved dependencies)"
    assert "python -m pip install -e '.[semantic,dev]'" in audit_text
    assert "python -m pip uninstall -y threadkeeper" in audit_text
    assert "pip-audit --local --strict" in audit_text
    assert "--ignore-vuln" in audit_text
    assert "Malformed .github/pip-audit-ignores.txt entry" in audit_text
    _assert_reviewed_pip_audit_suppressions(PIP_AUDIT_IGNORES.read_text())

    ecosystems = {entry["package-ecosystem"] for entry in dependabot["updates"]}
    assert "docker" in ecosystems


def test_portable_plugin_ci_and_release_assets_are_separate_from_pypi():
    ci = _workflow("test.yml")["jobs"]["agent-plugin"]
    validation = next(s for s in ci["steps"] if s.get("name") == "Validate published schemas and installer parity")
    assert "validate_agent_plugin.py --published" in validation["run"]
    assert "tests/test_agent_plugin.py tests/test_setup.py" in validation["run"]

    publish = _workflow("publish.yml")["jobs"]
    build_steps = publish["build"]["steps"]
    names = [s.get("name") for s in build_steps]
    assert names.index("Validate portable plugin") < names.index("Build portable plugin archive")
    plugin_upload = next(s for s in build_steps if s.get("name") == "Upload plugin archive")
    assert plugin_upload["with"] == {"name": "agent-plugin", "path": "plugin-dist/*.zip"}
    pypi_steps = publish["publish-pypi"]["steps"]
    assert pypi_steps[0]["with"] == {"name": "dist", "path": "dist/"}
    release_steps = publish["github-release"]["steps"]
    plugin_download = next(s for s in release_steps if s.get("name") == "Download plugin archive")
    assert plugin_download["with"] == {"name": "agent-plugin", "path": "plugin-dist/"}
    release_commands = [s["run"] for s in release_steps if s.get("name", "").startswith("Create GitHub Release")]
    assert len(release_commands) == 2
    assert all("dist/* plugin-dist/*.zip" in command for command in release_commands)


def test_every_workflow_action_is_pinned_to_a_commit():
    """A tag or branch can be moved by its owner; a commit SHA cannot."""
    import re

    pinned = re.compile(r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")
    workflows = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    unpinned = [
        f"{path.name}: {line.strip()}"
        for path in sorted(workflows.glob("*.yml"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if "uses:" in line and not pinned.search(line.strip())
    ]

    assert unpinned == []
