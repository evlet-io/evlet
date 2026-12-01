"""Fixtures of the ops tests."""

import functools
from importlib import metadata

import pytest


@pytest.fixture
def cached_distributions(monkeypatch):
    """Scan the installed distributions once: loading an instance asks for them each time, and they don't change mid-test."""
    monkeypatch.setattr(metadata, 'packages_distributions', functools.cache(metadata.packages_distributions))
