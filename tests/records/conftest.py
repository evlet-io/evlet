"""Fixtures for the records area: small applications over test models, built once per worker and copied per test."""

import pytest

from evlet import Database, Registry
from support import PASSWORD, copy_storage, http
from support_records import Counting, build

ROLES = ('editor', 'viewer')


def _add_users(app, hashed, users):
    """Accounts after the built-in admin (id 1), in order: editor is 2 and viewer is 3 by default."""
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    with app.database.transaction() as tx:
        for user in users:
            name, role = user if isinstance(user, tuple) else (user, user)
            tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?)', (name, hashed, role))


@pytest.fixture(scope='session')
def _record_templates():
    return {}


def _factory(factory, templates, hashed):
    apps = []

    def make(*models, users=ROLES, counting=False, migrations=None, folder=None, **options):
        kind = Counting if counting else Database
        target = folder or factory()
        key = (models, tuple(users), counting)
        if options or migrations:
            target.mkdir(parents=True, exist_ok=True)
            registry = Registry(*models)
            if callable(options.get('policy')):
                options['policy'] = options['policy'](registry)
            app = build(kind(target / 'records.sqlite3', registry, migrations=migrations), **options)
            _add_users(app, hashed, users)
        else:
            if key not in templates:
                template = factory()
                app = build(kind(template / 'records.sqlite3', Registry(*models)))
                _add_users(app, hashed, users)
                app.database.close()
                templates[key] = template
            copy_storage(templates[key], target)
            app = build(kind(target / 'records.sqlite3', Registry(*models)))
        apps.append(app)
        return app
    return make, apps


@pytest.fixture
def serve(tmp_path_factory, _record_templates, hashed):
    """serve(*models, users=..., counting=False, **options) -> an Application with admin (1), editor (2) and viewer (3).

    Without options or migrations the initialized storage is built once per worker and copied for each test.
    policy= may be a function of the registry."""
    make, apps = _factory(lambda: tmp_path_factory.mktemp('records'), _record_templates, hashed)
    yield make
    for app in apps:
        app.database.close()


@pytest.fixture(scope='module')
def serve_shared(tmp_path_factory, _record_templates, hashed):
    """serve for module fixtures: applications that the module's tests only read."""
    make, apps = _factory(lambda: tmp_path_factory.mktemp('records'), _record_templates, hashed)
    yield make
    for app in apps:
        app.database.close()
