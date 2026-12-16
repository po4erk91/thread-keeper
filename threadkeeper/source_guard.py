"""Protect configured shared storage from unmerged source checkouts."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from dotenv import dotenv_values


class SourceCheckoutError(RuntimeError):
    """The active source checkout cannot safely access this database."""


def isolated_db_requested() -> bool:
    return os.environ.get("THREADKEEPER_ISOLATED_DB", "").lower() in ("1", "true")


def _same_file(first: Path, second: Path) -> bool:
    first = first.expanduser().resolve()
    second = second.expanduser().resolve()
    if first == second:
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def _shared_targets(env_file: str) -> list[Path]:
    default_dir = Path.home() / ".threadkeeper"
    targets = [default_dir / "db.sqlite"]
    for path in {default_dir / ".env", Path(env_file).expanduser()}:
        value = dotenv_values(path).get("THREADKEEPER_DB")
        if value:
            targets.append(Path(value))
    return targets


def _verified_merged_checkout(root: Path) -> bool:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(root), *args], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
            check=False,
        )

    try:
        clean = git("status", "--porcelain", "--untracked-files=all")
        if clean.returncode or clean.stdout:
            return False
        return git("merge-base", "--is-ancestor", "HEAD", "refs/remotes/origin/main").returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def guard_shared_database(
    db_path: Path, package_file: str, env_file: str | None = None,
) -> None:
    """Refuse shared storage unless a source checkout is clean and merged.

    Wheels do not have checkout metadata and retain their normal behavior.
    A separate DB selected with THREADKEEPER_DB is suitable for development.
    """
    root = Path(package_file).resolve().parent.parent
    db_path = Path(db_path)
    if root == (db_path.parent / "evolve-repo").resolve():
        raise SourceCheckoutError(
            "managed evolve checkout cannot open the live ThreadKeeper DB; "
            "set THREADKEEPER_DB to an isolated disposable database and "
            "THREADKEEPER_ISOLATED_DB=1"
        )
    has_git = (root / ".git").exists()
    if not has_git and not (root / "pyproject.toml").is_file():
        return
    env_file = env_file or os.environ.get(
        "THREADKEEPER_ENV_FILE", str(Path.home() / ".threadkeeper" / ".env")
    )
    try:
        shared = any(_same_file(db_path, target) for target in _shared_targets(env_file))
    except (OSError, RuntimeError):
        raise SourceCheckoutError("cannot verify shared database paths; use an isolated disposable database") from None
    if isolated_db_requested() and not shared:
        return
    if has_git and _verified_merged_checkout(root):
        return
    raise SourceCheckoutError(
        "unmerged or modified ThreadKeeper checkout cannot open the shared database; "
        "set THREADKEEPER_DB to an isolated disposable database and "
        "THREADKEEPER_ISOLATED_DB=1, or use the "
        "configured ThreadKeeper MCP server"
    )
