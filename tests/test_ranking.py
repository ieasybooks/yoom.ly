"""Weighted alignment, feature construction, and reranking tests."""

import math

import numpy as np
import pytest

from yoomly import engine
from yoomly.ranking import (
    DEFAULT_W,
    SUPPORTED_MLP_FEATURES,
    alignment_evidence,
    candidate_features,
    linear_score,
    prefix_stem_feature,
    query_alignment_evidence,
    query_fit,
    rerank,
)


def test_candidate_features_keep_the_training_schema() -> None:
    entry = {
        "freq": 9,
        "n_top1": 3,
        "n_t0": 2,
        "name_share": 0.25,
        "n_rec": 4,
    }

    features = candidate_features(
        entry,
        "ms2ool",
        "مسؤول",
        fit=-0.5,
        name_fit=-1.5,
        final_elision=0.0,
        pre=1.0,
        suf=0.0,
        omit=1 / 6,
        prefix_stem=0.75,
    )

    assert (
        tuple(key for key in features if key not in {"omit", "pstem"})
        == SUPPORTED_MLP_FEATURES
    )
    assert features == {
        "freq": pytest.approx(math.log1p(9)),
        "att": pytest.approx(math.log1p(3)),
        "t0": 1.0,
        "lt0": pytest.approx(math.log1p(2)),
        "name": 0.25,
        "lrec": pytest.approx(math.log1p(4)),
        "fit": -0.5,
        "nfit": -1.5,
        "pre": 1.0,
        "suf": 0.0,
        "felide": 0.0,
        "omit": pytest.approx(1 / 6),
        "pstem": 0.75,
        "qlen": 0.6,
        "vsh": pytest.approx(2 / 6),
        "dig": 1.0,
        "apo": 0.0,
        "wl": pytest.approx(5 / 6),
    }


def test_prefix_stem_feature_uses_the_best_matching_decomposition() -> None:
    seen = []
    stem_fits = {
        ("stem", "جذر"): -0.2,
        ("alstem", "الجذر"): -0.7,
    }

    def fake_alignment(latin, arabic, _edge_logp, _context_logp):
        seen.append((latin, arabic))
        return stem_fits.get((latin, arabic))

    feature = prefix_stem_feature(
        "walstem",
        "والجذر",
        -1.0,
        (
            ("wal", "وال"),
            ("w", "و"),
            ("walstem", "والجذر"),  # leaves no Latin stem
            ("wa", "ف"),  # Arabic side does not match
        ),
        {},
        {},
        alignment=fake_alignment,
    )

    assert feature == pytest.approx(0.8)
    assert seen == [("stem", "جذر"), ("alstem", "الجذر")]


def test_prefix_stem_feature_distinguishes_no_decomposition_from_negative_gain() -> (
    None
):
    def negative_alignment(_latin, _arabic, _edge_logp, _context_logp):
        return -1.5

    assert prefix_stem_feature(
        "prefixstem",
        "بادئةجذر",
        -1.0,
        (("prefix", "بادئة"),),
        {},
        {},
        alignment=negative_alignment,
    ) == pytest.approx(-0.5)
    assert (
        prefix_stem_feature(
            "stem",
            "جذر",
            -1.0,
            (("prefix", "بادئة"),),
            {},
            {},
            alignment=negative_alignment,
        )
        == 0.0
    )


def test_alignment_evidence_tracks_minimum_omission_independently_of_fit() -> None:
    evidence = alignment_evidence(
        "ai",
        "ي",
        {("a", ""): 10.0, ("i", "ي"): 10.0, ("ai", "ي"): -10.0},
        {},
    )

    assert evidence is not None
    assert evidence.fit == 10.0
    assert evidence.omitted_count == 0
    assert evidence.omitted_fraction == 0.0


@pytest.mark.parametrize(
    ("query", "faithful", "elided", "expected_fraction"),
    [
        ("alahl", "الأهل", "الحل", 1 / 5),
        ("mnhma", "منهما", "منهم", 1 / 5),
    ],
)
def test_alignment_evidence_distinguishes_faithful_and_elided_candidates(
    query: str,
    faithful: str,
    elided: str,
    expected_fraction: float,
) -> None:
    faithful_evidence = alignment_evidence(query, faithful, {}, {})
    elided_evidence = alignment_evidence(query, elided, {}, {})

    assert faithful_evidence is not None
    assert faithful_evidence.omitted_count == 0
    assert faithful_evidence.omitted_fraction == 0.0
    assert elided_evidence is not None
    assert elided_evidence.omitted_count == 1
    assert elided_evidence.omitted_fraction == pytest.approx(expected_fraction)


def test_query_alignment_evidence_exempts_licensed_final_tanween_n() -> None:
    shortened = alignment_evidence("marhaba", "مرحبا", {}, {})
    evidence = query_alignment_evidence("marhaban", "مرحبا", {}, {})

    assert shortened is not None
    assert evidence is not None
    assert evidence.fit == query_fit("marhaban", "مرحبا", {}, {})
    assert evidence.omitted_count == shortened.omitted_count == 2
    assert evidence.omitted_fraction == pytest.approx(2 / 8)
    assert evidence.latin_length == 8


def test_engine_threads_omission_into_candidate_features(
    sqlite_engine: engine.Engine,
) -> None:
    rows, _generated = sqlite_engine._rank_candidates(
        "alahl",
        include_generated=False,
    )
    feature_map = {word: features for word, _score, features in rows}

    assert feature_map["الأهل"]["omit"] == 0.0
    assert feature_map["الحل"]["omit"] == pytest.approx(1 / 5)
    assert "omit" not in sqlite_engine.mlp["feats"]
    assert all("pstem" in features for features in feature_map.values())
    assert "pstem" not in sqlite_engine.mlp["feats"]


def test_linear_score_ignores_features_without_weights() -> None:
    assert (
        linear_score(
            {"kept": 3.0, "ignored": 99.0},
            {"kept": 2.0, "missing": 7.0},
        )
        == 6.0
    )


def test_mlp_reranking_is_stable_for_equal_scores() -> None:
    candidates = [
        ("first", 2.0, {"x": 1.0}),
        ("second", 1.0, {"x": 1.0}),
    ]
    mlp = {
        "feats": ["x"],
        "mu": np.array([0.0]),
        "sd": np.array([1.0]),
        "W1": np.array([[0.0]]),
        "b1": np.array([0.0]),
        "W2": np.array([0.0]),
        "b2": 0.0,
        "blend": 0.0,
    }

    ranked = rerank(candidates, mlp, np)

    assert [word for word, _score, _features in ranked] == ["first", "second"]
    assert [score for _word, score, _features in ranked] == [0.0, 0.0]


def test_mutable_linear_weights_remain_an_engine_training_api() -> None:
    with engine.Engine(use_mlp=False, use_exact_memory=False) as candidate_engine:
        candidate_engine.W = {key: 0.0 for key in DEFAULT_W}
        rows, _generated = candidate_engine._rank_candidates(
            "marhaba",
            include_generated=False,
        )

    assert rows
    assert {score for _word, score, _features in rows} == {0.0}


def test_mutable_mlp_remains_an_engine_training_api(
    sqlite_engine: engine.Engine,
) -> None:
    with engine.Engine(use_mlp=False, use_exact_memory=False) as candidate_engine:
        candidate_engine._np = sqlite_engine._np
        candidate_engine.mlp = sqlite_engine.mlp

        assert candidate_engine.suggest(
            "ms2ool",
            limit=20,
            score_delta=None,
        ) == sqlite_engine.suggest(
            "ms2ool",
            limit=20,
            score_delta=None,
        )


def test_engine_fit_helpers_honor_fit_override(
    sqlite_engine: engine.Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sqlite_engine, "_fit", lambda *_args: 42.0)

    assert (
        sqlite_engine._fit_q(
            "marhaban",
            "مرحبا",
            sqlite_engine.edge_lp,
            sqlite_engine.edge_lp_ctx,
        )
        == 42.0
    )
    assert sqlite_engine._felide("mnhma", "منهم") == 1.0
