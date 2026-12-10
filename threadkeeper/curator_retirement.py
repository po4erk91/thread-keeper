"""Durable retirement of advice replaced by a newer endorsed inventory."""

import sqlite3


def retire_older_reports(conn: sqlite3.Connection) -> None:
    """Retire unapplied reports behind the latest endorsement in this transaction."""
    newest = conn.execute(
        "SELECT pass_id, endorsed_at FROM curator_passes "
        "WHERE endorsed_at IS NOT NULL "
        "ORDER BY endorsed_at DESC, created_at DESC, rowid DESC LIMIT 1"
    ).fetchone()
    if newest is None:
        return
    conn.execute(
        "INSERT OR IGNORE INTO curator_report_retirements "
        "(pass_id, report_name, superseded_by, retired_at) "
        "SELECT b.pass_id, b.report_name, ?, ? FROM curator_batches b "
        "JOIN curator_passes p ON p.pass_id=b.pass_id "
        "WHERE p.endorsed_at IS NOT NULL AND p.pass_id<>? "
        "AND b.state='complete' AND b.apply_state='unapplied'",
        (newest[0], newest[1], newest[0]),
    )


def report_is_retired(conn: sqlite3.Connection, report_name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM curator_report_retirements WHERE report_name=? LIMIT 1",
        (report_name,),
    ).fetchone() is not None
