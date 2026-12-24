"""Server side of cross-machine sync: a tiny HTTP endpoint peers pull from and
push to. Symmetric with sync/daemon.py — every instance runs both.

Endpoints (bearer-token auth via THREADKEEPER_SYNC_TOKEN):
  POST /sync/pull  {vv}        -> {vv, changes}   changes the caller is missing
  POST /sync/push  {changes}   -> {applied}       merge the caller's changes

Transport is plain HTTP: the deployment is expected to run over an already-
encrypted private network (WireGuard/OpenVPN/Tailscale or LAN). The shared
token authenticates peers. TLS termination can be added in front (or as a
follow-up) without touching the protocol. OFF by default (no listen address).
"""
from __future__ import annotations

import hmac
import ipaddress
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..config import SYNC_LISTEN, SYNC_TOKEN
from ..db import get_db
from ..helpers import daemon_sleep
from . import lesson_file, protocol
from .capture import is_migrated

logger = logging.getLogger(__name__)
_started = False
# Seconds a peer may stay silent in the middle of a request. Without a limit
# an unauthenticated client can hold a server thread open forever.
_REQUEST_TIMEOUT_S = 30.0
_LESSON_FILE_EVERY_S = 30.0


class _Handler(BaseHTTPRequestHandler):
    timeout = _REQUEST_TIMEOUT_S

    def _authorized(self) -> bool:
        if not SYNC_TOKEN:
            return False  # never serve without a token configured
        # Constant-time compare: no early-out timing leak on the token even on a
        # private network. Bytes, because compare_digest rejects non-ASCII text
        # and a header may carry any byte.
        supplied = self.headers.get("Authorization", "")
        return hmac.compare_digest(
            supplied.encode("utf-8", "surrogateescape"),
            f"Bearer {SYNC_TOKEN}".encode("utf-8"),
        )

    def _content_length(self) -> int | None:
        """The declared body size, or None when it is not a usable number."""
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return None
        return length if length >= 0 else None

    def _read_json_object(self) -> dict | None:
        """The request body as a JSON object, or None when it is not one."""
        length = self._content_length()
        if length is None:
            self.close_connection = True  # the body's end is unknown
            return None
        try:
            body = protocol.loads(self.rfile.read(length).decode() or "{}")
        except (ValueError, TimeoutError):
            return None
        return body if isinstance(body, dict) else None

    def _send_json(self, code: int, obj: dict) -> None:
        data = protocol.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        body = self._read_json_object()
        if body is None:
            self._send_json(400, {"error": "bad_json"})
            return
        conn = get_db()
        try:
            if not is_migrated(conn):
                self._send_json(409, {"error": "not_migrated"})
                return
            if self.path.rstrip("/") == "/sync/pull":
                lesson_file.refresh(conn)
                # One snapshot for both, ended before the reply is written.
                vv, changes = protocol.exchange_snapshot(conn, body.get("vv", {}))
                self._send_json(200, {"vv": vv, "changes": changes})
            elif self.path.rstrip("/") == "/sync/push":
                self._push(conn, body)
            else:
                self._send_json(404, {"error": "not_found"})
        finally:
            conn.close()

    def _push(self, conn, body: dict) -> None:
        try:
            applied = protocol.apply_changes(conn, body.get("changes", []))
        except protocol.SyncBusyError as error:
            # Nothing was applied. Tell the peer to retry on its next tick
            # instead of letting the request hang on the writer lock.
            logger.info("sync push deferred: %s", error)
            self.send_response(503)
            body_bytes = protocol.dumps({"error": "busy"}).encode()
            self.send_header("Content-Type", "application/json")
            self.send_header("Retry-After", "30")
            self.send_header("Content-Length", str(len(body_bytes)))
            self.end_headers()
            self.wfile.write(body_bytes)
            return
        except (protocol.UnknownColumnError, KeyError, TypeError) as error:
            conn.rollback()
            logger.warning("sync push refused: %s: %s", type(error).__name__, error)
            self._send_json(400, {"error": "bad_changes"})
            return
        lesson_file.refresh(conn)
        protocol.rebuild_derived(conn)
        self._send_json(200, {"applied": applied})

    def log_message(self, *a) -> None:  # silence default stderr logging
        pass


def _parse_listen(listen: str) -> tuple[str, int] | None:
    if not listen or ":" not in listen:
        return None
    host, _, port = listen.rpartition(":")
    try:
        return (host or "0.0.0.0", int(port))
    except ValueError:
        return None


def _is_safe_bind_host(host: str) -> bool:
    """A bind host needs no override only if it is loopback or a private/link-
    local address. Wildcard binds (0.0.0.0 / ::) expose every interface — public
    ones included — and a bare hostname can't be proven private, so both require
    the explicit override. The DB replicates full private transcripts."""
    h = (host or "").strip().strip("[]")
    if h in ("", "0.0.0.0", "::", "*"):
        return False
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False  # hostname, not a literal IP — cannot verify it's private
    return ip.is_loopback or ip.is_private or ip.is_link_local


def _verify_search_indexes() -> None:
    from . import index_repair

    try:
        conn = get_db()
        try:
            index_repair.ensure(conn)
        finally:
            conn.close()
    except Exception:
        logger.debug("search index check failed", exc_info=True)


def _watch_lesson_file() -> None:
    """Pick up edits of lessons.md while no peer is asking.

    A node that only listens has no reconcile tick, and an edit noticed hours
    later could no longer be told from the edits made after it.
    """
    while True:
        try:
            conn = get_db()
            try:
                lesson_file.refresh(conn)
            finally:
                conn.close()
        except Exception:
            logger.debug("lesson file check failed", exc_info=True)
        daemon_sleep(_LESSON_FILE_EVERY_S)


def start_server() -> None:
    """Start the sync HTTP server if a listen address + token are configured."""
    global _started
    if _started:
        return
    addr = _parse_listen(SYNC_LISTEN)
    if addr is None or not SYNC_TOKEN:
        return
    from ..config import BACKGROUND_DAEMONS_ALLOWED, SYNC_ALLOW_PUBLIC_BIND
    if not BACKGROUND_DAEMONS_ALLOWED:
        return
    if not _is_safe_bind_host(addr[0]) and not SYNC_ALLOW_PUBLIC_BIND:
        logger.error(
            "sync server refusing to bind %s:%d — not a loopback/private "
            "address. The DB replicates full private transcripts. Bind a "
            "private/VPN address, or set THREADKEEPER_SYNC_ALLOW_PUBLIC_BIND=1 "
            "to override (only behind your own network controls).", *addr,
        )
        return
    httpd = ThreadingHTTPServer(addr, _Handler)
    t = threading.Thread(target=httpd.serve_forever, name="sync_server", daemon=True)
    t.start()
    _started = True
    # A node that only listens has no reconcile loop to run the one-off search
    # index check, and the first push should not have to wait for it.
    threading.Thread(
        target=_verify_search_indexes, name="sync_index_check", daemon=True
    ).start()
    threading.Thread(
        target=_watch_lesson_file, name="sync_lesson_file", daemon=True
    ).start()
    logger.info("sync server listening on %s:%d", *addr)
