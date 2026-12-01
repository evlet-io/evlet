"""Applications for tests/core: each registry is set up once per module and its files copied for every test."""

import pytest

from evlet import Database
from support import copy_storage
from support_core import add_user, open_app, start


@pytest.fixture(scope='module')
def _templates(tmp_path_factory):
    folders = {}

    def folder(registry, users, migrations):
        key = (id(registry), users)
        if key not in folders:
            path = tmp_path_factory.mktemp('core-app')
            app = start(path, registry=registry, migrations=migrations)
            for role in users:
                add_user(app, role)
            app.database.close()
            folders[key] = (path, registry)
        return folders[key][0]
    return folder


@pytest.fixture
def make_app(tmp_path, _templates):
    """make_app(registry, users=(), migrations=None): a fresh copy of an initialized application with an admin
    and an account per role in users, all signing in with PASSWORD."""
    apps = []

    def make(registry, users=(), migrations=None):
        target = tmp_path / f'app{len(apps)}'
        copy_storage(_templates(registry, tuple(users), migrations), target)
        app = open_app(Database(target / 'db.sqlite3', registry, migrations=migrations))
        apps.append(app)
        return app
    yield make
    for app in apps:
        app.database.close()
