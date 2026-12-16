"""Refresh the release line shown on GitHub and PyPI."""

import argparse
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]
RELEASES = "https://github.com/po4erk91/thread-keeper/releases/tag"
RELEASE_LINE = re.compile(r"^\*\*\[New in .*$", re.MULTILINE)


def release_summary(changelog: str, version: str) -> str:
    sections = re.split(r"^## ", changelog, flags=re.MULTILINE)
    for section in sections:
        if not section.startswith(f"v{version} "):
            continue
        bullet = re.search(r"^- (\S.*(?:\n  \S.*)*)", section, re.MULTILINE)
        if bullet:
            return " ".join(line.strip() for line in bullet[1].splitlines())
    raise ValueError(f"Add a first bullet under ## v{version} in CHANGELOG.md")


def updated_readme(root: Path) -> str:
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    summary = release_summary((root / "CHANGELOG.md").read_text(encoding="utf-8"), version)
    line = f"**[New in {version}]({RELEASES}/v{version})** · {summary}"
    current = (root / "README.md").read_text(encoding="utf-8")
    updated, count = RELEASE_LINE.subn(lambda _: line, current)
    if count != 1:
        raise ValueError("README.md needs exactly one **[New in …] release line")
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the release line is stale")
    args = parser.parse_args()
    path = ROOT / "README.md"
    updated = updated_readme(ROOT)
    if updated == path.read_text(encoding="utf-8"):
        return
    if args.check:
        parser.error("README.md is stale. Run python scripts/update_readme.py")
    path.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    main()
