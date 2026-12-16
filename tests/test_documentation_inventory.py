"""Keep README and architecture inventory claims in step with the code (#278).

Exact test and tool totals drifted every release, so the docs no longer carry
them. The tool table in docs/ARCHITECTURE.md stays, but it is checked against
the live registry, so a new tool fails here with the row to update instead of
leaving the table silently stale.
"""

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
INVENTORY_DOCS = (ROOT / "README.md", ROOT / "docs" / "ARCHITECTURE.md")
MANUAL_TOTAL_PATTERNS = (
    re.compile(r"\b\d[\d,]*\s+tests?\b", re.IGNORECASE),
    re.compile(r"\b(?:all|currently)\s+\d[\d,]*\s+(?:MCP\s+)?tools?\b", re.IGNORECASE),
    re.compile(r"\bMCP\s+tools?\s*\(\d[\d,]*\s+total\)", re.IGNORECASE),
    re.compile(r"\b(?:entries|tools)\s*(?:—|-)\s*\d[\d,]*\s+of\s+them\b", re.IGNORECASE),
    re.compile(r"^\|\s*Module\s*\|\s*N\s*\|\s*Tools\s*\|$", re.MULTILINE),
)


def test_inventory_docs_do_not_reintroduce_hand_maintained_totals():
    """New tests and tools must not require manually changing documentation."""
    violations = [
        f"{path.relative_to(ROOT)}: {pattern.pattern}"
        for path in INVENTORY_DOCS
        for pattern in MANUAL_TOTAL_PATTERNS
        if pattern.search(path.read_text())
    ]

    assert not violations, (
        "Do not add hand-maintained test or MCP tool totals to README or "
        "docs/ARCHITECTURE.md. Use suite or registry wording instead:\n"
        + "\n".join(violations)
    )


def _architecture_tool_table() -> set[str]:
    text = (ROOT / "docs" / "ARCHITECTURE.md").read_text()
    section = text[text.index("## MCP tools\n"):]
    table = section[section.index("| Module | Tools |"):]
    table = table[:table.index("\n\n")]
    listed: set[str] = set()
    for line in table.splitlines()[2:]:
        _module, tools = [c.strip() for c in line.strip().strip("|").split("|")]
        listed |= {t.strip() for t in tools.split(",") if t.strip()}
    return listed


def test_architecture_tool_table_matches_the_registry(fresh_mp):
    registered = {t.name for t in fresh_mp["mcp"]._tool_manager.list_tools()}
    listed = _architecture_tool_table()

    assert registered == listed, (
        "Update the MCP tools table in docs/ARCHITECTURE.md: "
        f"missing={sorted(registered - listed)} "
        f"not_registered={sorted(listed - registered)}"
    )


def test_readme_matches_release_metadata():
    from scripts.update_readme import updated_readme

    assert (ROOT / "README.md").read_text() == updated_readme(ROOT), (
        "Run python scripts/update_readme.py after editing the release notes"
    )


def test_release_refresh_only_changes_the_current_summary(tmp_path):
    from scripts.update_readme import updated_readme

    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.1.0"\n')
    (tmp_path / "CHANGELOG.md").write_text(
        "## [Unreleased]\n- Unrelated.\n\n## v1.1.0 — 2026-01-01\n### Added\n"
        "- New feature for\n  two clients.\n- Other details.\n"
    )
    readme = tmp_path / "README.md"
    readme.write_text("Title\n**[New in 1.0.0](old)** · Old.\nEnd\n")
    result = updated_readme(tmp_path)
    assert result.splitlines() == [
        "Title",
        "**[New in 1.1.0](https://github.com/po4erk91/thread-keeper/releases/tag/v1.1.0)** · New feature for two clients.",
        "End",
    ]
    readme.write_text(result.replace("two clients", "three clients"))
    assert updated_readme(tmp_path) == result
    readme.write_text(result)
    assert updated_readme(tmp_path) == result


def test_readme_guide_links_work_outside_the_repository():
    readme = ROOT / "README.md"
    prefix = "https://github.com/po4erk91/thread-keeper/blob/main/"
    images = "https://raw.githubusercontent.com/po4erk91/thread-keeper/main/"
    for url in re.findall(r"\]\(([^)]+)\)", readme.read_text()):
        assert url.startswith(("https://", "#")), url
        if not url.startswith((prefix, images, "#")):
            continue
        path, _, fragment = url.removeprefix(prefix).removeprefix(images).partition("#")
        target = ROOT / path if path else readme
        assert target.is_file(), url
        if fragment:
            headings = re.findall(r"^#+ (.+)$", target.read_text(), re.MULTILINE)
            assert fragment in {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}, url


def test_guide_matches_schedules_and_default_intervals():
    from threadkeeper.agent_status import _LOOP_DEFS
    from threadkeeper.config import Settings

    guide = (ROOT / "docs/BACKGROUND.md").read_text()
    rows = re.findall(r"^\| ([^|]+) \| ([\d.]+) \| `THREADKEEPER_(\w+)` \|$", guide, re.MULTILINE)
    assert sorted(rows) == sorted(
        (loop["name"], f'{Settings.model_fields[loop["interval"].lower()].default:g}', loop["interval"])
        for loop in _LOOP_DEFS
    )


def test_guides_match_client_capabilities_and_tool_profiles():
    from threadkeeper.adapters import ADAPTERS
    from threadkeeper.tool_profiles import PROFILE_NAMES

    clients = (ROOT / "docs/CLIENTS.md").read_text()
    rows = re.findall(r"^\| `([\w-]+)` \| [^|]+ \| [^|]+ \| (Yes|No) \| (Yes|No) \|$", clients, re.MULTILINE)
    assert sorted(rows) == sorted(
        (a.name, "Yes" if a.supports_spawn() else "No", "Yes" if a.hooks_supported() else "No")
        for a in ADAPTERS
    )
    config = (ROOT / "docs/CONFIGURATION.md").read_text()
    assert set(re.findall(r"^\| `([a-z-]+)` \|", config, re.MULTILINE)) == PROFILE_NAMES
