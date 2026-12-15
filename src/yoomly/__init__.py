"""Offline, single-token Arabizi to Arabic transliteration."""

from .engine import Engine as _Engine
from .suggestions import DEFAULT_SUGGESTION_LIMIT, Suggestion, SuggestionResult

__all__ = ["Suggestion", "SuggestionResult", "Yoomly"]


class Yoomly:
    """Reuse one verified model until close() or context manager exit."""

    def __init__(self) -> None:
        self._engine: _Engine | None = _Engine()

    def suggest(
        self, token: str, *, limit: int = DEFAULT_SUGGESTION_LIMIT
    ) -> SuggestionResult:
        """Return ranked choices for one token, including those behind Show more."""
        if self._engine is None:
            raise RuntimeError("Yoomly is closed")
        return self._engine.suggest(token, limit=limit)

    def transliterate(self, token: str) -> str | None:
        """Return the first suggestion or None for a miss."""
        result = self.suggest(token, limit=1)
        return result.candidates[0].word if result.candidates else None

    def close(self) -> None:
        """Release the dictionary and exact-query store. Safe to repeat."""
        if self._engine is not None:
            self._engine.close()
            self._engine = None

    def __enter__(self) -> "Yoomly":
        if self._engine is None:
            raise RuntimeError("Yoomly is closed")
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
