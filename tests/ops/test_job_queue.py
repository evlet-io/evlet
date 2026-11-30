"""The job queue on real SQLite: enqueue in the caller's transaction, claims, leases, retries and schedules."""

from concurrent.futures import ThreadPoolExecutor
import time

import pytest

from evlet import JobQueue, Task, ValidationError
from examples.playground.models import Customer, Project
from support import client
from support_ops import job

NOW = int(time.time())


def queue(app, handler, **options):
    jobs = JobQueue(app.database, [Task('work', handler, retry_delay=2)], events=app.business.events, **options)
    jobs.initialize()
    return jobs


def submit(jobs, payload=None, **options):
    with jobs.database.transaction() as tx:
        return jobs.enqueue(tx, 'work', {'value': 1} if payload is None else payload, **options)


def creates(name='done'):
    return lambda tx, context, payload: tx.create(Customer, customer_name=name)


def test_enqueue_commits_or_rolls_back_with_the_business_write(secured):
    jobs = queue(secured, lambda tx, context, payload: None)
    with pytest.raises(RuntimeError):
        with secured.database.transaction() as tx:
            project = tx.create(Project, title='rollback')
            jobs.enqueue(tx, 'work', {}, target=(Project, project.id))
            raise RuntimeError('abort')
    assert secured.database.count(Project) == 0 and jobs.claim() is None
    with secured.database.transaction() as tx:
        project = tx.create(Project, title='commit')
        receipt = jobs.enqueue(tx, 'work', {}, target=(Project, project.id))
    assert job(jobs, receipt.id)['state'] == 'queued'


def test_an_idempotency_key_returns_the_same_job_even_after_it_ran(secured):
    jobs = queue(secured, creates())
    first = submit(jobs, key='same')
    assert submit(jobs, key='same').id == first.id
    with pytest.raises(ValueError, match='already used for another job'):
        submit(jobs, {'different': True}, key='same')
    assert jobs.run_one()
    assert submit(jobs, key='same').state == 'succeeded'
    assert not jobs.run_one() and secured.database.count(Customer) == 1


def test_competing_workers_claim_a_job_once(secured):
    jobs = queue(secured, creates())
    receipt = submit(jobs)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = [claim for claim in pool.map(lambda _: jobs.claim(), range(4)) if claim]
    assert len(claims) == 1 and jobs.execute(claims[0])
    assert job(jobs, receipt.id)['attempts'] == 1 and secured.database.count(Customer) == 1


def test_an_expired_lease_is_reclaimed_and_the_old_worker_is_fenced_off(secured):
    jobs = queue(secured, creates())
    receipt = submit(jobs, run_at=NOW)
    old = jobs.claim(now=NOW, lease_seconds=1)
    restarted = queue(secured, jobs.tasks['work'].handler)
    assert restarted.claim(now=NOW) is None
    replacement = restarted.claim(now=NOW + 2)
    assert jobs.execute(old, now=NOW + 2) is False
    assert restarted.execute(replacement, now=NOW + 2)
    assert job(jobs, receipt.id)['attempts'] == 2 and secured.database.count(Customer) == 1


def test_a_failed_handler_rolls_back_and_retries_with_backoff(secured):
    def handler(tx, context, payload):
        tx.create(Customer, customer_name='committed once')
        if context.attempt == 1:
            raise RuntimeError('private error details')
    jobs = queue(secured, handler)
    receipt = submit(jobs, run_at=NOW)
    assert jobs.run_one(now=NOW)
    state = job(jobs, receipt.id)
    # The stored error is the exception type, never its message.
    assert (state['state'], state['run_at'], state['error']) == ('queued', NOW + 2, 'RuntimeError')
    assert secured.database.count(Customer) == 0
    assert not jobs.run_one(now=NOW + 1)
    assert jobs.run_one(now=NOW + 2) and secured.database.count(Customer) == 1


def test_backoff_counts_from_the_failure_not_the_run_start(secured, monkeypatch):
    elapsed = {'seconds': 0}
    real = time.monotonic
    monkeypatch.setattr(time, 'monotonic', lambda: real() + elapsed['seconds'])

    def slow_then_fail(tx, context, payload):
        elapsed['seconds'] += 100
        raise RuntimeError('remote timed out')
    jobs = queue(secured, slow_then_fail)
    receipt = submit(jobs, run_at=NOW)
    assert jobs.run_one(now=NOW)
    assert (job(jobs, receipt.id)['state'], job(jobs, receipt.id)['run_at']) == ('queued', NOW + 100 + 2)


def test_a_validation_error_fails_at_once_and_attempts_run_out_on_expired_leases(secured):
    def invalid(tx, context, payload):
        raise ValidationError({'field': 'invalid'})
    jobs = queue(secured, invalid)
    receipt = submit(jobs)
    jobs.run_one()
    assert job(jobs, receipt.id)['state'] == 'failed'
    jobs.retry(receipt.id)
    assert job(jobs, receipt.id)['attempts'] == 0
    with pytest.raises(ValueError, match='Only failed jobs'):
        jobs.retry(receipt.id)
    now = int(time.time())
    for index in range(3):
        assert jobs.claim(now=now + index * 2, lease_seconds=1)
    assert jobs.claim(now=now + 6, lease_seconds=1) is None
    assert (job(jobs, receipt.id)['state'], job(jobs, receipt.id)['error']) == ('failed', 'Worker attempts exhausted')


def test_schedules_coalesce_missed_runs_and_can_be_disabled(secured):
    jobs = queue(secured, lambda tx, context, payload: None)
    jobs.schedule('hourly', 'work', {}, every=3600, start_at=100)
    assert jobs.tick(now=99) == 0
    assert jobs.tick(now=7300) == 1 and jobs.tick(now=7300) == 0
    with jobs.database._connection() as db:
        assert db.execute('SELECT count(*) FROM evlet_jobs').fetchone()[0] == 1
        assert db.execute("SELECT next_run FROM evlet_schedules WHERE name='hourly'").fetchone()[0] == 10900
    jobs.set_schedule_active('hourly', False)
    assert jobs.tick(now=20000) == 0
    with pytest.raises(ValueError, match='Unknown schedule'):
        jobs.set_schedule_active('missing', True)
    with pytest.raises(ValueError, match='between 60 seconds and one year'):
        jobs.schedule('fast', 'work', {}, every=1)


def count_transactions(monkeypatch, database):
    opened = []
    original = database.transaction

    def counted(*args, **kwargs):
        opened.append(kwargs.get('store'))
        return original(*args, **kwargs)
    monkeypatch.setattr(database, 'transaction', counted)
    return opened


def test_an_idle_worker_only_reads(secured, monkeypatch):
    jobs = queue(secured, creates())
    jobs.schedule('later', 'work', {}, every=3600, start_at=NOW + 3600)
    submit(jobs, run_at=NOW + 3600)
    opened = count_transactions(monkeypatch, jobs.database)
    assert [jobs.run_one(now=NOW) for _ in range(5)] == [False] * 5
    assert opened == []


def test_a_due_job_runs_in_one_queue_transaction_and_its_own(secured, monkeypatch):
    jobs = queue(secured, creates())
    receipt = submit(jobs, run_at=NOW + 10)
    assert jobs.run_one(now=NOW) is False
    opened = count_transactions(monkeypatch, jobs.database)
    assert jobs.run_one(now=NOW + 10)
    assert len(opened) == 2
    assert job(jobs, receipt.id)['state'] == 'succeeded' and secured.database.count(Customer) == 1


def test_the_worker_wakes_for_a_due_schedule_and_an_expired_lease(secured):
    jobs = queue(secured, creates())
    jobs.schedule('hourly', 'work', {}, every=3600, start_at=100)
    assert jobs.run_one(now=99) is False
    assert jobs.run_one(now=100) and secured.database.count(Customer) == 1
    jobs.set_schedule_active('hourly', False)
    receipt = submit(jobs, run_at=NOW)
    assert jobs.claim(now=NOW, lease_seconds=1) and jobs.run_one(now=NOW) is False
    assert jobs.run_one(now=NOW + 2)
    assert job(jobs, receipt.id)['attempts'] == 2 and secured.database.count(Customer) == 2


def test_a_queue_refuses_another_tenant_and_inactive_work_waits(secured):
    jobs = queue(secured, creates())
    receipt = submit(jobs)
    with pytest.raises(ValueError, match='another tenant'):
        queue(secured, creates(), tenant='other')
    assert not jobs.run_one(active=lambda: False)
    assert job(jobs, receipt.id)['state'] == 'queued'
    assert not jobs.execute(jobs.claim(), active=lambda: False)
    assert secured.database.count(Customer) == 0


@pytest.mark.parametrize('options, message', [
    ({'tasks': [Task('work', print), Task('work', print)]}, 'Invalid or duplicate task'),
    ({'tasks': [Task('work', print, max_attempts=11)]}, 'Invalid or duplicate task'),
    ({'tasks': [Task('work', print, external=1)]}, 'external mode must be a boolean'),
    ({'tenant': 'Bad Tenant'}, 'explicit tenant slug'),
])
def test_queue_options_are_checked(secured, options, message):
    with pytest.raises(ValueError, match=message):
        JobQueue(secured.database, options.get('tasks', []), tenant=options.get('tenant', 'local'))


@pytest.mark.parametrize('payload, options, message', [
    ([], {}, 'JSON object'),
    ({'x': 'y' * 17000}, {}, 'exceeds 16 KiB'),
    ({}, {'key': ''}, 'idempotency key'),
    ({}, {'system_role': 'owner'}, 'explicit supported role'),
])
def test_enqueue_checks_its_arguments(secured, payload, options, message):
    jobs = queue(secured, creates())
    with pytest.raises(ValueError, match=message):
        submit(jobs, payload, **options)
    with pytest.raises(ValueError, match='Register the task'):
        with jobs.database.transaction() as tx:
            jobs.enqueue(tx, 'missing', {})


def test_a_queued_job_checks_its_actor_again_and_its_status_is_private(secured):
    editor = client(secured, 'editor')
    project = editor('POST', '/api/project', {'title': 'Job', 'children': {'tasks': [{'title': 'Done', 'done': True}]}})[1]
    status, response, _ = editor('POST', f"/api/project/{project['id']}/actions/refresh_progress", {})
    # A document's action answers its record, with the queued job as _job.
    assert status == 200
    job_id = response['_job']['id']
    assert editor('GET', f'/api/_jobs/{job_id}')[1]['state'] == 'queued'
    assert client(secured, 'viewer')('GET', f'/api/_jobs/{job_id}')[0] == 404
    with secured.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_users SET role='viewer' WHERE username='editor'")
    secured.business.jobs.run_one()
    assert job(secured.business.jobs, job_id)['state'] == 'failed'
    assert secured.database.get(Project, project['id']).progress == 0


def test_a_project_job_updates_the_record_and_hides_its_payload(secured):
    admin = client(secured)
    project = admin('POST', '/api/project', {'title': 'Job', 'children': {'tasks': [{'title': 'Done', 'done': True}, {'title': 'Pending'}]}})[1]
    response = admin('POST', f"/api/project/{project['id']}/actions/refresh_progress", {})[1]
    assert secured.business.jobs.run_one()
    assert secured.database.get(Project, project['id']).progress == 50
    status = admin('GET', f"/api/_jobs/{response['_job']['id']}")[1]
    assert status['state'] == 'succeeded' and 'payload' not in status and 'actor' not in status
