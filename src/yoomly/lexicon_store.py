"""Lexicon storage backends used by the transliteration engine.

The committed JSONL file remains the canonical lexicon.  The in-memory store
loads it directly, while the SQLite store opens a derived, read-only index.
Both expose the same ordered ``lookup`` operation so retrieval semantics stay
independent of the storage format.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from threading import Lock
from typing import Any, Protocol, TextIO

from .bundle import ENGINE_SCHEMA_VERSION, ModelBundleError

SQLITE_LEXICON_SCHEMA_VERSION = 1
LEXICON_FIELDS = ("w", "freq", "n_rec", "n_top1", "n_t0", "name_share")


class LexiconEntry(Protocol):
    """The field access shared by dict records and ``sqlite3.Row`` records."""

    def __getitem__(self, key: str) -> Any: ...


def lexicon_prior(entry: Mapping[str, Any]) -> float:
    """Return the exact prior used to order reverse-index buckets."""

    return (
        math.log1p(entry["freq"])
        + 1.2 * math.log1p(entry["n_top1"])
        + 1.8 * (entry["n_t0"] > 0)
        - entry["name_share"]
    )


class MemoryLexiconStore:
    """The original JSONL-backed, fully materialized reverse index."""

    backend_name = "memory"

    def __init__(
        self,
        lexicon: TextIO,
        key_fn: Callable[[str], Iterable[str]],
    ) -> None:
        self.words: list[dict[str, Any]] = []
        self.index: dict[str, list[int]] = defaultdict(list)
        for line in lexicon:
            entry = json.loads(line)
            word_id = len(self.words)
            entry["prior"] = lexicon_prior(entry)
            self.words.append(entry)
            for key in key_fn(entry["w"]):
                self.index[key].append(word_id)
        for word_ids in self.index.values():
            word_ids.sort(
                key=lambda item: (
                    -self.words[item]["prior"],
                    self.words[item]["w"],
                )
            )

    @property
    def word_count(self) -> int:
        return len(self.words)

    @property
    def key_count(self) -> int:
        return len(self.index)

    def lookup(
        self,
        key: str,
        limit: int | None = None,
    ) -> Iterable[tuple[int, LexiconEntry]]:
        if limit is not None and limit < 0:
            raise ValueError("lexicon lookup limit must be non-negative")
        word_ids = self.index.get(key, ())
        if limit is not None:
            word_ids = word_ids[:limit]
        return ((word_id, self.words[word_id]) for word_id in word_ids)

    def close(self) -> None:
        """Match the persistent-store lifecycle API; memory owns no handles."""

        pass


class SQLiteLexiconStore:
    """A compact, read-only reverse index derived from the canonical JSONL."""

    backend_name = "sqlite"
    _ALL = """
        SELECT w.id, w.w, w.freq, w.n_rec, w.n_top1, w.n_t0, w.name_share
        FROM key_words AS k
        JOIN words AS w ON w.id = k.word_id
        WHERE k.key = ?
        ORDER BY k.ordinal
    """
    _LIMITED = _ALL + " LIMIT ?"

    def __init__(
        self,
        path: str | Path,
        *,
        expected_source_sha256: str | None = None,
    ) -> None:
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_file():
            raise ModelBundleError(f"SQLite lexicon not found: {self.path}")

        uri = self.path.as_uri() + "?mode=ro&immutable=1"
        try:
            self._connection = sqlite3.connect(
                uri,
                uri=True,
                check_same_thread=False,
            )
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA query_only = ON")
            version = self._connection.execute("PRAGMA user_version").fetchone()[0]
            if version != SQLITE_LEXICON_SCHEMA_VERSION:
                raise ModelBundleError(
                    "unsupported SQLite lexicon schema: "
                    f"{version}; expected {SQLITE_LEXICON_SCHEMA_VERSION}"
                )
            metadata = dict(self._connection.execute("SELECT key, value FROM metadata"))
            self._word_count = int(metadata["word_count"])
            self._key_count = int(metadata["key_count"])
            self._membership_count = int(metadata["membership_count"])
            self.source_sha256 = metadata["source_sha256"]
            engine_schema = int(metadata["engine_schema"])
            if engine_schema != ENGINE_SCHEMA_VERSION:
                raise ModelBundleError(
                    "incompatible SQLite lexicon engine schema: "
                    f"{engine_schema}; expected {ENGINE_SCHEMA_VERSION}"
                )
            actual_counts = self._connection.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM words),
                    (SELECT COUNT(*) FROM key_words),
                    (SELECT COUNT(*) FROM (
                        SELECT key FROM key_words GROUP BY key
                    ))
                """
            ).fetchone()
            expected_counts = (
                self._word_count,
                self._membership_count,
                self._key_count,
            )
            if tuple(actual_counts) != expected_counts:
                raise ModelBundleError(
                    "SQLite lexicon row counts do not match its metadata"
                )
            # Compile the runtime query while opening so a malformed database
            # fails at startup instead of on the first user request.
            self._connection.execute(self._LIMITED, ("", 0)).fetchall()
        except ModelBundleError:
            connection = getattr(self, "_connection", None)
            if connection is not None:
                connection.close()
            raise
        except (KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            connection = getattr(self, "_connection", None)
            if connection is not None:
                connection.close()
            raise ModelBundleError(
                f"invalid SQLite lexicon {self.path}: {exc}"
            ) from exc

        if (
            expected_source_sha256 is not None
            and self.source_sha256 != expected_source_sha256
        ):
            self._connection.close()
            raise ModelBundleError(
                "SQLite lexicon was built from a different canonical lexicon: "
                f"expected {expected_source_sha256}, found {self.source_sha256}"
            )
        self._lock = Lock()
        self._closed = False

    @property
    def word_count(self) -> int:
        return self._word_count

    @property
    def key_count(self) -> int:
        return self._key_count

    def lookup(
        self,
        key: str,
        limit: int | None = None,
    ) -> Iterable[tuple[int, LexiconEntry]]:
        if limit is not None and limit < 0:
            raise ValueError("lexicon lookup limit must be non-negative")
        with self._lock:
            if limit is None:
                rows = self._connection.execute(self._ALL, (key,)).fetchall()
            else:
                rows = self._connection.execute(
                    self._LIMITED,
                    (key, limit),
                ).fetchall()
        return ((row["id"], row) for row in rows)

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True
