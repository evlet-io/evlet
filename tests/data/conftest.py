"""Fixtures of the data tests: projects with an instance on disk, built once per worker and copied per test."""

import importlib
from importlib import metadata
import shutil

import pytest

from support_data import forget, installed_distributions


@pytest.fixture(autouse=True)
def _installed_distributions(monkeypatch):
    monkeypatch.setattr(metadata, 'packages_distributions', installed_distributions)


@pytest.fixture
def environment_stub(monkeypatch):
    """evlet setup without creating a real virtual environment."""
    module = importlib.import_module('evlet.cli.setup')
    monkeypatch.setattr(module, 'create_environment', lambda root, framework: (root / '.venv').mkdir())


def _new_project(root):
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.setup import setup
    root = setup(root).resolve()
    create_app(root, 'notes', legacy=True)
    create_instance(root, 'acme')
    return root


@pytest.fixture
def project(tmp_path, environment_stub):
    """A project with the notes app and an instance acme that has nothing installed yet."""
    yield _new_project(tmp_path / 'project')
    forget('notes')


@pytest.fixture(scope='session')
def _installed_project(tmp_path_factory):
    from evlet.cli.install import install
    folder = tmp_path_factory.mktemp('installed')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment',
                      lambda root, framework: (root / '.venv').mkdir())
        patch.setattr(metadata, 'packages_distributions', installed_distributions)
        root = _new_project(folder / 'project')
        install(root, 'acme', app_name='notes', trust=True)
    forget('notes')
    return root


@pytest.fixture
def installed_project(tmp_path, environment_stub, _installed_project):
    """A project whose instance acme has the notes app installed, copied from a per-worker template."""
    root = tmp_path / 'project'
    shutil.copytree(_installed_project, root, symlinks=True)
    yield root.resolve()
    forget('notes')


@pytest.fixture
def runtime():
    """runtime(root, name='acme'): the initialized application of an instance; closed after the test."""
    from evlet.instances import load_runtime
    opened = []

    def load(root, name='acme'):
        forget('notes')
        app = load_runtime(root, name)
        opened.append(app)
        app.initialize()
        return app
    yield load
    for app in opened:
        app.database.close()
