"""Hosted-only state. Addresses and query counts have separate lifetimes."""

import logging
import re
import sqlite3
import time
from collections import OrderedDict
from datetime import datetime, timezone
from ipaddress import IPv6Address, ip_address
from pathlib import Path
from threading import Lock

LOG = logging.getLogger(__name__)


def canonical_ip(address: str) -> str:
    ip = ip_address(address)
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return str(ip)


def client_ip(environ, trusted_proxy: str | None) -> str:
    """Use only the last hop added by a configured direct reverse proxy."""
    peer = environ["REMOTE_ADDR"]
    if trusted_proxy is None or canonical_ip(peer) != trusted_proxy:
        return peer
    forwarded = environ.get("HTTP_X_FORWARDED_FOR")
    if not forwarded:
        return peer
    address = forwarded.rsplit(",", 1)[-1].strip()
    # A port is unambiguous only for IPv4 or a bracketed IPv6 literal.
    # The limiter validates and canonicalizes the resulting IP.
    parts = re.fullmatch(r"(?:\[([0-9a-fA-F:.]+)\]|([0-9.]+))(?::[0-9]+)?", address)
    return (parts[1] or parts[2]) if parts else address


class RateLimit:
    """A token costs 100 ms of elapsed time. Save at most three."""

    COST = 100_000_000
    CAPACITY = 3 * COST

    def __init__(self, clock=time.monotonic_ns):
        self._clock = clock
        self._lock = Lock()
        self._clients: OrderedDict[str, tuple[int, int]] = OrderedDict()

    def allow(self, address: str) -> bool:
        key = canonical_ip(address)
        with self._lock:
            now = self._clock()
            # An idle bucket that has completely refilled can be forgotten.
            while self._clients:
                last, _ = next(iter(self._clients.values()))
                if now - last < self.CAPACITY:
                    break
                self._clients.popitem(last=False)
            last, balance = self._clients.pop(key, (now, self.CAPACITY))
            balance = min(self.CAPACITY, balance + now - last)
            allowed = balance >= self.COST
            self._clients[key] = (now, balance - self.COST if allowed else balance)
            return allowed


def _utc_date() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class DailyCounts:
    """Create or reopen the counts database in an existing directory."""

    _INCREMENT = """INSERT INTO counts(date, query, count) VALUES (?, ?, 1)
                    ON CONFLICT(date, query) DO UPDATE SET count = count + 1"""

    def __init__(self, path: Path, today=_utc_date):
        self._today = today
        self._lock = Lock()
        # Create privately even with a permissive umask. An existing database
        # stays untouched until SQLite opens it, including during a rollout.
        try:
            path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        self._db = sqlite3.connect(
            path.resolve(strict=True).as_uri() + "?mode=rw",
            uri=True,
            check_same_thread=False,
            timeout=2.0,
            isolation_level=None,
        )
        try:
            if self._db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("Query count storage requires WAL support")
            self._db.execute(
                """CREATE TABLE IF NOT EXISTS counts (
                     date TEXT NOT NULL, query TEXT NOT NULL COLLATE BINARY,
                     count INTEGER NOT NULL, PRIMARY KEY (date, query)
                   ) WITHOUT ROWID"""
            )
            # SQLite can fall back to read-only even with mode=rw. An existing
            # table needs no schema write, so exercise the actual count update.
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute(self._INCREMENT, ("", ""))
            self._db.rollback()
            # Startup may wait for a rollout. Once serving, keep a stuck
            # writer from tying up the HTTP workers for seconds per request.
            self._db.execute("PRAGMA busy_timeout=100")
        except BaseException:
            self._db.close()
            raise

    def record(self, query: str) -> None:
        day = self._today()
        if not self._lock.acquire(timeout=0.1):
            LOG.error("Daily count write failed")
            return
        try:
            self._db.execute(self._INCREMENT, (day, query))
        except sqlite3.Error:
            LOG.error("Daily count write failed")
        finally:
            self._lock.release()

    def close(self) -> None:
        with self._lock:
            self._db.close()
