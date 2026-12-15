"""Rule compilation and OOV generation tests."""

import math
from collections import defaultdict

import pytest

from yoomly.engine import Engine
from yoomly.generation import (
    OOVGenerator,
    apply_generation_overrides,
    compile_rule_tables,
)


def test_rule_compilation_thresholds_and_initial_vowel_cap() -> None:
    raw_rules = {
        "a": {
            "": {
                "p_all": 0.5,
                "p_top1": 0.003,
                "ctx_top1": {"^|$": 2.0},
            },
            "ا": {
                "p_all": 0.25,
                "p_top1": 0.004,
                "ctx_top1": {"^|$": 3.0},
            },
        }
    }

    edge, context, generation = compile_rule_tables(raw_rules)

    assert edge[("a", "")] == pytest.approx(math.log(0.5))
    assert edge[("a", "ا")] == pytest.approx(math.log(0.25))
    assert generation["a"] == [("ا", pytest.approx(math.log(0.004)))]
    assert context[("a", "", "^|$")] == pytest.approx(math.log(0.01))
    assert context[("a", "ا", "^|$")] == pytest.approx(math.log(3.0 / 5.0))


def test_generation_overrides_replace_ck_and_extend_kh() -> None:
    rules = defaultdict(list, {"kh": [("خ", -0.25)]})

    apply_generation_overrides(rules)

    assert rules["ck"] == [
        ("ك", pytest.approx(math.log(0.8))),
        ("كك", pytest.approx(math.log(0.1))),
    ]
    assert rules["kh"] == [
        ("خ", -0.25),
        ("كه", pytest.approx(math.log(0.05))),
    ]


def test_engine_generation_delegate_preserves_core_and_name_tables(
    sqlite_engine: Engine,
) -> None:
    query = "krystyanogrado"
    generator = OOVGenerator(
        sqlite_engine.gen_rules,
        sqlite_engine.edge_lp_ctx,
        sqlite_engine.gen_rules_name,
        sqlite_engine.edge_lp_ctx_n,
        sqlite_engine.seats,
        max_unit=sqlite_engine.max_unit,
    )

    assert sqlite_engine.generate(query, topn=8) == generator.generate(
        query,
        topn=8,
        fine_context=sqlite_engine._fine,
        seat_distribution=sqlite_engine._seat_dist,
    )
    assert sqlite_engine.generate(
        query,
        table=sqlite_engine.gen_rules_name,
        topn=8,
    ) == generator.generate(
        query,
        table=generator.name_rules,
        topn=8,
        fine_context=sqlite_engine._fine,
        seat_distribution=sqlite_engine._seat_dist,
    )


def test_rank_candidates_honors_engine_generate_override(
    sqlite_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def sentinel_generate(_query, beam=24, topn=5, table=None):
        del beam, topn
        return [("NAME" if table is sqlite_engine.gen_rules_name else "CORE", 1.0)]

    monkeypatch.setattr(sqlite_engine, "generate", sentinel_generate)

    _retrieved, generated = sqlite_engine._rank_candidates(
        "krystyanogrado",
        include_generated=True,
    )

    assert generated == [("CORE", 1.0), ("NAME", 1.0)]


def test_engine_generate_reads_current_max_unit(
    sqlite_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sqlite_engine, "max_unit", 0)

    assert sqlite_engine.generate("marhaba") == []


def test_fallback_generation_is_optional_and_ranked_after_lexicon(
    sqlite_engine: Engine,
) -> None:
    without_fallback, no_generated = sqlite_engine._rank_candidates(
        "krystyanogrado",
        include_generated=False,
    )
    with_fallback, generated = sqlite_engine._rank_candidates(
        "krystyanogrado",
        include_generated=True,
    )

    assert without_fallback == with_fallback == []
    assert no_generated == []
    assert generated
    result = sqlite_engine.suggest(
        "krystyanogrado",
        limit=20,
        score_delta=None,
    )
    assert [(candidate.word, candidate.score) for candidate in result.candidates] == [
        (word, 1.0 - 2.0 - 0.01 * index)
        for index, (word, _score) in enumerate(generated)
    ]
    assert {candidate.source for candidate in result.candidates} == {"generated"}


def test_suggest_keeps_generated_candidates_below_a_nonempty_retrieved_tail(
    sqlite_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lock the legacy production policy while joint ranking stays research-only."""

    monkeypatch.setattr(
        sqlite_engine,
        "_rank_candidates",
        lambda _query, _include_generated: (
            [
                ("retrieved-high", 4.0, {}),
                ("retrieved-low", -3.0, {}),
            ],
            [
                ("generated-best", 100.0),
                ("generated-next", 99.0),
            ],
        ),
    )

    result = sqlite_engine.suggest("synthetic", limit=10, score_delta=None)

    assert [candidate.word for candidate in result.candidates] == [
        "retrieved-high",
        "retrieved-low",
        "generated-best",
        "generated-next",
    ]
    assert [candidate.score for candidate in result.candidates] == pytest.approx(
        [4.0, -3.0, -5.0, -5.01]
    )
    assert [candidate.source for candidate in result.candidates] == [
        "retrieved",
        "retrieved",
        "generated",
        "generated",
    ]
