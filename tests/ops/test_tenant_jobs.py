"""Tenant jobs run inside the API process: each active tenant's job steps share its write queue with requests."""

import asyncio
import time

import pytest

from evlet import Task, TenantApplication, TenantRegistry, User
from evlet.deployment import deployment_files
from examples.playground.models import Project, ProjectTask
from examples.playground.tenants import tenant_app
from support import PASSWORD
from support_ops import Lifespan, asgi_call, until


@pytest.fixture
def catalog(tmp_path, hashed):
    catalog = TenantRegistry.create(tmp_path / 'tenants', development=True)
    for slug in ('alpha', 'beta'):
        tenant = catalog.create_tenant(slug, slug.title(), f'{slug}.localhost')
        tenant.database_path.parent.mkdir(parents=True)
        tenant.database_path.touch()
        app = tenant_app(tenant)
        app.initialize()
        with app.database.transaction() as tx:
            tx.connection.execute('INSERT INTO evlet_users(username,password,role) VALUES (?,?,?) '
                                  'ON CONFLICT(username) DO UPDATE SET password=excluded.password', ('admin', hashed, 'admin'))
        app.database.close()
        catalog.set_active(slug, True)
    return catalog


def queue_progress(catalog, slug, count=1):
    """Queue one project_progress job per new project; returns the tenant app and the projects."""
    app = tenant_app(catalog.get(slug))
    app.initialize()
    projects = []
    for number in range(count):
        project = app.database.create(Project, title=f'{slug} {number}')
        app.database.create(ProjectTask, project=project.id, title='done', done=True)
        with app.database.transaction() as tx:
            app.business.jobs.enqueue(tx, 'project_progress', {'project_id': project.id}, user=User(1, 'admin', 'admin'),
                                      target=(Project, project.id))
        projects.append(project)
    return app, projects


def test_queued_jobs_run_in_the_api_process_for_active_tenants_only(catalog):
    alpha, alpha_projects = queue_progress(catalog, 'alpha', count=2)
    beta, _ = queue_progress(catalog, 'beta')
    catalog.set_active('beta', False)
    router = TenantApplication(catalog, tenant_app, jobs=True)

    async def run():
        async with Lifespan(router):
            # One job per tenant per pass: alpha's second job runs on a later pass, after beta was passed over.
            await until(lambda: all(alpha.database.get(Project, project.id).progress == 100 for project in alpha_projects))
            assert beta.business.jobs.recent()[0]['state'] == 'queued'
        assert router._worker is None
    try:
        asyncio.run(run())
    finally:
        alpha.database.close()
        beta.database.close()


def test_tenant_jobs_follow_the_environment_unless_given(tmp_path, monkeypatch):
    catalog = TenantRegistry.create(tmp_path / 'tenants', development=True)
    monkeypatch.delenv('EVLET_TENANT_JOBS', raising=False)
    assert TenantApplication(catalog, tenant_app).jobs is False
    monkeypatch.setenv('EVLET_TENANT_JOBS', '1')
    assert TenantApplication(catalog, tenant_app).jobs is True
    assert TenantApplication(catalog, tenant_app, jobs=False).jobs is False
    with pytest.raises(ValueError):
        TenantApplication(catalog, tenant_app, jobs='yes')


def test_long_job_steps_and_api_saves_share_the_write_queue_without_busy_errors(catalog):
    steps = []

    def slow(tx, job, payload):
        # Holds the tenant's write turn, as a heavy job step would.
        tx.update(Project, payload['project_id'], progress=payload['n'])
        time.sleep(0.15)
        steps.append(payload['n'])

    def factory(tenant):
        app = tenant_app(tenant)
        app.business.jobs.tasks['slow'] = Task('slow', slow, max_attempts=1)
        return app
    setup, [project] = queue_progress(catalog, 'alpha')
    setup.business.jobs.tasks['slow'] = Task('slow', slow, max_attempts=1)
    with setup.database.transaction() as tx:
        for n in range(1, 5):
            setup.business.jobs.enqueue(tx, 'slow', {'project_id': project.id, 'n': n}, user=User(1, 'admin', 'admin'),
                                        target=(Project, project.id))
    router = TenantApplication(catalog, factory, jobs=True)
    host = 'alpha.localhost:8000'

    async def run():
        async with Lifespan(router):
            status, session, headers = await asgi_call(router, host, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})
            assert status == 200
            auth = {'cookie': headers[b'set-cookie'].decode().split(';')[0], 'csrf': session['csrf']}
            await until(lambda: bool(steps))
            saves = await asyncio.gather(*(asgi_call(router, host, 'POST', '/api/project', {'title': f'save {n}'}, **auth) for n in range(8)))
            assert [status for status, _, _ in saves] == [201] * 8, saves
            await until(lambda: len(steps) == 4)
    try:
        asyncio.run(run())
        assert {row['state'] for row in setup.business.jobs.recent()} == {'succeeded'} and sorted(steps) == [1, 2, 3, 4]
    finally:
        setup.database.close()


def test_the_generated_api_unit_runs_jobs_and_a_separate_worker_is_opt_in():
    files = deployment_files(['app.example.com'])
    assert set(files) == {'Caddyfile', 'evlet.service'}
    assert 'Environment=EVLET_TENANT_JOBS=1' in files['evlet.service'] and '--workers 1' in files['evlet.service']
    split = deployment_files(['app.example.com'], separate_worker=True)
    assert 'Environment=EVLET_TENANT_JOBS=0' in split['evlet.service']
    assert ' -m examples.playground.worker' in split['evlet-worker.service'] and 'uvicorn' not in split['evlet-worker.service']
