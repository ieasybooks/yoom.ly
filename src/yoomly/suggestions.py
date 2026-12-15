"""Public suggestion types and relative-score window handling."""

import math
from dataclasses import dataclass
from numbers import Integral, Real
from typing import Iterable, Literal

DEFAULT_SUGGESTION_LIMIT = 9
# This is calibrated for the bundled ranker. It is not a probability or a
# stable scale across independently trained models.
DEFAULT_SCORE_DELTA = 5.0

SuggestionSource = Literal["retrieved", "generated", "numeric"]


@dataclass(frozen=True, slots=True)
class Suggestion:
    """One ranked transliteration candidate.

    ``score`` is meaningful only relative to other candidates for the same
    token. ``source`` distinguishes retrieved/affix-ranked forms from OOV
    generation and direct numeric conversion.
    """

    word: str
    score: float
    source: SuggestionSource


def _visible_count(
    candidates: tuple[Suggestion, ...],
    score_delta: float | None,
) -> int:
    if not candidates:
        return 0
    if score_delta is None:
        return len(candidates)

    top_score = candidates[0].score
    count = 0
    for candidate in candidates:
        if top_score - candidate.score > score_delta:
            break
        count += 1
    return count


@dataclass(frozen=True, slots=True)
class SuggestionResult:
    """Complete ranked candidates plus the score-window presentation split."""

    candidates: tuple[Suggestion, ...]
    visible_count: int
    score_delta: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.candidates, tuple):
            raise TypeError("candidates must be an immutable tuple")
        if isinstance(self.visible_count, bool) or not isinstance(
            self.visible_count,
            int,
        ):
            raise TypeError("visible_count must be an integer")
        score_delta = validate_score_delta(self.score_delta)
        if not 0 <= self.visible_count <= len(self.candidates):
            raise ValueError("visible_count must identify a candidate prefix")
        if self.visible_count != _visible_count(self.candidates, score_delta):
            raise ValueError("visible_count does not match the score window")

    @classmethod
    def from_candidates(
        cls,
        candidates: Iterable[Suggestion],
        score_delta: float | None,
    ) -> "SuggestionResult":
        """Freeze ranked candidates and compute their visible score window."""

        score_delta = validate_score_delta(score_delta)
        frozen = tuple(candidates)
        return cls(frozen, _visible_count(frozen, score_delta), score_delta)

    @property
    def words(self) -> tuple[str, ...]:
        """Candidate words in rank order, including hidden choices."""
        return tuple(item.word for item in self.candidates)

    @property
    def visible(self) -> tuple[Suggestion, ...]:
        return self.candidates[: self.visible_count]

    @property
    def hidden(self) -> tuple[Suggestion, ...]:
        return self.candidates[self.visible_count :]

    @property
    def has_retrieved_candidates(self) -> bool:
        return any(candidate.source == "retrieved" for candidate in self.candidates)


def validate_limit(limit: int) -> int:
    """Return a normalized non-negative candidate limit."""

    if isinstance(limit, bool) or not isinstance(limit, Integral):
        raise TypeError("limit must be an integer")
    if limit < 0:
        raise ValueError("limit must be non-negative")
    return int(limit)


def validate_score_delta(score_delta: float | None) -> float | None:
    """Return a normalized finite, non-negative relative score window."""

    if score_delta is None:
        return None
    if isinstance(score_delta, bool) or not isinstance(score_delta, Real):
        raise TypeError("score_delta must be a real number or None")
    score_delta = float(score_delta)
    if not math.isfinite(score_delta) or score_delta < 0:
        raise ValueError("score_delta must be finite and non-negative")
    return score_delta
