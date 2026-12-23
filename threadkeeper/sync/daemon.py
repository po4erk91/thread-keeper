"""Client side of cross-machine sync: a symmetric daemon that reconciles with
each configured peer on an interval.

Topology is a decentralized P2P mesh — every instance runs BOTH this client
daemon and the server (sync/server.py) and lists its peers in
THREADKEEPER_SYNC_PEERS. Peer lists may be partial/asymmetric: because merges
are transitive (a row carries its origin's HLC), a connected graph converges.
Adding a machine = add its address on some node; no central hub.

Self-healing: an unreachable peer just fails this tick and is retried next
tick. All OFF by default (interval 0, no peers); dormant until a migrated DB
is configured. Follows the same threading-daemon shape as skill_watcher.py.
"""
from __future__ import annotations

import io
import json
import logging
import threading
import time
import urllib.request

from ..config import SYNC_INTERVAL_S, SYNC_PEERS, SYNC_TIMEOUT_S, SYNC_TOKEN
from ..db import get_db
from ..helpers import daemon_sleep
from . import lesson_file, protocol
from .capture import is_migrated

logger = logging.getLogger(__name__)
_started = False


def peers() -> list[str]:
    return [p.strip().rstrip("/") for p in SYNC_PEERS.split(",") if p.strip()]


def _post(url: str, obj: dict, timeout: float | None = None) -> dict:
    headers = {"Content-Type": "application/json"}
    if SYNC_TOKEN:
        headers["Authorization"] = f"Bearer {SYNC_TOKEN}"
    body = protocol.dumps(obj).encode()
    # A first reconcile can carry hundreds of megabytes. Handed over as one
    # buffer it goes to the socket in a single send, which was seen to fail
    # with ENOBUFS on macOS under memory pressure; a file-like body is sent
    # in small blocks.
    headers["Content-Length"] = str(len(body))
    req = urllib.request.Request(
        url, data=io.BytesIO(body), headers=headers, method="POST")
    with urllib.request.urlopen(  # noqa: S310 (trusted peer)
        req, timeout=SYNC_TIMEOUT_S if timeout is None else timeout
    ) as r:
        return json.loads(r.read().decode() or "{}")


def sync_with_peer(peer: str) -> tuple[int, int]:
    """One bidirectional reconcile with a peer. Returns (pulled, pushed).

    No transaction is open while a request is in flight: the version vector
    and the outgoing changes are each read in one snapshot that ends before
    the network is touched. When the peer already has everything, the exchange
    is two index lookups and one request — nothing is written on either side.
    """
    conn = get_db()
    try:
        if not is_migrated(conn):
            return (0, 0)
        # Before the exchange, whether or not the peer answers: an edit of
        # lessons.md is dated by the file's mtime, so it is picked up soon.
        lesson_file.refresh(conn)
        pull = _post(peer + "/sync/pull", {"vv": protocol.version_vector(conn)})
        pulled = protocol.apply_changes(conn, pull.get("changes", []))
        lesson_file.refresh(conn)
        push = protocol.collect_changes(conn, pull.get("vv", {}))
        if not push:
            return (pulled, 0)
        resp = _post(peer + "/sync/push", {"changes": push})
        return (pulled, int(resp.get("applied", 0)))
    finally:
        conn.close()


def local_maintenance() -> None:
    """One bounded step of vector maintenance on this node.

    Rows merged from a peer arrive without vectors. This runs on every tick
    whatever the exchange did — peer unreachable, push refused, nothing to
    merge — so a node whose only background loop is this one still works its
    queue down. Bounded per call; a no-op costs a few index lookups.
    """
    from .. import vector_maintenance
    from .capture import applying_guard

    conn = get_db()
    try:
        if not is_migrated(conn):
            return
        with applying_guard(conn):
            vector_maintenance.run_tick(conn)
            conn.commit()
    finally:
        conn.close()


# Seconds between repeated warnings about the same peer failing the same way.
_WARN_EVERY_S = 900.0
_peer_failures: dict[str, tuple[str, float]] = {}


def _report(peer: str, error: Exception | None) -> None:
    """Make a stalled sync visible without flooding the log.

    A failure used to be logged at debug level only, so a sync that had not
    worked for days looked exactly like one with nothing to do. The first
    failure of a kind is a warning; the same failure repeats at most every
    `_WARN_EVERY_S`; recovery is logged once.
    """
    now = time.monotonic()
    if error is None:
        if _peer_failures.pop(peer, None) is not None:
            logger.warning("sync with %s works again", peer)
        return
    kind = f"{type(error).__name__}: {error}"
    last = _peer_failures.get(peer)
    if last is None or last[0] != kind or now - last[1] >= _WARN_EVERY_S:
        _peer_failures[peer] = (kind, now)
        logger.warning("sync with %s failed: %s", peer, kind)


def sync_all() -> dict:
    """Reconcile with every configured peer once, then do one step of local
    maintenance. Returns per-peer results."""
    out = {}
    for p in peers():
        try:
            out[p] = sync_with_peer(p)
            _report(p, None)
        except Exception as e:  # unreachable peer / transient error → retry next
            out[p] = f"err:{type(e).__name__}"
            _report(p, e)
    try:
        local_maintenance()
    except Exception:
        logger.debug("local maintenance failed", exc_info=True)
    return out


def _serve_loop() -> None:
    while True:
        try:
            sync_all()
        except Exception:
            logger.debug("sync tick failed", exc_info=True)
        daemon_sleep(SYNC_INTERVAL_S)


def start_sync_daemon() -> None:
    """Start the peer-reconcile loop if configured. Safe to call repeatedly."""
    global _started
    if _started:
        return
    if SYNC_INTERVAL_S <= 0 or not peers():
        return
    from ..config import BACKGROUND_DAEMONS_ALLOWED
    if not BACKGROUND_DAEMONS_ALLOWED:
        return
    t = threading.Thread(target=_serve_loop, name="sync_daemon", daemon=True)
    t.start()
    _started = True
