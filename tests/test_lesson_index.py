"""The lesson index lists the lessons in use and follows every lesson write."""
from __future__ import annotations

import sys
import time


def _lessons(tmp_path, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_LESSONS", str(tmp_path / "lessons.md"))
    monkeypatch.setenv("THREADKEEPER_DB", str(tmp_path / "db.sqlite"))
    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]
    from threadkeeper import lessons

    return lessons


def test_index_lists_every_title_sorted_after_appends(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)

    lessons.append_lesson(title="zebra crossing rule", body="Stop.")
    lessons.append_lesson(title="apple before banana", body="Order.")

    index = (tmp_path / "lesson-index.md").read_text()
    assert index.startswith("# thread-keeper lessons (2)")
    assert index.endswith("apple-before-banana\nzebra-crossing-rule\n")


def test_index_drops_removed_lessons(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    lessons.append_lesson(title="keep me", body="Keep.")
    lessons.append_lesson(title="drop me", body="Drop.")

    assert lessons.remove_lesson("drop-me")

    index = (tmp_path / "lesson-index.md").read_text()
    assert "keep-me" in index
    assert "drop-me" not in index


def test_refresh_leaves_a_current_index_alone(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    lessons.append_lesson(title="only rule", body="Body.")

    assert lessons.refresh_lesson_index() is False


def test_refresh_repairs_an_index_that_no_longer_matches(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    lessons.append_lesson(title="only rule", body="Body.")
    index = tmp_path / "lesson-index.md"
    index.write_text("out of date\n")

    assert lessons.refresh_lesson_index() is True
    assert index.read_text().endswith("only-rule\n")


def test_refresh_without_lessons_writes_nothing(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)

    assert lessons.refresh_lesson_index() is False
    assert not (tmp_path / "lesson-index.md").exists()


def test_managed_instructions_import_the_index():
    from threadkeeper.instructions import MANAGED_INSTRUCTIONS_BLOCK

    assert "@~/.threadkeeper/lesson-index.md" in MANAGED_INSTRUCTIONS_BLOCK


def test_setup_writes_the_index_and_reports_it(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    lessons.append_lesson(title="first rule", body="Body.")
    (tmp_path / "lesson-index.md").unlink()
    from threadkeeper import _setup

    assert _setup.install_lesson_index(dry_run=True) == "lesson index: would refresh"
    assert not (tmp_path / "lesson-index.md").exists()
    assert _setup.install_lesson_index(dry_run=False) == "lesson index: written"
    assert _setup.install_lesson_index(dry_run=False) == "lesson index: current"


_DAY = 86400
_NOW = 1_800_000_000


def _lesson(slug: str, written_days_ago: int) -> dict:
    return {"slug": slug, "ts": _NOW - written_days_ago * _DAY}


def _opened(days_ago: int, **extra) -> dict:
    return {"last_used_at": _NOW - days_ago * _DAY, **extra}


def _listed(lessons, items, usage, idle_days=60) -> list[str]:
    listed = lessons.listed_lessons(items, usage, now=_NOW, idle_days=idle_days)
    return [item["slug"] for item in listed]


def test_index_drops_an_old_lesson_nobody_opened_within_the_window(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    items = [_lesson("in-use", 200), _lesson("idle", 200), _lesson("never-opened", 200)]
    usage = {"in-use": _opened(5), "idle": _opened(90)}

    assert _listed(lessons, items, usage) == ["in-use"]


def test_new_lesson_is_listed_before_anyone_opens_it(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    items = [_lesson("written-last-week", 7), _lesson("written-last-year", 365)]
    usage = {"some-other-lesson": _opened(90)}

    assert _listed(lessons, items, usage) == ["written-last-week"]


def test_pinned_lesson_stays_listed_without_opens(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    items = [_lesson("pinned-rule", 365)]
    usage = {"pinned-rule": {"pinned": 1}, "some-other-lesson": _opened(90)}

    assert _listed(lessons, items, usage) == ["pinned-rule"]


def test_every_lesson_is_listed_until_recorded_opens_span_the_window(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    items = [_lesson("old-and-unopened", 365), _lesson("opened", 365)]

    assert _listed(lessons, items, {}) == ["old-and-unopened", "opened"]
    assert _listed(lessons, items, {"opened": _opened(10)}) == ["old-and-unopened", "opened"]


def test_zero_idle_days_lists_every_lesson(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    items = [_lesson("idle", 365)]
    usage = {"idle": _opened(300)}

    assert _listed(lessons, items, usage, idle_days=0) == ["idle"]


def test_header_says_how_many_lessons_the_list_leaves_out(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)

    text = lessons.render_lesson_index(["in-use"], total=3, idle_days=60)

    assert text.startswith("# thread-keeper lessons (1 of 3)")
    assert "opened in the last 60\ndays" in text
    assert "The other 2 are stored too" in text
    assert "lesson_list(query=...)" in text
    assert text.endswith("\n\nin-use\n")


def _record_open(lessons, slug: str, days_ago: int) -> None:
    from threadkeeper.db import get_db

    conn = get_db()
    item = next(it for it in lessons.iter_lessons() if it["slug"] == slug)
    lessons.ensure_lesson_usage(conn, item)
    conn.execute(
        "UPDATE lesson_usage SET last_used_at=? WHERE slug=?",
        (int(time.time()) - days_ago * _DAY, slug),
    )
    conn.commit()
    conn.close()


def _age_lessons_file(path, days: int) -> None:
    written_at = int(time.time()) - days * _DAY
    text = path.read_text()
    for stamp in {part.split()[0] for part in text.split(" ts=")[1:]}:
        text = text.replace(f" ts={stamp} ", f" ts={written_at} ")
    path.write_text(text)


def test_opening_an_unlisted_lesson_puts_it_back_in_the_index(tmp_path, monkeypatch):
    lessons = _lessons(tmp_path, monkeypatch)
    for title in ("in use", "idle rule", "long idle rule"):
        lessons.append_lesson(title=title, body="Body.")
    _age_lessons_file(tmp_path / "lessons.md", days=200)
    _record_open(lessons, "in-use", days_ago=1)
    _record_open(lessons, "idle-rule", days_ago=90)
    _record_open(lessons, "long-idle-rule", days_ago=120)
    index = tmp_path / "lesson-index.md"

    assert lessons.refresh_lesson_index() is True
    assert index.read_text().startswith("# thread-keeper lessons (1 of 3)")
    assert index.read_text().endswith("\n\nin-use\n")

    _record_open(lessons, "idle-rule", days_ago=0)
    lessons.relist_opened_lesson("idle-rule")

    assert index.read_text().startswith("# thread-keeper lessons (2 of 3)")
    assert index.read_text().endswith("\n\nidle-rule\nin-use\n")
