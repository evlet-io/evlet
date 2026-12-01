"""Fixtures for the access tests: two-step ready apps, a portal, tenant catalogs and a scaffolded project."""

import shutil
import sys

import pytest


@pytest.fixture
def settled(secured, tmp_path):
    """The Playground with a secret key, so two-step sign-in is available (and required for admin)."""
    secured.business.secret_key = tmp_path / 'secret.key'
    return secured


def _upsert_users(app, hashed, accounts):
    with app.database.transaction() as tx:
        for name, role in accounts:
            tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                                  'ON CONFLICT(username) DO UPDATE SET password=excluded.password', (name, hashed, role))


@pytest.fixture
def portal(tmp_path, monkeypatch, hashed):
    """The Playground with its portal host: admin and viewer on the desk, buyer (role portal) on the portal."""
    from evlet import LocalAuth
    from examples.playground.app import build_app, playground_routes
    from examples.playground.migrate import configured_database
    monkeypatch.setenv('EVLET_DATABASE', str(tmp_path / 'portal.sqlite3'))
    database = configured_database()
    routes = playground_routes(8000)
    auth = LocalAuth(database, origins=routes.origins(), realms=routes.realms(), secure_cookies=False)
    app = build_app(database, auth, routes=routes)
    app.initialize()
    _upsert_users(app, hashed, (('admin', 'admin'), ('viewer', 'viewer'), ('buyer', 'portal')))
    yield app
    app.database.close()


@pytest.fixture(scope='session')
def _tenant_catalog(tmp_path_factory, hashed):
    from evlet import TenantRegistry
    from examples.playground.tenants import tenant_app
    root = tmp_path_factory.mktemp('tenant-template') / 'tenants'
    catalog = TenantRegistry.create(root, development=True)
    for slug in ('alpha', 'beta'):
        tenant = catalog.create_tenant(slug, slug.title(), f'{slug}.localhost')
        tenant.database_path.parent.mkdir(parents=True)
        tenant.database_path.touch()
        app = tenant_app(tenant)
        app.initialize()
        _upsert_users(app, hashed, (('admin', 'admin'), ('viewer', 'viewer')))
        app.database.close()
        catalog.set_active(slug, True)
    return root


@pytest.fixture
def tenants(tmp_path, _tenant_catalog):
    """A development catalog with active tenants alpha and beta (admin and viewer each), and a router over it."""
    from evlet import TenantApplication, TenantRegistry
    from examples.playground.tenants import tenant_app
    root = tmp_path / 'tenants'
    shutil.copytree(_tenant_catalog, root)
    catalog = TenantRegistry(root)
    router = TenantApplication(catalog, tenant_app)
    yield catalog, router
    for app in router.stop():
        app.database.close()


def _forget_notes():
    for name in list(sys.modules):
        if name == 'notes' or name.startswith('notes.'):
            del sys.modules[name]


@pytest.fixture(scope='session')
def _installed_project(tmp_path_factory):
    import importlib
    from evlet.cli.app import create_app
    from evlet.cli.instance import create_instance
    from evlet.cli.install import install
    from evlet.cli.setup import setup
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(importlib.import_module('evlet.cli.setup'), 'create_environment', lambda root, framework: (root / '.venv').mkdir())
        root = setup(tmp_path_factory.mktemp('installed') / 'project').resolve()
        create_app(root, 'notes', legacy=True)
        create_instance(root, 'acme')
        install(root, 'acme', app_name='notes', trust=True)
    _forget_notes()
    return root


@pytest.fixture
def instance(tmp_path, _installed_project):
    """A project with the notes app and the acme instance, installed and started. Returns (project root, application)."""
    from evlet.instances import load_runtime
    root = tmp_path / 'project'
    shutil.copytree(_installed_project, root, symlinks=True)
    app = load_runtime(root, 'acme')
    app.initialize()
    yield root, app
    app.database.close()
    _forget_notes()
