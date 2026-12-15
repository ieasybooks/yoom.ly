"""Runtime ranking policy for exact-query memory evidence.

The storage layer in :mod:`yoomly.exact_memory` deliberately contains no
ranking policy.  This module applies the tier-specific convex mixture selected
by the time-separated refresh experiment.  The byte-identical evaluated config
and database form the default bundled runtime overlay; callers can disable it
explicitly for generic ranking or supply another compatible, hash-bound config
as an advanced override.

Generic scores are converted to log-softmax values and mixed with a
rank-decayed memory distribution.  Returning log probabilities preserves score
differences when memory has no influence and keeps the public ``score_delta``
window useful when it does.  The no-memory and zero-authority paths return the
input scores and order verbatim.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from numbers import Real
from typing import Final

from .exact_memory import ExactMemoryHit

RANK_DECAY: Final = math.log(2.0)
_LOG_PROBABILITY_FLOOR: Final = math.log(math.ulp(0.0))
TEMPORAL_V1_REPORT_SHA256: Final = (
    "8f75242d8c3549004785c7de13a7c1a0f786afbd52bc1b1d37b730155e8cd869"
)


class ExactMemoryPolicyError(ValueError):
    """An exact-memory policy or generic candidate list is invalid."""


def _probability(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ExactMemoryPolicyError(f"{label} must be a real number in [0, 1)")
    result = float(value)
    if not math.isfinite(result) or not 0.0 <= result < 1.0:
        raise ExactMemoryPolicyError(f"{label} must be a real number in [0, 1)")
    return result


@dataclass(frozen=True, slots=True)
class ExactMemoryPolicy:
    """Tier-specific authority for one exact-memory policy."""

    lambda0: float
    lambda1: float
    lambda2: float = 0.0
    name: str = "custom"

    def __post_init__(self) -> None:
        lambda0 = _probability(self.lambda0, label="lambda0")
        lambda1 = _probability(self.lambda1, label="lambda1")
        lambda2 = _probability(self.lambda2, label="lambda2")
        if lambda1 > lambda0:
            raise ExactMemoryPolicyError("lambda1 must be no greater than lambda0")
        if lambda2 != 0.0:
            raise ExactMemoryPolicyError("lambda2 must remain zero")
        if not isinstance(self.name, str) or not self.name:
            raise ExactMemoryPolicyError("policy name must be a non-empty string")
        object.__setattr__(self, "lambda0", lambda0)
        object.__setattr__(self, "lambda1", lambda1)
        object.__setattr__(self, "lambda2", lambda2)

    def for_tier(self, tier: str | None) -> float:
        if tier == "0":
            return self.lambda0
        if tier == "1":
            return self.lambda1
        if tier in {"2", None}:
            return self.lambda2
        raise ExactMemoryPolicyError(f"unsupported exact-memory tier: {tier!r}")


TEMPORAL_V1_POLICY: Final = ExactMemoryPolicy(
    lambda0=0.90,
    lambda1=0.75,
    lambda2=0.0,
    name="temporal-v1",
)


@dataclass(frozen=True, slots=True)
class GenericCandidateScore:
    """One already-ranked generic candidate and its production score."""

    word: str
    score: float

    def __post_init__(self) -> None:
        if not isinstance(self.word, str) or not self.word:
            raise ExactMemoryPolicyError("generic candidate word must be non-empty")
        if (
            isinstance(self.score, bool)
            or not isinstance(self.score, Real)
            or not math.isfinite(float(self.score))
        ):
            raise ExactMemoryPolicyError(
                f"generic score for {self.word!r} must be finite"
            )
        object.__setattr__(self, "score", float(self.score))


@dataclass(frozen=True, slots=True)
class ExactMemoryScore:
    """One candidate after optional exact-memory mixing."""

    word: str
    score: float
    generic: bool
    memory_rank: int | None


@dataclass(frozen=True, slots=True)
class ExactMemoryRanking:
    """Ranked union plus mechanical evidence about the applied route."""

    candidates: tuple[ExactMemoryScore, ...]
    applied_lambda: float
    historical_tier: str | None
    memory_hit: bool
    conflict_skipped: bool

    @property
    def applied(self) -> bool:
        return self.applied_lambda > 0.0


def _logsumexp(values: Sequence[float]) -> float:
    maximum = max(values)
    return maximum + math.log(math.fsum(math.exp(value - maximum) for value in values))


def _logaddexp(left: float, right: float) -> float:
    if left == -math.inf:
        return right
    if right == -math.inf:
        return left
    maximum = max(left, right)
    return maximum + math.log(math.exp(left - maximum) + math.exp(right - maximum))


def rank_with_exact_memory(
    generic_candidates: Sequence[GenericCandidateScore],
    hit: ExactMemoryHit | None,
    policy: ExactMemoryPolicy = TEMPORAL_V1_POLICY,
) -> ExactMemoryRanking:
    """Mix one exact hit with generic scores under a fixed tier policy.

    Conflicting historical tops fail closed and receive no authority.  A tier-2
    hit is retained only as an observed hit; its zero authority leaves the
    generic ranking byte-for-byte unchanged.
    """

    if not isinstance(policy, ExactMemoryPolicy):
        raise TypeError("policy must be an ExactMemoryPolicy")
    try:
        generic = tuple(generic_candidates)
    except TypeError as exc:
        raise ExactMemoryPolicyError("generic candidates must be a sequence") from exc
    if any(not isinstance(candidate, GenericCandidateScore) for candidate in generic):
        raise ExactMemoryPolicyError(
            "generic candidates must contain GenericCandidateScore values"
        )
    generic_words = tuple(candidate.word for candidate in generic)
    if len(generic_words) != len(set(generic_words)):
        raise ExactMemoryPolicyError("generic candidate words must be unique")
    if hit is not None and not isinstance(hit, ExactMemoryHit):
        raise TypeError("hit must be an ExactMemoryHit or None")

    memory_hit = hit is not None
    conflict_skipped = bool(hit is not None and hit.conflict_count)
    top_tier = (
        hit.candidates[0].tier
        if hit is not None and hit.candidates and not conflict_skipped
        else None
    )
    authority = policy.for_tier(top_tier)
    if hit is None or conflict_skipped or authority == 0.0:
        return ExactMemoryRanking(
            candidates=tuple(
                ExactMemoryScore(candidate.word, candidate.score, True, None)
                for candidate in generic
            ),
            applied_lambda=0.0,
            historical_tier=top_tier,
            memory_hit=memory_hit,
            conflict_skipped=conflict_skipped,
        )

    memory_ranks = {
        candidate.word: candidate.source_rank for candidate in hit.candidates
    }
    memory_logits = {
        word: -RANK_DECAY * source_rank for word, source_rank in memory_ranks.items()
    }
    memory_normalizer = _logsumexp(tuple(memory_logits.values()))
    memory_log_probabilities = {
        word: value - memory_normalizer for word, value in memory_logits.items()
    }

    if generic:
        generic_normalizer = _logsumexp(tuple(candidate.score for candidate in generic))
        generic_log_probabilities = {
            candidate.word: max(
                candidate.score - generic_normalizer,
                _LOG_PROBABILITY_FLOOR,
            )
            for candidate in generic
        }
    else:
        generic_log_probabilities = {}

    log_generic_weight = math.log1p(-authority)
    log_memory_weight = math.log(authority)
    words = set(generic_log_probabilities) | set(memory_log_probabilities)
    mixed = {}
    for word in words:
        generic_term = (
            log_generic_weight + generic_log_probabilities[word]
            if word in generic_log_probabilities
            else -math.inf
        )
        memory_term = (
            log_memory_weight + memory_log_probabilities[word]
            if word in memory_log_probabilities
            else -math.inf
        )
        mixed[word] = _logaddexp(generic_term, memory_term)

    # Generic-empty input has total mass ``authority``.  Normalize it so the
    # returned score scale remains a conventional log-probability distribution.
    if not generic:
        normalizer = _logsumexp(tuple(mixed.values()))
        mixed = {word: score - normalizer for word, score in mixed.items()}

    ranked_words = sorted(words, key=lambda word: (-mixed[word], word))
    generic_set = set(generic_words)
    return ExactMemoryRanking(
        candidates=tuple(
            ExactMemoryScore(
                word=word,
                score=mixed[word],
                generic=word in generic_set,
                memory_rank=memory_ranks.get(word),
            )
            for word in ranked_words
        ),
        applied_lambda=authority,
        historical_tier=top_tier,
        memory_hit=True,
        conflict_skipped=False,
    )


__all__ = [
    "ExactMemoryPolicy",
    "ExactMemoryPolicyError",
    "ExactMemoryRanking",
    "ExactMemoryScore",
    "GenericCandidateScore",
    "TEMPORAL_V1_POLICY",
    "TEMPORAL_V1_REPORT_SHA256",
    "rank_with_exact_memory",
]
