from __future__ import annotations

import os

import pytest

from threadkeeper import task_spool


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership/mode test")
def test_ensure_task_spool_dir_creates_owner_only(tmp_path):
    path = tmp_path / "tasks"

    task_spool.ensure_task_spool_dir(path)

    assert path.is_dir()
    assert path.stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlink test")
def test_ensure_task_spool_dir_refuses_symlink(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "tasks"
    link.symlink_to(real, target_is_directory=True)

    with pytest.raises(PermissionError, match="symlink"):
        task_spool.ensure_task_spool_dir(link)


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership test")
def test_ensure_task_spool_dir_refuses_foreign_owned(monkeypatch, tmp_path):
    path = tmp_path / "tasks"
    path.mkdir()
    owner_uid = path.stat().st_uid
    monkeypatch.setattr(task_spool.os, "getuid", lambda: owner_uid + 1)

    with pytest.raises(PermissionError, match="not owned"):
        task_spool.ensure_task_spool_dir(path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX no-follow test")
def test_write_spool_text_refuses_planted_symlink(tmp_path):
    spool = task_spool.ensure_task_spool_dir(tmp_path / "tasks")
    target = tmp_path / "target.txt"
    target.write_text("keep\n", encoding="utf-8")
    planted = spool / "dialog-tail.command"
    planted.symlink_to(target)

    with pytest.raises(OSError):
        task_spool.write_spool_text(planted, "secret\n")

    assert target.read_text(encoding="utf-8") == "keep\n"


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership test")
def test_write_spool_text_validates_before_truncate(monkeypatch, tmp_path):
    spool = task_spool.ensure_task_spool_dir(tmp_path / "tasks")
    path = spool / "dialog-tail.command"
    path.write_text("keep\n", encoding="utf-8")
    owner_uid = path.stat().st_uid
    monkeypatch.setattr(task_spool.os, "getuid", lambda: owner_uid + 1)

    with pytest.raises(PermissionError, match="not owned"):
        task_spool.write_spool_text(path, "secret\n")

    assert path.read_text(encoding="utf-8") == "keep\n"


def test_read_log_suffix_stops_at_snapshot_during_append(tmp_path):
    path = tmp_path / "growing.log"
    path.write_text("start ☃ end", encoding="utf-8")

    class AppendingReader:
        def __init__(self, source):
            self.source = source

        def seek(self, *args):
            return self.source.seek(*args)

        def read(self, size=-1):
            assert size >= 0
            with path.open("ab") as writer:
                writer.write(b" later")
            return self.source.read(size)

    with path.open("rb") as source:
        text, truncated = task_spool.read_log_suffix(AppendingReader(source), 7)
    assert text == "☃ end"
    assert truncated
    assert path.read_text() == "start ☃ end later"


def test_read_log_suffix_handles_empty_and_utf8_boundary(tmp_path):
    path = tmp_path / "log"
    path.write_bytes(b"")
    with path.open("rb") as source:
        assert task_spool.read_log_suffix(source, 5) == ("", False)
    path.write_text("x😀end", encoding="utf-8")
    with path.open("rb") as source:
        assert task_spool.read_log_suffix(source, 5) == ("end", True)
