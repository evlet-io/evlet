"""Shared fixtures. Expensive state is built once per worker and copied per test."""

import pytest

import evlet.auth
from support import PASSWORD, REAL_SCRYPT_COST, ROLES, copy_storage

# Passwords hashed in this process use a cheap scrypt cost; the stored hash format is the same.
# Servers started as subprocesses keep the real cost, so tests that sign in there use real_scrypt.
FAST_SCRYPT_COST = 2**8
evlet.auth.SCRYPT_COST = FAST_SCRYPT_COST


@pytest.fixture
def real_scrypt(monkeypatch):
    """The production scrypt cost, for hashes a subprocess must verify."""
    monkeypatch.setattr(evlet.auth, 'SCRYPT_COST', REAL_SCRYPT_COST)


@pytest.fixture(scope='session')
def hashed():
    return evlet.auth.password_hash(PASSWORD)


@pytest.fixture(scope='session')
def _playground_database(tmp_path_factory):
    from evlet import Database
    from examples.playground.models import registry
    folder = tmp_path_factory.mktemp('playground-database')
    database = Database(folder / 'test.sqlite3', registry)
    database.initialize()
    database.close()
    return folder


@pytest.fixture
def database(tmp_path, _playground_database):
    """A migrated Playground database (models only), copied from a per-worker template."""
    from evlet import Database
    from examples.playground.models import registry
    copy_storage(_playground_database, tmp_path)
    database = Database(tmp_path / 'test.sqlite3', registry)
    database.initialize()
    yield database
    database.close()


@pytest.fixture
def application(database):
    from evlet import Application
    return Application(database)


def _add_users(app, hashed):
    with app.database.transaction() as tx:
        for role in ROLES:
            tx.connection.execute(
                'INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                'ON CONFLICT(username) DO UPDATE SET password=excluded.password', (role, hashed, role))


@pytest.fixture(scope='session')
def _secured_database(tmp_path_factory, hashed):
    from examples.playground.app import create_app
    folder = tmp_path_factory.mktemp('playground-app')
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('EVLET_DATABASE', str(folder / 'business.sqlite3'))
        app = create_app()
        app.database.initialize()
        app.business.initialize()
        _add_users(app, hashed)
        app.database.close()
    return folder


@pytest.fixture
def secured(tmp_path, monkeypatch, _secured_database):
    """The Playground application with admin, editor and viewer accounts that sign in with PASSWORD."""
    from examples.playground.app import create_app
    copy_storage(_secured_database, tmp_path)
    monkeypatch.setenv('EVLET_DATABASE', str(tmp_path / 'business.sqlite3'))
    app = create_app()
    app.database.initialize()
    app.business.initialize()
    yield app
    app.database.close()


@pytest.fixture
def http_capacity(monkeypatch):
    """Explicit HTTP capacity, for tests of concurrency limits rather than default overload behaviour."""
    import importlib
    runtime = importlib.import_module('evlet.runtime')
    pools = []

    def configure(**limits):
        pool = runtime.HTTPRuntime(limits)
        pools.append(pool)
        monkeypatch.setattr(runtime, '_runtime', pool)
    yield configure
    for pool in pools:
        pool.close()
