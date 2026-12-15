"""Shared pytest fixtures for runtime and storage tests."""

from collections.abc import Iterator

import pytest

from yoomly.engine import Engine


@pytest.fixture(scope="session")
def sqlite_engine() -> Iterator[Engine]:
    """Reuse the verified generic engine across behavior-focused tests.

    Most engine tests exercise retrieval, generation, or the bundled MLP in
    isolation.  Keep exact-query evidence explicitly disabled so making the
    product overlay default cannot silently change those test contracts.
    """

    with Engine(verify_hashes=True, use_exact_memory=False) as engine:
        yield engine


@pytest.fixture(scope="session")
def default_engine() -> Iterator[Engine]:
    """Reuse the fully verified default product engine, including memory."""

    with Engine(verify_hashes=True) as engine:
        yield engine
