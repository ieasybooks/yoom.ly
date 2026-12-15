"""Canonical Latin-query normalization contract."""

import pytest

from yoomly.keyspace import lat_keys
from yoomly.normalization import NORMALIZATION_VERSION, normalize_latin_query


def test_latin_query_normalization_is_explicit_and_versioned() -> None:
    assert NORMALIZATION_VERSION == 1
    assert normalize_latin_query(" Mar.HA_BA! ") == "marhaba"
    assert normalize_latin_query("MS2'OOL") == "ms2'ool"


def test_keyspace_uses_the_canonical_normalizer() -> None:
    assert lat_keys("G!") == lat_keys(normalize_latin_query("G!")) == {"G", "K"}


def test_latin_query_normalizer_rejects_non_strings() -> None:
    with pytest.raises(TypeError, match="query must be a string"):
        normalize_latin_query(None)  # type: ignore[arg-type]
