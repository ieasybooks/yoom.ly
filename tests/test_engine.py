"""Public engine behavior and transliteration contract tests."""

import pytest

from yoomly import Suggestion, SuggestionResult
from yoomly.engine import Engine

PROBES = [
    ("marhaba", "مرحبا"),
    ("ms2ool", "مسؤول"),
    ("mo2tamar", "مؤتمر"),
    ("su2al", "سؤال"),
    ("fo9", "فوق"),
    ("3othman", "عثمان"),
    ("alkitab", "الكتاب"),
    ("belmadrasa", "بالمدرسة"),
    ("madrasathom", "مدرستهم"),
    ("ashsheikh", "الشيخ"),
    ("computer", "كمبيوتر"),
    ("youssef", "يوسف"),
]


def words(engine: Engine, query: str, limit: int = 8) -> list[str]:
    result = engine.suggest(query, limit=limit, score_delta=None)
    return [candidate.word for candidate in result.candidates]


@pytest.mark.parametrize(
    ("query", "expected"),
    PROBES,
    ids=[query for query, _expected in PROBES],
)
def test_documented_probe_behavior(
    sqlite_engine: Engine,
    query: str,
    expected: str,
) -> None:
    assert words(sqlite_engine, query)[0] == expected


def test_chat_digits_and_tanween_behavior(sqlite_engine: Engine) -> None:
    assert words(sqlite_engine, "5alas")[0].startswith("خ")
    assert "خلاص" in words(sqlite_engine, "5alas")[:3]
    assert "شكرا" in words(sqlite_engine, "shokran")[:2]
    assert words(sqlite_engine, "37") == ["٣٧"]


def test_vowel_elision_guards(sqlite_engine: Engine) -> None:
    assert set(words(sqlite_engine, "ahlam")[:3]) & {"أحلام", "احلام"}
    assert set(words(sqlite_engine, "ahm")[:3]) & {"أهم", "اهم"}
    assert "منهما" in words(sqlite_engine, "mnhma")[:3]


@pytest.mark.parametrize(
    "query",
    ("", "mar haba", "mar-haba", "eid2020", "a" * 25),
)
def test_unsupported_inputs_return_no_candidates(
    sqlite_engine: Engine,
    query: str,
) -> None:
    assert words(sqlite_engine, query) == []


def test_queries_are_case_insensitive(sqlite_engine: Engine) -> None:
    assert words(sqlite_engine, "MARHABA") == words(sqlite_engine, "marhaba")


def test_oov_fallback_returns_candidates(sqlite_engine: Engine) -> None:
    assert words(sqlite_engine, "krystyanogrado")


def test_suggest_returns_structured_candidates_and_sources(
    sqlite_engine: Engine,
) -> None:
    retrieved = sqlite_engine.suggest("marhaba", limit=4, score_delta=None)
    generated = sqlite_engine.suggest(
        "krystyanogrado",
        limit=4,
        score_delta=None,
    )
    numeric = sqlite_engine.suggest("37", score_delta=None)

    assert isinstance(retrieved, SuggestionResult)
    assert retrieved.candidates
    assert all(isinstance(candidate, Suggestion) for candidate in retrieved.candidates)
    assert retrieved.candidates[0].source == "retrieved"
    assert generated.candidates
    assert {candidate.source for candidate in generated.candidates} == {"generated"}
    numeric_rows = [
        (candidate.word, candidate.score, candidate.source)
        for candidate in numeric.candidates
    ]
    assert numeric_rows == [("٣٧", 1.0, "numeric")]


def test_score_delta_partitions_without_discarding_candidates(
    sqlite_engine: Engine,
) -> None:
    unfiltered = sqlite_engine.suggest("marhaba", limit=9, score_delta=None)
    strict = sqlite_engine.suggest("marhaba", limit=9, score_delta=0.0)

    assert strict.candidates == unfiltered.candidates
    assert strict.visible + strict.hidden == strict.candidates
    assert strict.visible_count == len(strict.visible)
    assert strict.visible
    assert strict.hidden
    assert all(
        strict.candidates[0].score - candidate.score <= 0.0
        for candidate in strict.visible
    )
    assert all(
        strict.candidates[0].score - candidate.score > 0.0
        for candidate in strict.hidden
    )


def test_suggest_validates_controls_and_can_disable_generation(
    sqlite_engine: Engine,
) -> None:
    assert sqlite_engine.suggest("marhaba", limit=0).candidates == ()
    assert (
        sqlite_engine.suggest(
            "krystyanogrado",
            include_generated=False,
        ).candidates
        == ()
    )

    with pytest.raises(TypeError, match="token must be a string"):
        sqlite_engine.suggest(None)
    with pytest.raises(TypeError, match="limit must be an integer"):
        sqlite_engine.suggest("marhaba", limit=True)
    with pytest.raises(ValueError, match="limit must be non-negative"):
        sqlite_engine.suggest("marhaba", limit=-1)
    with pytest.raises(TypeError, match="score_delta must be a real number"):
        sqlite_engine.suggest("marhaba", score_delta=True)
    with pytest.raises(ValueError, match="score_delta must be finite and non-negative"):
        sqlite_engine.suggest("marhaba", score_delta=float("inf"))
    with pytest.raises(TypeError, match="include_generated must be a boolean"):
        sqlite_engine.suggest("marhaba", include_generated=1)


def test_suggestion_result_rejects_an_invalid_visible_boundary() -> None:
    candidates = (Suggestion("top", 10.0, "retrieved"),)

    with pytest.raises(TypeError, match="visible_count must be an integer"):
        SuggestionResult(candidates, True, 5.0)
    with pytest.raises(ValueError, match="does not match the score window"):
        SuggestionResult(candidates, 0, 5.0)
