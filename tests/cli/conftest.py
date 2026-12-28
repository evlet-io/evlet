"""Projects on disk for the CLI tests: real apps, instances and SQLite databases; the project .venv is a plain folder.

Installed projects are built once per worker and copied per test (a project folder can move: its lock is relative).
"""

import functools
from importlib import metadata

import pytest

from support_cli import copy_project, forget, new_project, stub_environment, template


@pytest.fixture(scope='session', autouse=True)
def _installed_distributions():
    """Reading every installed distribution's metadata takes 0.2 s and evlet install asks several times: the
    installed distributions do not change during the run, so the answer is kept."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(metadata, 'packages_distributions', functools.cache(metadata.packages_distributions))
        yield


@pytest.fixture(autouse=True)
def archive_root(tmp_path, monkeypatch):
    """Archives go under the test's folder, never ~/evlet-archives."""
    monkeypatch.setenv('EVLET_ARCHIVES', str(tmp_path / 'archives'))
    return tmp_path / 'archives'


@pytest.fixture(autouse=True)
def standard_hosting(monkeypatch):
    """Reading an instance of a shared project turns the mode on for the whole process; the next test starts without it."""
    monkeypatch.setenv('EVLET_SHARED_HOSTING', '')


@pytest.fixture(autouse=True)
def environment_stub(monkeypatch):
    """evlet setup makes an empty .venv instead of a real environment with pip."""
    stub_environment(monkeypatch)
    yield
    forget()


@pytest.fixture(scope='session')
def _legacy_installed(tmp_path_factory):
    return template(tmp_path_factory, 'legacy-installed', legacy=True, install=True)


@pytest.fixture(scope='session')
def _flat_installed(tmp_path_factory):
    return template(tmp_path_factory, 'flat-installed', legacy=False, install=True)


@pytest.fixture
def project(tmp_path):
    """A project with the legacy-layout notes app (apps/notes/notes/) and the empty instance acme."""
    return new_project(tmp_path / 'project')


@pytest.fixture
def installed(tmp_path, _legacy_installed):
    """project, with notes installed in acme."""
    return copy_project(_legacy_installed, tmp_path / 'project')


@pytest.fixture
def flat(tmp_path, _flat_installed):
    """A project with the flat notes app (what evlet app writes) installed in acme."""
    return copy_project(_flat_installed, tmp_path / 'project')
