"""Public GitHub body scrubber used by privileged evolve children."""
from __future__ import annotations

import json


def test_wrapped_gh_redacts_public_body_before_real_gh(tmp_path, monkeypatch):
    from threadkeeper.github_safety import run_wrapped_gh

    capture = tmp_path / "argv.json"
    fake_gh = tmp_path / "gh-real"
    fake_gh.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['CAPTURE']).write_text(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    fake_gh.chmod(0o700)
    monkeypatch.setenv("CAPTURE", str(capture))

    body = (
        "Token ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa and "
        "path /Users/alice/.threadkeeper/db.sqlite"
    )
    rc = run_wrapped_gh(
        ["issue", "create", "--title", "safe", "--body", body],
        real_gh=str(fake_gh),
    )

    assert rc == 0
    argv = json.loads(capture.read_text(encoding="utf-8"))
    safe_body = argv[argv.index("--body") + 1]
    assert "ghp_aaaaaaaa" not in safe_body
    assert "/Users/alice" not in safe_body
    assert "[REDACTED_SECRET]" in safe_body
    assert "[REDACTED_HOME_PATH]" in safe_body


def test_body_file_is_sanitized_before_real_gh(tmp_path, monkeypatch):
    from threadkeeper.github_safety import run_wrapped_gh

    raw = tmp_path / "body.md"
    raw.write_text(
        "OpenAI sk-proj-aaaaaaaaaaaaaaaaaaaaaaaa and /home/bob/private.txt",
        encoding="utf-8",
    )
    capture = tmp_path / "body_seen.txt"
    fake_gh = tmp_path / "gh-real"
    fake_gh.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "p = Path(args[args.index('--body-file') + 1])\n"
        "Path(os.environ['CAPTURE']).write_text(p.read_text())\n",
        encoding="utf-8",
    )
    fake_gh.chmod(0o700)
    monkeypatch.setenv("CAPTURE", str(capture))

    rc = run_wrapped_gh(
        ["pr", "create", "--title", "safe", "--body-file", str(raw)],
        real_gh=str(fake_gh),
    )

    assert rc == 0
    seen = capture.read_text(encoding="utf-8")
    assert "sk-proj-" not in seen
    assert "/home/bob" not in seen
    assert "[REDACTED_SECRET]" in seen
    assert "[REDACTED_HOME_PATH]" in seen


def test_wrapped_gh_honors_shared_budget_cooldown(
    fresh_mp, tmp_path, monkeypatch,
):
    import threadkeeper.github_budget as gb
    from threadkeeper.github_safety import run_wrapped_gh

    monkeypatch.setattr(gb.time, "time", lambda: 1000)
    gb.record_github_response(
        status_code=403,
        headers={"x-ratelimit-remaining": "10"},
        body='{"message":"secondary rate limit"}',
    )

    capture = tmp_path / "called"
    fake_gh = tmp_path / "gh-real"
    fake_gh.write_text(
        "#!/usr/bin/env python3\n"
        "import os\n"
        "from pathlib import Path\n"
        "Path(os.environ['CAPTURE']).write_text('called')\n",
        encoding="utf-8",
    )
    fake_gh.chmod(0o700)
    monkeypatch.setenv("CAPTURE", str(capture))

    rc = run_wrapped_gh(["issue", "view", "38"], real_gh=str(fake_gh))

    assert rc == gb.GITHUB_RATE_COOLDOWN_EXIT
    assert not capture.exists()


def _exe(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o700)
    return path


def test_real_gh_resolution_skips_the_safety_wrapper(tmp_path, monkeypatch):
    """A Codex child's MCP server gets the wrapper-first PATH without the
    wrapper variables. Resolving `gh` must not find the wrapper itself, which
    used to re-run itself until the dedup gate timed out."""
    from threadkeeper import github_safety

    wrapper_dir = tmp_path / "gh-safe-tk_x"
    real_dir = tmp_path / "bin"
    wrapper_dir.mkdir()
    real_dir.mkdir()
    wrapper = _exe(
        wrapper_dir / "gh",
        "#!/bin/sh\nexec python -m threadkeeper.github_safety \"$@\"\n",
    )
    real = _exe(real_dir / "gh", "#!/bin/sh\necho real\n")
    monkeypatch.delenv("THREADKEEPER_GH_WRAPPER_DIR", raising=False)
    monkeypatch.setenv("PATH", f"{wrapper_dir}:{real_dir}")

    monkeypatch.delenv("THREADKEEPER_REAL_GH", raising=False)
    assert github_safety._resolve_real_gh() == str(real)

    monkeypatch.setenv("THREADKEEPER_REAL_GH", str(wrapper))
    assert github_safety._resolve_real_gh() == str(real)

    monkeypatch.setenv("PATH", str(wrapper_dir))
    assert github_safety._resolve_real_gh() == ""



_SECRET_TEXT = "token ghp_" + "a" * 36 + " in /Users/alice/notes"


def _assert_scrubbed(args):
    assert not any("ghp_aaaa" in arg or "/Users/alice" in arg for arg in args), args


def test_text_is_scrubbed_wherever_a_publishing_command_carries_it():
    from threadkeeper.github_safety import sanitize_gh_body_args

    publishing_commands = (
        ["issue", "create", "--title", _SECRET_TEXT, "--body", "ok"],
        ["issue", "create", "-t", _SECRET_TEXT, "-b", _SECRET_TEXT],
        ["issue", "-R", "owner/repo", "create", "--body", _SECRET_TEXT],
        ["issue", "edit", "12", "--body", _SECRET_TEXT],
        ["issue", "close", "12", "--comment", _SECRET_TEXT],
        ["pr", "comment", "12", "--body", _SECRET_TEXT],
        ["pr", "edit", "12", "--body=" + _SECRET_TEXT],
        ["pr", "review", "12", "-c", "-b", _SECRET_TEXT],
        ["pr", "merge", "12", "--subject", _SECRET_TEXT],
        ["api", "repos/owner/repo/issues", "-f", "body=" + _SECRET_TEXT],
    )
    for args in publishing_commands:
        safe, cleanup = sanitize_gh_body_args(args)
        _assert_scrubbed(safe)
        assert cleanup == []
        assert len(safe) == len(args)


def test_short_body_file_flag_is_scrubbed_through_a_private_copy(tmp_path):
    from pathlib import Path
    from threadkeeper.github_safety import sanitize_gh_body_args

    body = tmp_path / "body.md"
    body.write_text(_SECRET_TEXT, encoding="utf-8")

    safe, cleanup = sanitize_gh_body_args(["pr", "create", "-F", str(body)])
    try:
        copy = Path(safe[safe.index("-F") + 1])
        assert copy != body and copy in cleanup
        _assert_scrubbed([copy.read_text(encoding="utf-8")])
        assert copy.stat().st_mode & 0o777 == 0o600
    finally:
        for path in cleanup:
            path.unlink()


def test_body_read_from_stdin_is_scrubbed_through_a_private_copy(monkeypatch):
    import io
    from pathlib import Path
    from threadkeeper.github_safety import sanitize_gh_body_args

    monkeypatch.setattr("sys.stdin", io.StringIO(_SECRET_TEXT))

    safe, cleanup = sanitize_gh_body_args(["issue", "comment", "7", "--body-file", "-"])
    try:
        copy = Path(safe[-1])
        _assert_scrubbed([copy.read_text(encoding="utf-8")])
    finally:
        for path in cleanup:
            path.unlink()


def test_commands_that_publish_no_text_pass_through_unchanged():
    from threadkeeper.github_safety import sanitize_gh_body_args

    read_only_commands = (
        ["issue", "view", "38"],
        ["pr", "list", "--search", _SECRET_TEXT],
        ["repo", "view", "--json", "name"],
        [],
    )
    for args in read_only_commands:
        assert sanitize_gh_body_args(args) == (list(args), [])
