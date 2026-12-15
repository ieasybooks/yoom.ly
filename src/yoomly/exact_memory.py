"""Compact, read-only storage for exact-query teacher observations.

This module deliberately owns no runtime-engine integration.  It stores only
the evidence attached to an exact normalized Latin query, leaving any policy
for using that evidence to a separately evaluated caller.

Repeated observations are summarized without inventing a merged ranking.  A
deterministic representative observation supplies the returned candidate
order, ranks, and tiers; ``support_count`` merely reports how many observations
contained each returned word.  Callers can detect incompatible teacher tops
through ``conflict_count``.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

from .normalization import NORMALIZATION_VERSION, normalize_latin_query

TEACHER_TIERS = frozenset({"0", "1", "2"})


EXACT_MEMORY_SCHEMA_VERSION = 1
EXACT_MEMORY_CANDIDATE_LIMIT = 10

_HARAKAT = re.compile(r"[ً-ْٰ]")
_METADATA_KEYS = frozenset(
    {
        "build_metadata",
        "candidate_count",
        "candidate_limit",
        "conflict_count",
        "normalization_version",
        "observation_count",
        "query_count",
        "schema_version",
    }
)


class ExactMemoryError(ValueError):
    """The exact-query memory is malformed or incompatible."""


@dataclass(frozen=True)
class ExactMemoryCandidate:
    """One candidate from the representative source observation."""

    word: str
    source_rank: int
    tier: str | None
    support_count: int


@dataclass(frozen=True)
class ExactMemoryHit:
    """All persisted evidence returned for one exact normalized query."""

    query: str
    observation_count: int
    conflict_count: int
    candidates: tuple[ExactMemoryCandidate, ...]


def _canonical_json(value: Any, *, label: str) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be canonical JSON data: {exc}") from exc


def _bare_surface(value: str) -> str:
    return _HARAKAT.sub("", value)


def _readonly_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        path.as_uri() + "?mode=ro&immutable=1",
        uri=True,
        check_same_thread=False,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _parse_stored_count(value: str, *, label: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ExactMemoryError(
            f"exact-memory metadata contains invalid {label}"
        ) from exc
    if parsed < 0 or str(parsed) != value:
        raise ExactMemoryError(f"exact-memory metadata contains invalid {label}")
    return parsed


def _parse_build_metadata(value: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ExactMemoryError("invalid build metadata in exact memory") from exc
    if not isinstance(parsed, dict):
        raise ExactMemoryError("invalid build metadata in exact memory")
    if _canonical_json(parsed, label="build metadata") != value:
        raise ExactMemoryError("non-canonical build metadata in exact memory")
    return parsed


class ExactMemoryStore:
    """Validated read-only access to exact normalized query evidence.

    ``validate_contents`` may be disabled only by a caller that has already
    authenticated the complete database bytes against a trusted SHA-256.  The
    lightweight path still validates SQLite/schema metadata and prepares the
    lookup statements, while avoiding a redundant scan of every stored row at
    each production-process start.
    """

    _LOOKUP = """
        SELECT id, query, observation_count, conflict_count
        FROM queries
        WHERE query = ?
    """
    _CANDIDATES = """
        SELECT ordinal, word, source_rank, tier, support_count
        FROM candidates
        WHERE query_id = ?
        ORDER BY ordinal
    """

    def __init__(
        self,
        path: str | Path,
        *,
        validate_contents: bool = True,
    ) -> None:
        if not isinstance(validate_contents, bool):
            raise TypeError("validate_contents must be a boolean")
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_file():
            raise ExactMemoryError(f"exact-memory database not found: {self.path}")

        self._connection: sqlite3.Connection | None = None
        try:
            self._connection = _readonly_connection(self.path)
            version = self._connection.execute("PRAGMA user_version").fetchone()[0]
            if version != EXACT_MEMORY_SCHEMA_VERSION:
                raise ExactMemoryError(
                    "unsupported exact-memory schema: "
                    f"{version}; expected {EXACT_MEMORY_SCHEMA_VERSION}"
                )

            metadata = dict(self._connection.execute("SELECT key, value FROM metadata"))
            if set(metadata) != _METADATA_KEYS:
                raise ExactMemoryError(
                    "exact-memory metadata keys do not match its schema"
                )
            if metadata["schema_version"] != str(EXACT_MEMORY_SCHEMA_VERSION):
                raise ExactMemoryError("exact-memory metadata schema version mismatch")
            if metadata["normalization_version"] != str(NORMALIZATION_VERSION):
                raise ExactMemoryError(
                    "exact-memory normalization version mismatch: "
                    f"{metadata['normalization_version']}; "
                    f"expected {NORMALIZATION_VERSION}"
                )
            if metadata["candidate_limit"] != str(EXACT_MEMORY_CANDIDATE_LIMIT):
                raise ExactMemoryError("exact-memory candidate limit mismatch")

            self._query_count = _parse_stored_count(
                metadata["query_count"],
                label="query count",
            )
            self._observation_count = _parse_stored_count(
                metadata["observation_count"],
                label="observation count",
            )
            self._conflict_count = _parse_stored_count(
                metadata["conflict_count"],
                label="conflict count",
            )
            self._candidate_count = _parse_stored_count(
                metadata["candidate_count"],
                label="candidate count",
            )
            self._metadata = _parse_build_metadata(metadata["build_metadata"])
            if validate_contents:
                self._validate_contents()
            # Compile consumer statements now so malformed schemas fail while
            # opening rather than on the first request.
            self._connection.execute(self._LOOKUP, ("",)).fetchall()
            self._connection.execute(self._CANDIDATES, (0,)).fetchall()
        except ExactMemoryError:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
            raise
        except (KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
            raise ExactMemoryError(
                f"invalid exact-memory database {self.path}: {exc}"
            ) from exc

        self._lock = RLock()
        self._closed = False

    def _validate_contents(self) -> None:
        assert self._connection is not None
        quick_check = [
            tuple(row)
            for row in self._connection.execute("PRAGMA quick_check").fetchall()
        ]
        if quick_check != [("ok",)]:
            raise ExactMemoryError(
                f"exact-memory database failed quick_check: {quick_check}"
            )

        actual_counts = self._connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM queries),
                (SELECT COALESCE(SUM(observation_count), 0) FROM queries),
                (SELECT COALESCE(SUM(conflict_count), 0) FROM queries),
                (SELECT COUNT(*) FROM candidates)
            """
        ).fetchone()
        expected_counts = (
            self._query_count,
            self._observation_count,
            self._conflict_count,
            self._candidate_count,
        )
        if tuple(actual_counts) != expected_counts:
            raise ExactMemoryError("exact-memory row counts do not match metadata")

        dangling = self._connection.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM candidates AS candidate
                LEFT JOIN queries AS query_row
                  ON query_row.id = candidate.query_id
                WHERE query_row.id IS NULL
            )
            """
        ).fetchone()[0]
        bad_ordinals = self._connection.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM (
                    SELECT query_id,
                           MIN(ordinal) AS first,
                           MAX(ordinal) AS last,
                           COUNT(*) AS entries
                    FROM candidates
                    GROUP BY query_id
                )
                WHERE first != 0
                   OR last != entries - 1
                   OR entries > ?
            )
            """,
            (EXACT_MEMORY_CANDIDATE_LIMIT,),
        ).fetchone()[0]
        invalid_counts = self._connection.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM queries
                WHERE observation_count <= 0
                   OR conflict_count < 0
                   OR conflict_count > observation_count
            )
            """
        ).fetchone()[0]
        invalid_candidates = self._connection.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM candidates AS candidate
                JOIN queries AS query_row
                  ON query_row.id = candidate.query_id
                WHERE candidate.word = ''
                   OR candidate.source_rank < 0
                   OR candidate.tier NOT IN ('0', '1', '2')
                   OR candidate.support_count <= 0
                   OR candidate.support_count > query_row.observation_count
            )
            """
        ).fetchone()[0]
        missing_or_invalid_top = self._connection.execute(
            """
            SELECT EXISTS (
                SELECT 1
                FROM queries AS query_row
                LEFT JOIN candidates AS candidate
                  ON candidate.query_id = query_row.id
                 AND candidate.ordinal = 0
                WHERE candidate.query_id IS NULL
                   OR candidate.source_rank != 0
            )
            """
        ).fetchone()[0]
        if (
            dangling
            or bad_ordinals
            or invalid_counts
            or invalid_candidates
            or missing_or_invalid_top
        ):
            raise ExactMemoryError("exact-memory database contains invalid rows")

        for row in self._connection.execute("SELECT query FROM queries ORDER BY id"):
            query = row["query"]
            if (
                not isinstance(query, str)
                or not query
                or normalize_latin_query(query) != query
            ):
                raise ExactMemoryError(
                    f"stored exact-memory query is not normalized: {query!r}"
                )

        previous_query_id: int | None = None
        previous_rank = -1
        query_words: set[str] = set()
        for row in self._connection.execute(
            """
            SELECT query_id, word, source_rank, tier
            FROM candidates
            ORDER BY query_id, ordinal
            """
        ):
            query_id = row["query_id"]
            if query_id != previous_query_id:
                previous_query_id = query_id
                previous_rank = -1
                query_words.clear()
            if row["source_rank"] <= previous_rank:
                raise ExactMemoryError(
                    "exact-memory candidates do not preserve an observed order"
                )
            previous_rank = row["source_rank"]
            word = row["word"]
            if not isinstance(word, str) or not word or _bare_surface(word) != word:
                raise ExactMemoryError(
                    "exact-memory database contains an invalid candidate word"
                )
            if word in query_words:
                raise ExactMemoryError(
                    "exact-memory database contains a duplicate candidate word"
                )
            query_words.add(word)
            tier = row["tier"]
            if tier is not None and tier not in TEACHER_TIERS:
                raise ExactMemoryError(
                    "exact-memory database contains an invalid candidate tier"
                )

    @property
    def query_count(self) -> int:
        return self._query_count

    @property
    def observation_count(self) -> int:
        return self._observation_count

    @property
    def conflict_count(self) -> int:
        return self._conflict_count

    @property
    def candidate_count(self) -> int:
        return self._candidate_count

    @property
    def metadata(self) -> dict[str, Any]:
        """Return a detached copy of the caller-provided build metadata."""

        return json.loads(_canonical_json(self._metadata, label="metadata"))

    def __len__(self) -> int:
        return self._query_count

    def _ensure_open(self) -> sqlite3.Connection:
        if self._closed or self._connection is None:
            raise ExactMemoryError("exact-memory store is closed")
        return self._connection

    def lookup_normalized(self, query: str) -> ExactMemoryHit | None:
        """Return evidence for one exact, already-normalized query key."""

        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if not query or normalize_latin_query(query) != query:
            raise ValueError("query must be a non-empty normalized exact-memory key")
        with self._lock:
            connection = self._ensure_open()
            query_row = connection.execute(self._LOOKUP, (query,)).fetchone()
            if query_row is None:
                return None
            candidate_rows = connection.execute(
                self._CANDIDATES,
                (query_row["id"],),
            ).fetchall()
            return ExactMemoryHit(
                query=query_row["query"],
                observation_count=query_row["observation_count"],
                conflict_count=query_row["conflict_count"],
                candidates=tuple(
                    ExactMemoryCandidate(
                        word=row["word"],
                        source_rank=row["source_rank"],
                        tier=row["tier"],
                        support_count=row["support_count"],
                    )
                    for row in candidate_rows
                ),
            )

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                assert self._connection is not None
                self._connection.close()
                self._connection = None
                self._closed = True

    def __enter__(self) -> "ExactMemoryStore":
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()
