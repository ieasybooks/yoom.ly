"""Runtime alignment and coarse retrieval-key tests."""

import pytest

from yoomly.keyspace import ar_keys, full_align, lat_keys


@pytest.mark.parametrize(
    ("arabic", "expected"),
    (
        ("مدرسة", {"mDrS", "mDrST"}),
        ("الشمس", {"CmS", "lCmS"}),
    ),
)
def test_arabic_key_variants(arabic: str, expected: set[str]) -> None:
    assert ar_keys(arabic) == expected


@pytest.mark.parametrize(
    ("latin", "expected"),
    (
        ("g", {"G", "K"}),
        ("h", {"", "H"}),
        ("an", {"", "n"}),
        ("tan", {"T", "Tn"}),
    ),
)
def test_latin_key_variants(latin: str, expected: set[str]) -> None:
    assert lat_keys(latin) == expected


@pytest.mark.parametrize(
    ("latin", "arabic"),
    (
        ("kitab", "كتاب"),
        ("madrasa", "مدرسة"),
        ("saba7", "صباح"),
        ("abderrahim", "عبدالرحيم"),
        ("ashsheikh", "الشيخ"),
        ("shokran", "شكرا"),
        ("mas2ool", "مسؤول"),
    ),
)
def test_latin_and_arabic_key_spaces_intersect(latin: str, arabic: str) -> None:
    assert lat_keys(latin) & ar_keys(arabic)


@pytest.mark.parametrize(
    ("latin", "arabic"),
    (
        ("ck", "ك"),
        ("ck", "كك"),
        ("kh", "كه"),
        ("ashsheikh", "الشيخ"),
    ),
)
def test_runtime_alignment_extensions(latin: str, arabic: str) -> None:
    assert full_align(latin, arabic)
