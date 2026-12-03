"""Safety wrapper for daemon-authored public GitHub bodies.

The evolve reviewer/applier children may run `gh issue create` / `gh pr create`
from a bypassPermissions shell. This module is used in two ways:

- as a PATH-prepended `gh` wrapper installed by spawn() for privileged evolve
  children, so the text of public issues, PRs, comments and API calls is
  scrubbed before the real gh sees it;
- as a small CLI for explicitly sanitizing a body file.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from .github_budget import (
    GITHUB_RATE_COOLDOWN_EXIT,
    github_budget_preflight,
    record_gh_result,
)


class GithubBodySafetyError(ValueError):
    """Raised when a public GitHub body still contains unsafe content."""


_HOME_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+"
    r"(?:/[^\s`\"'<>)]*)?"
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ),
    (
        "openai_key",
        re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9][A-Za-z0-9_-]{18,}\b"),
    ),
    (
        "anthropic_key",
        re.compile(r"\bsk-ant-[A-Za-z0-9_-]{18,}\b"),
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{18,}\b"),
    ),
    (
        "aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    (
        "generic_secret_assignment",
        re.compile(
            r"(?i)\b(api[_-]?key|secret|token|password|passwd|pwd|authorization)"
            r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+=:@-]{8,}"
        ),
    ),
    (
        "bearer_token",
        re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_./+=:@-]{16,}\b"),
    ),
)


def _secret_pattern_names(text: str) -> list[str]:
    return [name for name, pat in _SECRET_PATTERNS if pat.search(text)]


def sanitize_presentation_text(value: str | None) -> str:
    """Redact private paths and credential-shaped values for UI summaries."""
    text = str(value or "")
    text = _HOME_PATH_RE.sub("[REDACTED_HOME_PATH]", text)
    for _name, pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED_SECRET]", text)
    return text


def sanitize_public_github_body(body: str) -> str:
    """Redact local home paths and common token shapes from a public body.

    The returned text is re-scanned; if any known secret shape survives, the
    caller gets a hard failure instead of an unsafe body.
    """
    text = sanitize_presentation_text(body)
    remaining = _secret_pattern_names(text)
    if remaining:
        raise GithubBodySafetyError(
            "unsafe GitHub body after redaction: " + ",".join(remaining)
        )
    if _HOME_PATH_RE.search(text):
        raise GithubBodySafetyError(
            "unsafe GitHub body after redaction: home_path"
        )
    return text


# Subcommands that publish caller-written text on GitHub.
_TEXT_PUBLISHING_VERBS = {
    "issue": frozenset({"create", "comment", "edit", "close"}),
    "pr": frozenset({"create", "comment", "edit", "review", "close", "merge"}),
}
_BODY_FILE_FLAGS = ("--body-file", "-F")
_API_FILE_FLAGS = ("--input",)
_STDIN = "-"


def _text_file_flags(args: Sequence[str]) -> tuple[str, ...] | None:
    """File-valued text flags of a command that publishes text, else None.

    Flags may sit between a group and its verb (`gh issue -R o/r create`), so
    the verb is looked for among all later arguments.
    """
    if not args:
        return None
    if args[0] == "api":
        return _API_FILE_FLAGS
    verbs = _TEXT_PUBLISHING_VERBS.get(args[0], frozenset())
    if verbs.intersection(args[1:]):
        return _BODY_FILE_FLAGS
    return None


def _remove_files(paths: Sequence[Path]) -> None:
    for path in paths:
        try:
            path.unlink()
        except OSError:
            pass


def _sanitized_copy(source: str, cleanup: list[Path]) -> str:
    """Scrub a text file, or stdin, into an owner-only copy and return its path."""
    raw = (
        sys.stdin.read() if source == _STDIN
        else Path(source).read_text(encoding="utf-8", errors="replace")
    )
    safe = sanitize_public_github_body(raw)
    fd, copy_name = tempfile.mkstemp(prefix="threadkeeper-gh-body-", suffix=".md")
    cleanup.append(Path(copy_name))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(safe)
    return copy_name


def _sanitize_arg(
    out: list[str], index: int, file_flags: tuple[str, ...], cleanup: list[Path],
) -> int:
    """Scrub the argument at `index` in place; return the next index to visit."""
    arg = out[index]
    flag, has_inline_value, inline_value = arg.partition("=")
    if arg in file_flags and index + 1 < len(out):
        out[index + 1] = _sanitized_copy(out[index + 1], cleanup)
        return index + 2
    if has_inline_value and flag in file_flags:
        out[index] = f"{flag}={_sanitized_copy(inline_value, cleanup)}"
        return index + 1
    out[index] = sanitize_public_github_body(arg)
    return index + 1


def sanitize_gh_body_args(args: Sequence[str]) -> tuple[list[str], list[Path]]:
    """Return argv with everything a command publishes scrubbed.

    Covers `gh issue` / `gh pr` create, comment, edit, review, close and merge,
    plus `gh api`. Every argument is scrubbed, so titles, comments and API
    fields are covered along with bodies; a body file or piped body is
    replaced by a scrubbed copy. Other gh commands pass through unchanged.
    Returned temp files must be unlinked by the caller after the real gh exits.
    """
    out = list(args)
    file_flags = _text_file_flags(out)
    if file_flags is None:
        return out, []

    cleanup: list[Path] = []
    index = 1
    try:
        while index < len(out):
            index = _sanitize_arg(out, index, file_flags, cleanup)
    except (GithubBodySafetyError, OSError):
        _remove_files(cleanup)
        raise
    return out, cleanup


def _is_safety_wrapper(path: str) -> bool:
    """Whether `path` is one of spawn()'s gh wrapper scripts, not gh itself."""
    try:
        with open(path, "rb") as fh:
            return b"threadkeeper.github_safety" in fh.read(512)
    except OSError:
        return False


def _resolve_real_gh() -> str:
    """The real gh binary, never a safety wrapper.

    A child's MCP server can inherit the wrapper-first PATH without
    THREADKEEPER_REAL_GH (Codex scrubs MCP server environments). Taking the
    first `gh` on PATH then found the wrapper itself, which re-ran itself
    until the caller's timeout, so every issue dedup check failed.
    """
    env = os.environ.get("THREADKEEPER_REAL_GH", "").strip()
    if env and not _is_safety_wrapper(env):
        return env
    wrapper_dir = os.environ.get("THREADKEEPER_GH_WRAPPER_DIR", "").strip()
    for part in os.environ.get("PATH", "").split(os.pathsep):
        if not part or (wrapper_dir and Path(part) == Path(wrapper_dir)):
            continue
        found = shutil.which("gh", path=part)
        if found and not _is_safety_wrapper(found):
            return found
    return ""


def run_wrapped_gh(args: Sequence[str], real_gh: str | None = None) -> int:
    """Run the real gh with issue/PR bodies scrubbed first."""
    gh_bin = real_gh or _resolve_real_gh()
    if not gh_bin:
        print("thread-keeper gh safety: real gh binary not found", file=sys.stderr)
        return 127
    blocked = github_budget_preflight()
    if blocked:
        print(blocked, file=sys.stderr)
        return GITHUB_RATE_COOLDOWN_EXIT
    try:
        safe_args, cleanup = sanitize_gh_body_args(args)
    except (GithubBodySafetyError, OSError) as e:
        print(f"thread-keeper gh safety refused body: {e}", file=sys.stderr)
        return 2
    try:
        proc = subprocess.run(
            [gh_bin, *safe_args],
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.stdout:
            sys.stdout.write(proc.stdout)
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        record_gh_result(
            returncode=int(proc.returncode),
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
        )
        return int(proc.returncode)
    finally:
        _remove_files(cleanup)


def _sanitize_file(input_path: str, output_path: str) -> int:
    raw = Path(input_path).read_text(encoding="utf-8", errors="replace")
    safe = sanitize_public_github_body(raw)
    out = Path(output_path)
    out.write_text(safe, encoding="utf-8")
    try:
        out.chmod(0o600)
    except OSError:
        pass
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if args and args[0] == "--sanitize-file":
        parser = argparse.ArgumentParser()
        parser.add_argument("--sanitize-file", action="store_true")
        parser.add_argument("--input", required=True)
        parser.add_argument("--output", required=True)
        ns = parser.parse_args(args)
        try:
            return _sanitize_file(ns.input, ns.output)
        except (GithubBodySafetyError, OSError) as e:
            print(f"thread-keeper gh safety refused body: {e}", file=sys.stderr)
            return 2
    return run_wrapped_gh(args)


if __name__ == "__main__":  # pragma: no cover - exercised via unit helpers.
    raise SystemExit(main())
