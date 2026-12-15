"""Candidate alignment, feature construction, and ranking helpers."""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .bundle import ModelBundle, ModelBundleError
from .keyspace import ENGINE_MAX_L, ENGINE_RULES, latin_context_class
from .lexicon_store import LexiconEntry

# Phase-B defaults. A runtime bundle's rank_weights resource overrides these.
DEFAULT_W = {
    "freq": 1.0,
    "att": 1.2,
    "t0": 1.8,
    "name": -1.0,
    "fit": 2.5,
    "pre": -1.6,
    "suf": -1.6,
    "lrec": 0.0,
    "nfit": 0.0,
    "felide": 0.0,
}
SUPPORTED_MLP_FEATURES = (
    "freq",
    "att",
    "t0",
    "lt0",
    "name",
    "lrec",
    "fit",
    "nfit",
    "pre",
    "suf",
    "felide",
    "qlen",
    "vsh",
    "dig",
    "apo",
    "wl",
)


@dataclass(frozen=True, slots=True)
class AlignmentEvidence:
    """Best fit and unavoidable Latin omission across valid alignments.

    ``fit`` retains the existing normalized log-probability semantics.  The
    omission fields are optimized independently: ``omitted_count`` is the
    fewest Latin characters assigned to an empty Arabic output by *any* valid
    alignment, even when the highest-probability alignment omits more.
    """

    fit: float
    omitted_count: int
    latin_length: int

    @property
    def omitted_fraction(self) -> float:
        return self.omitted_count / max(1, self.latin_length)


def load_mlp(bundle: ModelBundle):
    """Load and validate the bundle's MLP, importing NumPy lazily."""

    import numpy as np

    payload = bundle.read_json("mlp_ranker")
    expected_features = bundle.manifest.get("mlp_features")
    if expected_features != list(SUPPORTED_MLP_FEATURES):
        raise ModelBundleError(
            "model bundle requests an unsupported MLP feature schema"
        )
    if payload.get("feats") != expected_features:
        raise ModelBundleError(
            "MLP feature order does not match the model bundle manifest"
        )
    try:
        arrays = {
            key: np.array(payload[key], dtype=float)
            for key in ("W1", "b1", "W2", "mu", "sd")
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelBundleError("MLP resource has invalid numeric arrays") from exc

    feature_count = len(expected_features or ())
    w1, b1, w2 = arrays["W1"], arrays["b1"], arrays["W2"]
    mean, deviation = arrays["mu"], arrays["sd"]
    try:
        hidden = int(payload["hidden"])
        b2 = float(payload["b2"])
        blend = float(payload.get("blend", 0.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelBundleError("MLP resource has invalid scalar metadata") from exc
    valid_shapes = (
        w1.ndim == 2
        and w1.shape[0] == feature_count
        and w1.shape[1] == hidden
        and hidden > 0
        and b1.shape == (w1.shape[1],)
        and w2.shape == (w1.shape[1],)
        and mean.shape == (feature_count,)
        and deviation.shape == (feature_count,)
    )
    if not valid_shapes or np.any(deviation <= 0):
        raise ModelBundleError("MLP resource has incompatible tensor shapes")
    if (
        not all(np.all(np.isfinite(value)) for value in arrays.values())
        or not math.isfinite(b2)
        or not math.isfinite(blend)
    ):
        raise ModelBundleError("MLP resource contains non-finite values")

    arrays["b2"] = b2
    arrays["blend"] = blend
    arrays["feats"] = payload["feats"]
    return arrays, np


def alignment_evidence(
    latin: str,
    arabic: str,
    edge_logp: Mapping[tuple[str, str], float],
    context_logp: Mapping[tuple[str, str, str], float],
) -> AlignmentEvidence | None:
    """Return fit and minimum Latin omission across valid alignments."""

    latin_length, arabic_length = len(latin), len(arabic)
    negative_infinity = float("-inf")

    @lru_cache(maxsize=None)
    def best(latin_index: int, arabic_index: int) -> tuple[float, int] | None:
        if latin_index == latin_length:
            return (0.0, 0) if arabic_index == arabic_length else None
        best_score = negative_infinity
        fewest_omitted = latin_length + 1
        for unit_length in range(
            min(ENGINE_MAX_L, latin_length - latin_index),
            0,
            -1,
        ):
            unit = latin[latin_index : latin_index + unit_length]
            outputs = ENGINE_RULES.get(unit)
            if not outputs:
                continue
            context = (
                latin_context_class(latin[latin_index - 1] if latin_index else "^")
                + "|"
                + latin_context_class(
                    latin[latin_index + unit_length]
                    if latin_index + unit_length < latin_length
                    else "$"
                )
            )
            for output in outputs:
                if arabic.startswith(output, arabic_index):
                    remainder = best(
                        latin_index + unit_length,
                        arabic_index + len(output),
                    )
                    if remainder is not None:
                        logp = context_logp.get((unit, output, context))
                        if logp is None:
                            logp = edge_logp.get((unit, output), -3.0)
                        best_score = max(best_score, logp + remainder[0])
                        fewest_omitted = min(
                            fewest_omitted,
                            remainder[1] + (unit_length if output == "" else 0),
                        )
        if best_score == negative_infinity:
            return None
        return best_score, fewest_omitted

    value = best(0, 0)
    best.cache_clear()
    if value is None:
        return None
    return AlignmentEvidence(
        fit=value[0] / max(1, latin_length),
        omitted_count=value[1],
        latin_length=latin_length,
    )


def alignment_fit(
    latin: str,
    arabic: str,
    edge_logp: Mapping[tuple[str, str], float],
    context_logp: Mapping[tuple[str, str, str], float],
) -> float | None:
    """Return the best rule-alignment log probability per Latin character."""

    latin_length, arabic_length = len(latin), len(arabic)
    negative_infinity = float("-inf")

    @lru_cache(maxsize=None)
    def best(latin_index: int, arabic_index: int) -> float:
        if latin_index == latin_length:
            return 0.0 if arabic_index == arabic_length else negative_infinity
        score = negative_infinity
        for unit_length in range(
            min(ENGINE_MAX_L, latin_length - latin_index),
            0,
            -1,
        ):
            unit = latin[latin_index : latin_index + unit_length]
            outputs = ENGINE_RULES.get(unit)
            if not outputs:
                continue
            context = (
                latin_context_class(latin[latin_index - 1] if latin_index else "^")
                + "|"
                + latin_context_class(
                    latin[latin_index + unit_length]
                    if latin_index + unit_length < latin_length
                    else "$"
                )
            )
            for output in outputs:
                if arabic.startswith(output, arabic_index):
                    remainder = best(
                        latin_index + unit_length,
                        arabic_index + len(output),
                    )
                    if remainder != negative_infinity:
                        logp = context_logp.get((unit, output, context))
                        if logp is None:
                            logp = edge_logp.get((unit, output), -3.0)
                        candidate = logp + remainder
                        if candidate > score:
                            score = candidate
        return score

    value = best(0, 0)
    best.cache_clear()
    return None if value == negative_infinity else value / max(1, latin_length)


def query_fit(
    query: str,
    word: str,
    edge_logp: Mapping[tuple[str, str], float],
    context_logp: Mapping[tuple[str, str, str], float],
    alignment: Callable[..., float | None] = alignment_fit,
) -> float | None:
    """Align a query, allowing a final vowel+n to act as silent tanween."""

    fit = alignment(query, word, edge_logp, context_logp)
    if fit is None and len(query) > 2 and query[-1] == "n" and query[-2] in "aeiou":
        shortened = alignment(query[:-1], word, edge_logp, context_logp)
        if shortened is not None:
            fit = shortened - 0.1
    return fit


def prefix_stem_feature(
    query: str,
    word: str,
    whole_fit: float,
    prefixes: Sequence[tuple[str, str]],
    edge_logp: Mapping[tuple[str, str], float],
    context_logp: Mapping[tuple[str, str, str], float],
    alignment: Callable[..., float | None] = alignment_fit,
) -> float:
    """Return the strongest fit gain after removing a matching prefix.

    Every Latin/Arabic prefix pair supplied by the engine is considered when
    it matches both sides and leaves at least two Latin stem characters.  A
    valid decomposition may have a negative gain; zero specifically denotes
    that none of the matching stems aligned.
    """

    gains = []
    for latin_prefix, arabic_prefix in prefixes:
        if (
            not query.startswith(latin_prefix)
            or not word.startswith(arabic_prefix)
            or len(query) - len(latin_prefix) < 2
        ):
            continue
        stem_fit = query_fit(
            query[len(latin_prefix) :],
            word[len(arabic_prefix) :],
            edge_logp,
            context_logp,
            alignment=alignment,
        )
        if stem_fit is not None:
            gains.append(stem_fit - whole_fit)
    return max(gains) if gains else 0.0


def query_alignment_evidence(
    query: str,
    word: str,
    edge_logp: Mapping[tuple[str, str], float],
    context_logp: Mapping[tuple[str, str, str], float],
    alignment: Callable[..., AlignmentEvidence | None] = alignment_evidence,
) -> AlignmentEvidence | None:
    """Align a query and retain omission evidence for candidate ranking.

    A final ``n`` following a vowel may represent unrendered tanween, matching
    :func:`query_fit`.  That licensed character is not counted as an omission;
    the full typed query still supplies the feature's fraction denominator.
    """

    evidence = alignment(query, word, edge_logp, context_logp)
    if (
        evidence is None
        and len(query) > 2
        and query[-1] == "n"
        and query[-2] in "aeiou"
    ):
        shortened = alignment(query[:-1], word, edge_logp, context_logp)
        if shortened is not None:
            evidence = AlignmentEvidence(
                fit=shortened.fit - 0.1,
                omitted_count=shortened.omitted_count,
                latin_length=len(query),
            )
    return evidence


def final_elision_feature(
    query: str,
    word: str,
    edge_logp: Mapping[tuple[str, str], float],
    context_logp: Mapping[tuple[str, str, str], float],
    alignment: Callable[..., float | None] = alignment_fit,
) -> float:
    """Return 1 when a candidate does not require the typed final vowel."""

    if len(query) < 3 or query[-1] not in "aeiou":
        return 0.0
    fit = alignment(query[:-1], word, edge_logp, context_logp)
    return 1.0 if fit is not None else 0.0


def candidate_features(
    entry: LexiconEntry,
    query: str,
    word: str,
    fit: float,
    name_fit: float,
    final_elision: float,
    pre: float = 0.0,
    suf: float = 0.0,
    omit: float = 0.0,
    prefix_stem: float = 0.0,
) -> dict[str, float]:
    """Construct the stable feature mapping consumed by both rankers."""

    return {
        "freq": math.log1p(entry["freq"]),
        "att": math.log1p(entry["n_top1"]),
        "t0": float(entry["n_t0"] > 0),
        "lt0": math.log1p(entry["n_t0"]),
        "name": entry["name_share"],
        "lrec": math.log1p(entry["n_rec"]),
        "fit": fit,
        "nfit": name_fit,
        "pre": pre,
        "suf": suf,
        "felide": final_elision,
        "omit": omit,
        "pstem": prefix_stem,
        "qlen": len(query) / 10.0,
        "vsh": sum(character in "aeiou" for character in query) / max(1, len(query)),
        "dig": float(any(character in "2356789" for character in query)),
        "apo": float("'" in query),
        "wl": len(word) / max(1, len(query)),
    }


def linear_score(
    features: Mapping[str, float],
    weights: Mapping[str, float],
) -> float:
    """Score a feature mapping with the mutable linear ranker weights."""

    return sum(weights[key] * features.get(key, 0.0) for key in weights)


def rerank(candidates, mlp: Mapping[str, Any], np_module):
    """Apply the MLP and stable score ordering to retrieved candidates."""

    matrix = np_module.array(
        [
            [features.get(key, 0.0) for key in mlp["feats"]]
            for _word, _score, features in candidates
        ]
    )
    hidden = np_module.tanh(((matrix - mlp["mu"]) / mlp["sd"]) @ mlp["W1"] + mlp["b1"])
    scores = hidden @ mlp["W2"] + mlp["b2"]
    if mlp.get("blend"):
        scores = scores + mlp["blend"] * np_module.array(
            [linear for _word, linear, _features in candidates]
        )
    order = np_module.argsort(-scores, kind="stable")
    return [
        (candidates[index][0], float(scores[index]), candidates[index][2])
        for index in order
    ]


__all__ = [
    "AlignmentEvidence",
    "DEFAULT_W",
    "SUPPORTED_MLP_FEATURES",
    "alignment_evidence",
    "alignment_fit",
    "candidate_features",
    "final_elision_feature",
    "linear_score",
    "load_mlp",
    "prefix_stem_feature",
    "query_alignment_evidence",
    "query_fit",
    "rerank",
]
