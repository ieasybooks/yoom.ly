"""Hosted-only state. Addresses and query counts have separate lifetimes."""

import logging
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
    """Open only a pre-provisioned database on the persistent host volume."""

    def __init__(self, path: Path, today=_utc_date):
        self._today = today
        self._lock = Lock()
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
            # Require a writable database even when the table already exists.
            with self._db:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    """CREATE TABLE IF NOT EXISTS counts (
                         date TEXT NOT NULL, query TEXT NOT NULL COLLATE BINARY,
                         count INTEGER NOT NULL, PRIMARY KEY (date, query)
                       ) WITHOUT ROWID"""
                )
                self._db.execute("SELECT date, query, count FROM counts LIMIT 0")
        except BaseException:
            self._db.close()
            raise

    def record(self, query: str) -> None:
        day = self._today()
        try:
            # The SQLite timeout also covers another process during a rollout.
            with self._lock:
                self._db.execute(
                    """INSERT INTO counts(date, query, count) VALUES (?, ?, 1)
                       ON CONFLICT(date, query) DO UPDATE SET count = count + 1""",
                    (day, query),
                )
        except sqlite3.Error:
            LOG.error("Daily count write failed")

    def close(self) -> None:
        with self._lock:
            self._db.close()
