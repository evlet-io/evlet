"""Tenants: host routing, isolation of sessions, records, files and users, the catalog, domains, and the router lifecycle."""

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
import subprocess
import sys
import threading

import pytest

from evlet import TenantApplication, TenantRegistry, User, writes
from evlet.identity import RecordId
from evlet.runtime import runtime
from evlet.tenancy import dns_txt, hostname
from examples.playground.manage import provision
from examples.playground.models import Project, ProjectTask
from examples.playground.tenants import tenant_app
from support import PASSWORD, ROOT
from support_access import lifespan, tenant_acall, tenant_call as call, tenant_login as login

ALPHA, BETA = 'alpha.localhost:8000', 'beta.localhost:8000'


def raw_request(router, headers, scheme=None, path='/health'):
    async def run():
        sent = []

        async def receive():
            return {'type': 'http.request'}

        async def send(event):
            sent.append(event)
        scope = {'type': 'http', 'method': 'GET', 'path': path, 'headers': headers}
        if scheme:
            scope['scheme'] = scheme
        await router(scope, receive, send)
        return sent
    return asyncio.run(run())


def gate(router, slug=None):
    """Make router's factory wait for release.set() when it builds slug (or any tenant). Returns (entered, release, built)."""
    entered, release, built = threading.Event(), threading.Event(), []
    original = router.factory

    def factory(tenant):
        if slug is None or tenant.slug == slug:
            app = original(tenant)
            built.append(app)
            entered.set()
            assert release.wait(5)
            return app
        return original(tenant)
    router.factory = factory
    return entered, release, built


def test_sessions_records_children_actions_and_files_stay_in_their_tenant(tenants):
    catalog, router = tenants
    alpha, beta = login(router, 'alpha'), login(router, 'beta')
    projects = {}
    for slug, auth in (('alpha', alpha), ('beta', beta)):
        host = slug + '.localhost:8000'
        status, project, _ = call(router, host, 'POST', '/api/project', {'title': slug, 'children': {'tasks': [{'title': slug, 'done': True}]}}, **auth)
        assert status == 201 and str(RecordId(project['id'])) == project['id']
        projects[slug] = path = f"/api/project/{project['id']}"
        etag = call(router, host, path=path, **auth)[2][b'etag']
        assert call(router, host, 'POST', path + '/moves/start', {}, headers={b'if-match': etag}, **auth)[0] == 200
        assert call(router, host, 'POST', path + '/attachments', {'name': 'same.txt', 'content': base64.b64encode(slug.encode()).decode()},
                    **auth)[0] == 201
    for slug, auth, other in (('alpha', alpha, beta), ('beta', beta, alpha)):
        host, project = slug + '.localhost:8000', projects[slug]
        assert call(router, host, path='/api/project', **auth)[1]['items'][0]['title'] == slug
        assert call(router, host, path=project, **auth)[1]['children']['tasks'][0]['title'] == slug
        assert call(router, host, path=project + '/attachments/1', **auth)[1] == slug.encode()
        # Another tenant's session and CSRF token mean nothing here.
        for path in ('/api/schema', project, project + '/attachments/1', '/api/auth/users'):
            assert call(router, host, path=path, **other)[0] == 401
        assert call(router, host, 'PATCH', project, {'title': 'wrong'}, cookie=auth['cookie'], csrf=other['csrf'])[0] == 403
        assert call(router, host, 'POST', project + '/moves/complete', {}, **other)[0] == 401
        schema = call(router, host, path='/api/schema', **auth)[1]
        assert schema['tenant'] == {'slug': slug, 'label': slug.title()} and 'database_path' not in json.dumps(schema)
        tenant = catalog.get(slug)
        with sqlite3.connect(tenant.database_path) as db:
            row = db.execute('SELECT content,storage_key FROM evlet_attachments').fetchone()
        assert row[0] == b'' and (tenant.files_path / row[1]).read_bytes() == slug.encode()
    viewer = login(router, 'alpha', 'viewer')
    assert call(router, ALPHA, 'POST', projects['alpha'] + '/attachments', {'name': 'x', 'content': 'eA=='}, **viewer)[0] == 403
    restarted = TenantApplication(TenantRegistry(catalog.root), tenant_app)
    assert call(restarted, ALPHA, path=projects['alpha'] + '/attachments/1', **alpha)[1] == b'alpha'
    for app in restarted.stop():
        app.database.close()


def test_each_tenant_manages_its_own_users_through_controls_on_its_own_host(tenants):
    _, router = tenants
    alpha, beta = login(router, 'alpha'), login(router, 'beta')
    for slug, auth in (('alpha', alpha), ('beta', beta)):
        host = slug + '.localhost:8000'
        status, state, _ = call(router, host, path='/api/_controls/state', **auth)
        assert status == 200 and state['instance']['host'] == slug + '.localhost'
        assert call(router, host, 'POST', '/api/_controls/users', {'username': slug + '-clerk', 'password': PASSWORD, 'role': 'editor'}, **auth)[0] == 201
        assert call(router, host, 'POST', '/api/auth/users', {'username': slug + '-old', 'password': PASSWORD, 'role': 'viewer'}, **auth)[0] == 201
        # Each tenant has its own built-in Administrator too.
        names = {item['username'] for item in call(router, host, path='/api/auth/users', **auth)[1]['items']}
        assert names == {'admin', 'viewer', slug + '-clerk', slug + '-old'}
        assert {item['username'] for item in call(router, host, path='/api/_controls/users', **auth)[1]['items']} == names
    for slug, other in (('alpha', beta), ('beta', alpha)):
        host = slug + '.localhost:8000'
        for path in ('/api/_controls/state', '/api/_controls/users', '/api/auth/users'):
            assert call(router, host, path=path, **other)[0] == 401
        stranger = ('beta' if slug == 'alpha' else 'alpha') + '-clerk'
        assert call(router, host, 'POST', '/api/auth/login', {'username': stranger, 'password': PASSWORD})[0] == 401
    viewer = login(router, 'alpha', 'viewer')
    assert call(router, ALPHA, path='/api/_controls/state', **viewer)[0] == 404
    assert call(router, ALPHA, path='/api/auth/users', **viewer)[0] == 403


@pytest.mark.parametrize('host', ['unknown.localhost:8000', 'alpha.localhost.evil.test:8000', 'alpha.localhost.:8000', 'alpha.localhost:80',
                                  'alpha.localhost:08000', 'alpha.localhost', '127.0.0.1:8000', 'alpha.localhost:8000:80', 'alpha.localhost\n:8000'])
def test_unknown_and_malformed_hosts_do_not_open_a_database(tenants, host):
    catalog, _ = tenants
    opened = []
    router = TenantApplication(catalog, lambda tenant: opened.append(tenant))
    assert call(router, host, path='/health')[0] == 421 and opened == []


def test_a_duplicate_host_and_forwarded_hosts_choose_no_tenant(tenants):
    _, router = tenants
    assert raw_request(router, [(b'host', ALPHA.encode()), (b'host', BETA.encode())])[0]['status'] == 421
    assert call(router, 'unknown.localhost:8000', headers={b'x-forwarded-host': ALPHA.encode()})[0] == 421
    assert call(router, 'ALPHA.localhost:8000', headers={b'x-forwarded-host': BETA.encode(), b'x-tenant': b'beta'})[1]['tenant']['slug'] == 'alpha'
    assert call(router, ALPHA, headers={b'origin': b'http://beta.localhost:8000'})[0] == 403


def test_disabling_a_tenant_or_domain_invalidates_cached_routes(tenants):
    catalog, router = tenants
    assert call(router, ALPHA)[0] == 200
    catalog.set_active('alpha', False)
    assert call(router, ALPHA)[0] == 421
    catalog.set_active('alpha', True)
    assert call(router, ALPHA)[0] == 200
    catalog.set_domain_active('alpha.localhost', False)
    assert call(router, ALPHA)[0] == 421 and call(router, BETA)[0] == 200


def test_a_missing_cached_database_is_not_recreated(tenants):
    catalog, router = tenants
    assert call(router, ALPHA)[0] == 200
    database = catalog.get('alpha').database_path
    database.unlink()
    assert call(router, ALPHA)[0] == 503 and not database.exists()
    assert call(router, BETA)[0] == 200


def test_parallel_requests_keep_their_tenant(tenants):
    _, router = tenants
    hosts = [ALPHA, BETA] * 12
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda host: call(router, host)[1]['tenant']['slug'], hosts))
    assert results == [host.split('.')[0] for host in hosts]


def test_concurrent_cookie_replay_across_tenants_and_revocation_of_warm_routes(tenants, http_capacity):
    http_capacity(read=50, route=50)
    catalog, router = tenants
    tokens = {slug: login(router, slug) for slug in ('alpha', 'beta')}
    projects = {}
    for slug in tokens:
        status, project, _ = call(router, slug + '.localhost:8000', 'POST', '/api/project', {'title': slug}, **tokens[slug])
        assert status == 201
        projects[slug] = f"/api/project/{project['id']}"
    paths = ['project', '/api/_discovery', '/api/schema', '/api/_events']

    def read(index):
        slug, other = ('alpha', 'beta') if index % 2 else ('beta', 'alpha')
        path = paths[(index // 2) % len(paths)]
        path = projects[slug] if path == 'project' else path
        assert call(router, slug + '.localhost:8000', path=path, **tokens[other])[0] == 401
        assert call(router, slug + '.localhost:8000', path=path, **tokens[slug])[0] == 200
    with ThreadPoolExecutor(max_workers=50) as pool:
        list(pool.map(read, range(48)))
    catalog.set_domain_active('alpha.localhost', False)
    with ThreadPoolExecutor(max_workers=20) as pool:
        assert set(pool.map(lambda _: call(router, ALPHA, path=projects['alpha'], **tokens['alpha'])[0], range(20))) == {421}
    assert call(router, BETA, path=projects['beta'], **tokens['beta'])[1]['title'] == 'beta'


def test_session_cleanup_and_revocation_use_indexes(tenants):
    catalog, _ = tenants
    # Sessions and sign-in attempts live in the sessions file; writes.connect attaches it.
    with writes.connect(catalog.get('alpha').database_path) as db:
        for query, index in [('DELETE FROM evlet_sessions WHERE user_id=42', 'evlet_session_user'),
                             ('DELETE FROM evlet_sessions WHERE expires<100', 'evlet_session_expiry'),
                             ('DELETE FROM evlet_login_limits WHERE resets<100', 'evlet_login_reset')]:
            assert index in str(db.execute('EXPLAIN QUERY PLAN ' + query).fetchall())


def test_the_catalog_rejects_duplicate_unsafe_and_unowned_identifiers(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        TenantRegistry(tmp_path / 'missing')
    assert not (tmp_path / 'missing').exists()
    catalog = TenantRegistry.create(tmp_path, managed_domains=('example.test',))
    with pytest.raises(FileExistsError):
        TenantRegistry.create(tmp_path, managed_domains=('example.test',))
    for slug, host in (('../escape', 'a.example.test'), ('fine', 'evil.test'), ('fine', 'example.test.evil.test')):
        with pytest.raises(ValueError):
            catalog.create_tenant(slug, 'Title', host)
    catalog.create_tenant('alpha', 'Alpha', 'a.example.test')
    with pytest.raises(sqlite3.IntegrityError):
        catalog.create_tenant('beta', 'Beta', 'a.example.test')
    assert [row['slug'] for row in catalog.inventory()['tenants']] == ['alpha']
    # A tenant without a database cannot be switched on.
    with pytest.raises(ValueError):
        catalog.set_active('alpha', True)
    for value in ('127.0.0.1', '*.example.test', 'a.test:443', 'é.test', '-a.test', 'a..test', 'a.test\n'):
        with pytest.raises(ValueError):
            hostname(value)


@pytest.mark.parametrize('arguments', [{'development': False}, {'development': False, 'managed_domains': ('shop.localhost',)},
                                       {'development': True, 'managed_domains': ('example.test',)}, {'development': True, 'ports': ()},
                                       {'development': True, 'ports': (0,)}])
def test_a_catalog_needs_owned_domains_or_development_ports(tmp_path, arguments):
    with pytest.raises(ValueError):
        TenantRegistry.create(tmp_path, **arguments)


def test_a_custom_domain_needs_an_exact_fresh_proof_and_one_owner(tmp_path):
    catalog = TenantRegistry.create(tmp_path, managed_domains=('example.test',))
    for slug in ('alpha', 'beta'):
        tenant = catalog.create_tenant(slug, slug.title(), slug + '.example.test')
        tenant.database_path.parent.mkdir(parents=True)
        tenant.database_path.touch()
        catalog.set_active(slug, True)
    challenge = catalog.add_domain('alpha', 'customer.test')
    assert catalog.resolve('customer.test') is None
    with pytest.raises(sqlite3.IntegrityError):
        catalog.add_domain('beta', 'customer.test')
    with pytest.raises(ValueError):
        catalog.verify_domain('customer.test', resolver=lambda name: ('wrong',))

    def proof(name):
        assert name == challenge['name']
        return (challenge['value'],)
    catalog.verify_domain('customer.test', resolver=proof)
    assert catalog.resolve('customer.test').slug == 'alpha' and 'https://customer.test' in catalog.get('alpha').origins
    # A new challenge withdraws the domain until it is proven again.
    challenge = catalog.challenge('customer.test')
    assert catalog.resolve('customer.test') is None

    def race(name):
        catalog.challenge('customer.test')
        return (challenge['value'],)
    with pytest.raises(ValueError):
        catalog.verify_domain('customer.test', resolver=race)
    with catalog._connection(write=True) as db:
        db.execute('UPDATE domains SET expires=0 WHERE hostname=?', ('customer.test',))
    with pytest.raises(ValueError):
        catalog.verify_domain('customer.test', resolver=proof)
    assert catalog.resolve('customer.test') is None


def test_dns_txt_joins_chunks_and_checks_the_command(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, 'alias.test.\n"evlet-verification=" "token"\n"other"\n', '')
    monkeypatch.setattr(subprocess, 'run', run)
    assert dns_txt('_evlet-challenge.customer.test') == ('evlet-verification=token', 'other')
    assert calls[0][1]['timeout'] == 8 and calls[0][1]['check'] is True and calls[0][0][-1] == '_evlet-challenge.customer.test'


def test_provisioning_and_production_cookies(tmp_path):
    catalog = TenantRegistry.create(tmp_path, managed_domains=('example.test',))
    tenant = catalog.create_tenant('alpha', 'Alpha', 'alpha.example.test')
    app = provision(catalog, 'alpha', 'owner', PASSWORD)
    assert catalog.resolve('alpha.example.test') == tenant and app.business.auth.allow_setup is False
    cookie = app.business.auth.cookie('value')[1].decode()
    assert cookie.startswith('__Host-evlet_session=') and '; Secure' in cookie and 'Domain=' not in cookie
    with pytest.raises(ValueError):
        provision(catalog, 'alpha', 'other', PASSWORD)
    app.database.close()
    router = TenantApplication(catalog, tenant_app)
    # Plain HTTP is never accepted.
    assert call(router, 'alpha.example.test')[0] == 421
    events = raw_request(router, [(b'host', b'alpha.example.test:443')], scheme='https', path='/api/auth/session')
    assert events[0]['status'] == 200 and json.loads(events[1]['body'])['setup'] is False
    for built in router.stop():
        built.database.close()


def test_a_factory_cannot_share_another_tenants_database_or_storage(tenants):
    catalog, _ = tenants
    other = catalog.get('beta')
    built = []

    def shared_database(tenant):
        built.append(tenant_app(other))
        return built[-1]

    def shared_storage(tenant):
        built.append(tenant_app(tenant))
        built[-1].business.storage.root = other.files_path
        return built[-1]

    def foreign_queue(tenant):
        built.append(tenant_app(tenant))
        built[-1].business.jobs.tenant = 'other'
        return built[-1]
    for factory in (shared_database, shared_storage, foreign_queue):
        assert call(TenantApplication(catalog, factory), ALPHA)[0] == 503
    for app in built:
        app.database.close()


def test_router_shutdown_stops_each_tenant_and_refuses_later_ones(tenants):
    _, router = tenants
    login(router, 'alpha')
    login(router, 'beta')
    apps = [app for _, app in router._apps.values()]
    assert len(apps) == 2 and not any(app._stopping.is_set() for app in apps)
    assert asyncio.run(lifespan(router, 'lifespan.startup', 'lifespan.shutdown')) == ['lifespan.startup.complete', 'lifespan.shutdown.complete']
    assert all(app._stopping.is_set() for app in apps)


def test_router_stop_refuses_tenants_created_later(tenants):
    _, router = tenants
    login(router, 'alpha')
    assert [app._stopping.is_set() for app in router.stop()] == [True]
    assert call(router, BETA)[0] == 503
    assert set(router._apps) == {'alpha'} and all(app._stopping.is_set() for _, app in router._apps.values())


def test_a_cold_tenant_does_not_block_a_cached_one_and_initializes_once(tenants):
    catalog, router = tenants
    hot = router._application(catalog.get('alpha'))
    entered, release, built = gate(router, 'beta')
    with ThreadPoolExecutor(max_workers=3) as pool:
        cold = pool.submit(router._application, catalog.get('beta'))
        assert entered.wait(2)
        same = pool.submit(router._application, catalog.get('beta'))
        cached = pool.submit(router._application, catalog.get('alpha'))
        try:
            assert cached.result(timeout=2) is hot
            assert not cold.done() and not same.done()
        finally:
            release.set()
        assert cold.result(timeout=2) is same.result(timeout=2)
    assert len(built) == 1


def test_a_domain_change_during_a_cold_start_cannot_publish_a_stale_app(tenants):
    catalog, router = tenants
    entered, release, built = gate(router)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(router._application, catalog.get('alpha'))
        assert entered.wait(2)
        catalog.set_domain_active('alpha.localhost', False)
        release.set()
        with pytest.raises(ValueError, match='changed during initialization'):
            pending.result(timeout=2)
    assert not router._apps and built[0]._stopping.is_set()
    built[0].database.close()


def test_shutdown_racing_a_cold_start_drains_and_never_publishes(tenants):
    catalog, router = tenants
    entered, release, built = gate(router)

    async def run():
        pending = asyncio.create_task(router._work.run('init', router._application, catalog.get('alpha')))
        await asyncio.to_thread(entered.wait, 2)
        sent = []

        async def receive():
            return {'type': 'lifespan.shutdown'}

        async def send(event):
            sent.append(event)
        shutdown = asyncio.create_task(router({'type': 'lifespan'}, receive, send))
        await asyncio.sleep(.03)
        assert not shutdown.done()
        release.set()
        assert isinstance((await asyncio.gather(pending, return_exceptions=True))[0], Exception)
        await asyncio.wait_for(shutdown, 2)
        assert sent == [{'type': 'lifespan.shutdown.complete'}]
    try:
        asyncio.run(run())
    finally:
        release.set()
    assert not router._apps and not router._initializing and built[0]._stopping.is_set()
    built[0].database.close()


def test_a_failed_cleanup_after_initialization_still_completes_every_waiter(tenants, monkeypatch):
    catalog, router = tenants
    original = router.factory
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    closers = []

    def factory(tenant):
        app = original(tenant)
        initialize = app.initialize

        def initialize_then_wait():
            initialize()
            entered.set()
            assert release.wait(5)
        monkeypatch.setattr(app, 'initialize', initialize_then_wait)
        closers.append(app.database.close)

        def fail_close():
            raise RuntimeError('Injected cleanup failure')
        monkeypatch.setattr(app.database, 'close', fail_close)
        return app
    router.factory = factory
    tenant = catalog.get('alpha')
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            owner = pool.submit(router._application, tenant)
            assert entered.wait(2)
            pending = router._initializing['alpha']
            original_result = pending.result

            def wait_for_result(*args, **kwargs):
                waiting.set()
                return original_result(*args, **kwargs)
            monkeypatch.setattr(pending, 'result', wait_for_result)
            waiter = pool.submit(router._application, tenant)
            assert waiting.wait(2)
            catalog.set_active('alpha', False)
            release.set()
            for future in (owner, waiter):
                with pytest.raises(ValueError, match='changed during initialization'):
                    future.result(timeout=2)
            assert pending.done() and not router._initializing
    finally:
        release.set()
        for close in closers:
            close()


def test_a_lifespan_restart_rebuilds_stopped_cached_apps(tenants):
    _, router = tenants
    assert call(router, ALPHA)[0] == 200
    previous = router._apps['alpha'][1]
    assert asyncio.run(lifespan(router, 'lifespan.shutdown')) == ['lifespan.shutdown.complete']

    async def restart():
        events = iter(['lifespan.startup', 'lifespan.shutdown'])
        sent = []

        async def receive():
            return {'type': next(events)}

        async def send(event):
            sent.append(event['type'])
            if event['type'] == 'lifespan.startup.complete':
                # A new lifespan must not report success while serving only 503.
                tenant = await router._work.run('route', router.catalog.resolve, 'alpha.localhost')
                app = await router._work.run('init', router._application, tenant)
                assert app is not previous and not app._stopping.is_set() and app.database.check() is None
        await router({'type': 'lifespan'}, receive, send)
        return sent
    assert asyncio.run(restart()) == ['lifespan.startup.complete', 'lifespan.shutdown.complete']
    assert previous._stopping.is_set()
    previous.database.close()


def test_default_capacity_serves_bursts_to_a_warm_tenant(tenants, http_capacity):
    http_capacity()  # The shipped defaults, not raised test limits.
    _, router = tenants
    token = login(router, 'alpha')

    async def run():
        reads = await asyncio.gather(*(tenant_acall(router, ALPHA, path='/api/project', **token) for _ in range(20)))
        assert [status for status, _ in reads] == [200] * 20
        return await asyncio.gather(*(tenant_acall(router, ALPHA, 'POST', '/api/project', {'title': f'P{index}'}, **token) for index in range(6)))
    creates = asyncio.run(run())
    assert [status for status, _ in creates] == [201] * 6 and len({body['id'] for _, body in creates}) == 6


def test_requests_waiting_for_a_cold_tenant_hold_no_init_slot(tenants, http_capacity):
    http_capacity(init=2)
    _, router = tenants
    entered, release, _ = gate(router, 'alpha')

    async def run():
        alpha = [asyncio.create_task(tenant_acall(router, ALPHA)) for _ in range(4)]
        try:
            await asyncio.to_thread(entered.wait, 5)
            # One builder holds one init slot; the requests waiting for alpha hold none.
            assert runtime().lanes['init'].active() == 1
            assert (await asyncio.wait_for(tenant_acall(router, BETA), 5))[0] == 200
        finally:
            release.set()
        assert [status for status, _ in await asyncio.gather(*alpha)] == [200] * 4
    try:
        asyncio.run(run())
    finally:
        release.set()
    assert runtime().lanes['init'].active() == 0


@pytest.mark.slow
def test_the_worker_keeps_tenant_identity_and_skips_disabled_tenants(tenants):
    catalog, router = tenants
    apps, projects = {}, {}
    for slug in ('alpha', 'beta'):
        app = apps[slug] = tenant_app(catalog.get(slug))
        app.initialize()
        project = projects[slug] = app.database.create(Project, title=slug)
        app.database.create(ProjectTask, project=project.id, title=slug, done=True)
        with app.database.transaction() as tx:
            app.business.jobs.enqueue(tx, 'project_progress', {'project_id': project.id}, user=User(1, 'admin', 'admin'), target=(Project, project.id))
    alpha, beta = login(router, 'alpha'), login(router, 'beta')
    catalog.set_active('beta', False)
    env = {**os.environ, 'EVLET_TENANT_ROOT': str(catalog.root), 'PYTHONDONTWRITEBYTECODE': '1'}
    worker = [sys.executable, '-m', 'examples.playground.worker', '--once']
    subprocess.run(worker, env=env, check=True, capture_output=True, timeout=30, cwd=ROOT)
    assert apps['alpha'].database.get(Project, projects['alpha'].id).progress == 100
    assert apps['beta'].database.get(Project, projects['beta'].id).progress == 0
    assert apps['beta'].business.jobs.recent()[0]['state'] == 'queued'
    # Events and jobs stay in their tenant.
    assert call(router, ALPHA, path='/api/_events?cursor=0', **beta)[0] == 401
    assert call(router, ALPHA, path='/api/_jobs/1', **beta)[0] == 401
    assert call(router, ALPHA, path='/api/_events?cursor=0', **alpha)[1]['items'] == [
        {'model': 'project', 'id': str(projects['alpha'].id), 'deleted': False}]
    catalog.set_active('beta', True)
    subprocess.run(worker, env=env, check=True, capture_output=True, timeout=30, cwd=ROOT)
    assert apps['beta'].database.get(Project, projects['beta'].id).progress == 100
    assert apps['alpha'].business.jobs.recent()[0]['attempts'] == 1
    for app in apps.values():
        app.database.close()
