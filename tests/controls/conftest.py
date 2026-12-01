"""Fixtures for the Controls area: the Playground with its portal sub-host, and an Evlet project with an app."""

import pytest

from support_controls import add_user, forget_apps


@pytest.fixture
def hosts(tmp_path, monkeypatch):
    """The Playground with its portal sub-host, from the real route table; accounts admin and buyer (portal)."""
    from evlet import LocalAuth
    from examples.playground.app import build_app, playground_routes
    from examples.playground.migrate import configured_database
    monkeypatch.setenv('EVLET_DATABASE', str(tmp_path / 'hosts.sqlite3'))
    routes = playground_routes(8000)
    database = configured_database()
    auth = LocalAuth(database, origins=routes.origins(), realms=routes.realms(), secure_cookies=False)
    app = build_app(database, auth, routes=routes)
    app.initialize()
    add_user(app, 'admin', 'admin')
    add_user(app, 'buyer', 'portal')
    yield app
    app.database.close()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """An Evlet project with a legacy-layout notes app and an instance acme (nothing installed yet)."""
    import importlib
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.setup import setup
    monkeypatch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment',
                        lambda root, framework: (root / '.venv').mkdir())
    root = setup(tmp_path / 'project').resolve()
    create_app(root, 'notes', legacy=True)
    create_instance(root, 'acme')
    yield root
    forget_apps('notes', 'tasks', 'crm')


@pytest.fixture
def empty_project(tmp_path):
    """A bare project folder: apps/ and instances/ only."""
    root = tmp_path / 'project'
    (root / 'apps').mkdir(parents=True)
    (root / 'instances').mkdir()
    yield root
    forget_apps('notes', 'tasks')



@pytest.fixture
def custom(tmp_path):
    """An app over support_controls.models() with admin, editor and viewer accounts."""
    from support_controls import build, models
    app = build(tmp_path, *models())
    yield app
    app.database.close()


@pytest.fixture(scope='module')
def refusing(tmp_path_factory):
    """An admin client on a models() app shared by a module: only for requests that are refused and change nothing."""
    from support import client
    from support_controls import build, models
    app = build(tmp_path_factory.mktemp('refusing'), *models())
    yield client(app)
    app.database.close()
