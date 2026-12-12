"""Small, safe PostgreSQL connection re-use for the web app.

Why: opening a new PostgreSQL connection costs a TCP + TLS + login round trip (often 100-400 ms to a
hosted database) and the app used to do that on EVERY request. This keeps a few idle connections per
worker process and hands them out again. Anything unexpected (closed socket, failed check, a forked
child process) simply falls back to opening a fresh connection, so the worst case equals the old behaviour.

Not a hard limit on concurrency: only idle connections are kept (at most `maxidle`); gunicorn's thread
count is what bounds the number of connections in use at once.
"""
import os
import threading
import time
import logging

_log = logging.getLogger("greenfield.dbpool")


class PgPool:
    def __init__(self, dsn, connect, maxidle=4, max_age=240, check_after=15):
        self._dsn = dsn
        self._connect = connect
        self._maxidle = maxidle
        self._max_age = max_age          # drop connections idle longer than this (servers close idle sockets)
        self._check_after = check_after  # verify with SELECT 1 if idle longer than this
        self._idle = []                  # [(conn, last_used)]
        self._lock = threading.Lock()
        self._pid = os.getpid()

    # ── helpers ──
    @staticmethod
    def _discard(conn):
        try:
            conn.close()
        except Exception:
            _log.debug("ignored error", exc_info=True)

    def _fork_check(self):
        # A child created by fork() must never share the parent's sockets: forget them (do not close them).
        if os.getpid() != self._pid:
            with self._lock:
                self._idle = []
                self._pid = os.getpid()

    @staticmethod
    def _is_closed(conn):
        try:
            return bool(conn.closed)
        except Exception:
            return True

    # ── public API ──
    def get(self):
        self._fork_check()
        while True:
            with self._lock:
                item = self._idle.pop() if self._idle else None
            if item is None:
                break
            conn, last = item
            age = time.monotonic() - last
            if self._is_closed(conn) or age > self._max_age:
                self._discard(conn)
                continue
            if age > self._check_after:
                try:
                    cur = conn.cursor()
                    cur.execute("SELECT 1")
                    cur.close()
                    conn.rollback()
                except Exception:
                    self._discard(conn)
                    continue
            return conn
        return self._connect(self._dsn)

    def put(self, conn):
        """Give a connection back. Always leaves it with no open transaction; bad ones are closed instead."""
        self._fork_check()
        try:
            if self._is_closed(conn):
                return
            conn.rollback()
            with self._lock:
                if len(self._idle) < self._maxidle:
                    self._idle.append((conn, time.monotonic()))
                    return
        except Exception:
            _log.debug("ignored error", exc_info=True)
        self._discard(conn)

    def idle_count(self):
        with self._lock:
            return len(self._idle)


def enabled():
    return os.environ.get("DB_POOL", "1").strip().lower() not in ("0", "false", "off", "no")
