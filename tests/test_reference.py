"""Frozen behavior from the reference engine before the package rename."""

import hashlib
import json
import math
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import yoomly
from yoomly import Yoomly
from yoomly.bundle import ModelBundle, ModelBundleError

HERE = Path(__file__).parent
RESOURCES = Path(yoomly.__file__).parent / "resources"
REFERENCE = HERE / "reference.jsonl"
EXPECTED = "e735602ee64bd8a45b1be58c9b26722daca7f94c036f60fe88da39ad01ee6e43"


def test_bundle_bytes():
    checksums = (HERE / "resources.sha256").read_text().splitlines()
    assert len(checksums) == 10
    for row in checksums:
        digest, path = row.split()
        assert hashlib.sha256((RESOURCES / path).read_bytes()).hexdigest() == digest, (
            path
        )


def test_same_size_damage_detected(tmp_path):
    # A private copy of the small file lets the other resources stay read-only.
    import shutil

    target = tmp_path / "resources"
    shutil.copytree(RESOURCES, target)
    weights = target / "rank_weights.json"
    weights.write_bytes(b"x" * weights.stat().st_size)
    with pytest.raises(ModelBundleError, match="SHA-256 mismatch"):
        ModelBundle.load(target, verify_hashes=True)


def test_reference_selection():
    assert hashlib.sha256(REFERENCE.read_bytes()).hexdigest() == EXPECTED
    database = RESOURCES / "exact-memory-v1" / "exact-memory.sqlite3"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as store:
        keys = [q for (q,) in store.execute("SELECT query FROM queries")]
    assert len(keys) == 114027
    keys.sort(key=lambda q: hashlib.sha256(q.encode()).digest())
    assert [
        json.loads(line)[0]
        for line in REFERENCE.read_text(encoding="utf8").splitlines()
    ] == keys[:1024]


def test_ranked_output_parity():
    tolerance = 0.0 if os.environ.get("YOOMLY_EXACT_SCORES") == "1" else 1e-13
    with Yoomly() as engine:
        for line in REFERENCE.read_text(encoding="utf8").splitlines():
            token, visible, rows = json.loads(line)
            for limit in (1, 9, 50):
                result = engine.suggest(token, limit=limit)
                assert result.visible_count == min(visible, limit), token
                assert len(result.candidates) == min(limit, len(rows)), token
                for item, (word, score, source) in zip(
                    result.candidates, rows[:limit], strict=True
                ):
                    assert (item.word, item.source) == (word, source), token
                    assert math.isclose(
                        item.score, score, rel_tol=0, abs_tol=tolerance
                    ), (token, item.word, item.score, score)
