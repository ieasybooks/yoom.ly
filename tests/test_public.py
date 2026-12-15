"""Published API and CLI contracts for the same product engine."""

import shutil
import subprocess
import sysconfig

import pytest

import yoomly
from yoomly import Suggestion, SuggestionResult, Yoomly


@pytest.fixture(scope="module")
def product():
    with Yoomly() as instance:
        yield instance


EVERYDAY = [
    ("keef", "كيف"),
    ("biddi", "بدي"),
    ("7alak", "حالك"),
    ("nroo7", "نروح"),
    ("bitroo7", "بتروح"),
    ("baddi", "بدي"),
]
FORMAL = [
    ("ms2ool", "مسؤول"),
    ("walkitab", "والكتاب"),
    ("maktaba", "مكتبة"),
    ("3oloom", "علوم"),
    ("alkitab", "الكتاب"),
    ("kitab", "كتاب"),
]


@pytest.mark.parametrize(
    "token,expected",
    EVERYDAY + FORMAL + [("mar7aba", "مرحبا"), ("inshallah", "إن شاء الله")],
)
def test_launch_examples(product, token, expected):
    for spelling in (token, token.upper(), token.title()):
        assert product.transliterate(spelling) == expected
        result = product.suggest(spelling)
        assert result.words[0] == expected
        assert result.words == tuple(c.word for c in result.candidates)
        assert result.visible + result.hidden == result.candidates
        assert product.suggest(spelling, limit=1).words == (expected,)


@pytest.mark.parametrize(
    "query", ["", "  ", "keef 7alak", "7a-lak", "a" * 22, "eid2020"]
)
def test_miss(product, query):
    assert product.transliterate(query) is None
    result = product.suggest(query)
    assert result.words == result.candidates == result.visible == result.hidden == ()


def test_return_types_and_limits(product):
    assert not hasattr(yoomly, "Engine")
    choices = product.suggest("keef")
    assert isinstance(choices, SuggestionResult)
    assert len(choices.words) == 9
    assert len(choices.visible) == 2
    assert all(isinstance(c, Suggestion) for c in choices.candidates)
    assert product.suggest("keef", limit=0).words == ()
    assert product.suggest("123").candidates == (Suggestion("١٢٣", 1.0, "numeric"),)
    assert product.transliterate("1" * 21 + ",") == "١" * 21
    assert product.transliterate("1" * 22) is None
    for bad in (True, 0.5, None):
        with pytest.raises(TypeError):
            product.suggest("keef", limit=bad)
    with pytest.raises(ValueError):
        product.suggest("keef", limit=-1)
    with pytest.raises(TypeError):
        product.transliterate(None)


def test_close():
    engine = Yoomly()
    engine.close()
    engine.close()
    for method in (engine.suggest, engine.transliterate):
        with pytest.raises(RuntimeError, match="closed"):
            method("keef")


def run_cli(tmp_path, *args):
    executable = shutil.which("yoomly", path=sysconfig.get_path("scripts"))
    assert executable, "Install this project in the test interpreter first"
    return subprocess.run([executable, *args], cwd=tmp_path, capture_output=True)


@pytest.mark.parametrize("command", ["suggest", "transliterate"])
def test_command_line(tmp_path, product, command):
    matched = run_cli(tmp_path, command, "inshallah")
    assert matched.returncode == 0
    expected = (
        product.suggest("inshallah").words if command == "suggest" else ("إن شاء الله",)
    )
    assert matched.stdout == ("\n".join(expected) + "\n").encode("utf-8")
    assert matched.stderr == b""
    miss = run_cli(tmp_path, command, "keef 7alak")
    assert (miss.returncode, miss.stdout, miss.stderr) == (1, b"", b"")
    for args in ((), ("keef", "7alak")):
        failed = run_cli(tmp_path, command, *args)
        assert failed.returncode >= 2 and failed.stderr and not failed.stdout
