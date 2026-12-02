"""Fixtures for the web tests: a scaffolded project with the notes app and the acme instance."""

import importlib

import pytest

from support_web import forget_modules, runtime


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with the legacy notes app and the acme instance, without creating a virtual environment."""
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.setup import setup
    setup_module = importlib.import_module('evlet.cli.setup')
    monkeypatch.setattr(setup_module, 'create_environment', lambda root, framework: (root / '.venv').mkdir())
    root = setup(tmp_path / 'project').resolve()
    create_app(root, 'notes', legacy=True)
    create_instance(root, 'acme')
    yield root
    forget_modules('notes', 'crm', 'sales', 'acme')


@pytest.fixture
def load():
    """runtime(root): load and initialize an instance, closing its database at the end of the test."""
    opened = []

    def open_runtime(root, name='acme'):
        app = runtime(root, name)
        opened.append(app)
        return app
    yield open_runtime
    for app in opened:
        app.database.close()
