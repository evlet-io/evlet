"""Progress reports and resumable steps for long jobs (docs/jobs-realtime.md)."""

import time

import pytest

from evlet import JobQueue, Task, User
from evlet.jobs import LEASE, encode_checkpoint, progress_text, table
from examples.playground.models import Customer, PointBalance, PointMove
from support import client
from support_ops import job, progress


def queue(app, handler, **options):
    jobs = JobQueue(app.database, [Task('rebuild', handler, retry_delay=2, **options)], events=app.business.events)
    jobs.initialize()
    return jobs


def submit(jobs, **options):
    with jobs.database.transaction() as tx:
        return jobs.enqueue(tx, 'rebuild', {'batch': 2}, **options)


def stepper(log, fail=None):
    """Write one Customer per item, payload['batch'] per step, up to six; the checkpoint is the next index."""
    def handler(tx, job, payload):
        start = job.checkpoint or 0
        log.append((job.attempt, start))
        end = min(start + payload['batch'], 6)
        for index in range(start, end):
            tx.create(Customer, customer_name=f'Row {index}')
        job.progress(end, 6, f'Rows {start} to {end - 1}')
        if fail and fail(job, start):
            raise RuntimeError('Stopped mid step')
        return end if end < 6 else None
    return handler


def stop_after(steps):
    """An active() check that lets run_one start and then run `steps` steps."""
    checks = iter([True] * (steps + 1))
    return lambda: next(checks, False)


def names(app):
    return sorted(customer.customer_name for customer in app.database.list(Customer, limit=100))


ALL_ROWS = [f'Row {index}' for index in range(6)]


def test_a_resumable_task_commits_each_step_with_its_progress(secured):
    log = []
    jobs = queue(secured, stepper(log), resumable=True)
    receipt = submit(jobs)
    assert jobs.run_one()
    assert log == [(1, 0), (1, 2), (1, 4)] and names(secured) == ALL_ROWS
    assert job(jobs, receipt.id)['state'] == 'succeeded'
    saved = progress(jobs, receipt.id)
    assert (saved['done'], saved['total'], saved['message'], saved['checkpoint']) == (6, 6, 'Rows 4 to 5', None)
    assert table(jobs.recent()).splitlines()[1].split() == [
        f'#{receipt.id}', 'rebuild', 'succeeded', '1', '6', 'of', '6', '(100%)', 'Rows', '4', 'to', '5']


def test_a_stopped_job_resumes_from_its_last_committed_checkpoint(secured):
    log = []
    jobs = queue(secured, stepper(log), resumable=True)
    receipt = submit(jobs)
    assert jobs.run_one(active=stop_after(2)) is True
    stopped = job(jobs, receipt.id)
    assert (stopped['state'], stopped['attempts'], stopped['lease']) == ('queued', 0, None)
    assert names(secured) == ALL_ROWS[:4]
    saved = progress(jobs, receipt.id)
    assert (saved['done'], saved['total'], saved['checkpoint']) == (4, 6, '4')
    assert queue(secured, stepper(log), resumable=True).run_one()
    assert log == [(1, 0), (1, 2), (1, 4)] and names(secured) == ALL_ROWS
    assert job(jobs, receipt.id)['state'] == 'succeeded'


def test_a_failed_step_rolls_back_alone_and_the_retry_resumes(secured):
    log = []
    jobs = queue(secured, stepper(log, fail=lambda job, start: job.attempt == 1 and start == 4), resumable=True)
    receipt = submit(jobs)
    assert jobs.run_one(now=int(time.time()))
    failed = job(jobs, receipt.id)
    assert (failed['state'], failed['error']) == ('queued', 'RuntimeError')
    assert names(secured) == ALL_ROWS[:4] and progress(jobs, receipt.id)['done'] == 4
    assert jobs.run_one(now=failed['run_at'])
    assert log == [(1, 0), (1, 2), (1, 4), (2, 4)] and names(secured) == ALL_ROWS


def test_a_manual_retry_of_a_failed_job_resumes_too(secured):
    log = []
    jobs = queue(secured, stepper(log, fail=lambda job, start: start == 2 and job.attempt < 3), resumable=True, max_attempts=1)
    receipt = submit(jobs)
    assert jobs.run_one() and job(jobs, receipt.id)['state'] == 'failed'
    jobs.retry(receipt.id)
    with jobs.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_jobs SET max_attempts=3, attempts=2 WHERE id=?', (receipt.id,))
    assert jobs.run_one()
    assert log[0] == (1, 0) and log[-2:] == [(3, 2), (3, 4)] and names(secured) == ALL_ROWS


def test_each_step_renews_the_lease_and_a_crashed_worker_is_resumed(secured):
    seen = []

    def handler(tx, job, payload):
        seen.append(tx.connection.execute('SELECT lease_until FROM evlet_jobs WHERE id=?', (job.id,)).fetchone()[0])
        start = job.checkpoint or 0
        tx.create(Customer, customer_name=f'Row {start}')
        job.progress(start + 1, 3)
        if start == 1 and job.attempt == 1:
            raise SystemExit  # The process dies: not handled as a job failure.
        return start + 1 if start < 2 else None
    jobs = queue(secured, handler, resumable=True)
    receipt = submit(jobs)
    now = int(time.time())
    claim = jobs.claim(now=now, lease_seconds=5)
    with pytest.raises(SystemExit):
        jobs.execute(claim, now=now)
    assert seen[0] == now + 5 and seen[1] >= now + LEASE
    assert job(jobs, receipt.id)['state'] == 'running' and names(secured) == ['Row 0']
    assert jobs.claim(now=now + 6) is None
    assert jobs.run_one(now=seen[1])
    assert names(secured) == ['Row 0', 'Row 1', 'Row 2'] and job(jobs, receipt.id)['attempts'] == 2


def test_plain_and_external_tasks_report_progress(secured):
    def plain(tx, job, payload):
        job.progress(1, 2, 'Half way')
        job.progress(2, 2)
    jobs = queue(secured, plain)
    receipt = submit(jobs)
    assert jobs.run_one()
    saved = progress(jobs, receipt.id)
    assert (saved['done'], saved['total'], saved['message']) == (2, 2, '')

    seen = []

    def external(job, payload):
        job.progress(3, None, 'Sent 3')
        # Saved at once, outside any transaction of the task.
        seen.append(progress(jobs, job.id)['done'])
    jobs = queue(secured, external, external=True)
    submit(jobs)
    assert jobs.run_one() and seen == [3]
    assert progress_text(3, None, 'Sent 3') == '3 Sent 3' and progress_text(None, None) == ''
    assert table([]) == 'No jobs'


def test_job_status_shows_progress_but_never_the_checkpoint(secured):
    jobs = queue(secured, stepper([]), resumable=True)
    secured.business.jobs = jobs
    admin = client(secured)
    with secured.database._connection() as db:
        user_id = db.execute("SELECT id FROM evlet_users WHERE username='admin'").fetchone()[0]
    receipt = submit(jobs, user=User(user_id, 'admin', 'admin'))
    status, data, _ = admin('GET', f'/api/_jobs/{receipt.id}')
    assert status == 200 and data['progress'] is None
    jobs.run_one(active=stop_after(1))
    data = admin('GET', f'/api/_jobs/{receipt.id}')[1]
    assert data['state'] == 'queued' and data['progress'] == {'done': 2, 'total': 6, 'message': 'Rows 0 to 1'}
    assert 'checkpoint' not in str(data)


@pytest.mark.parametrize('args', [[-1], [3, 2], [1.5], [1, None, 'x' * 201], [True]])
def test_invalid_progress_fails_the_job(secured, args):
    def bad(tx, job, payload):
        job.progress(*payload['args'])
    jobs = queue(secured, bad)
    with jobs.database.transaction() as tx:
        receipt = jobs.enqueue(tx, 'rebuild', {'args': args})
    assert jobs.run_one() and job(jobs, receipt.id)['error'] == 'ValueError'


def test_task_options_and_checkpoints_are_checked(database):
    with pytest.raises(ValueError, match='cannot be external'):
        JobQueue(database, [Task('both', lambda job, payload: None, external=True, resumable=True)])
    with pytest.raises(ValueError, match='boolean flag'):
        JobQueue(database, [Task('flag', lambda tx, job, payload: None, resumable=1)])
    for value in ('x' * 16384, float('nan')):
        with pytest.raises(ValueError):
            encode_checkpoint(value)


def test_the_playground_rebuilds_points_balances_in_steps(secured, monkeypatch):
    from examples.playground import app as playground
    monkeypatch.setattr(playground, 'REBUILD_BATCH', 2)
    with secured.database.transaction() as tx:
        ids = [tx.create(Customer, customer_name=f'Customer {index}').id for index in range(5)]
        for customer, points in zip(ids, (10, 20, 0, 5, 7)):
            if points:
                tx.create(PointMove, customer=customer, on_date='2026-11-08', reason='Opening', points=points)
                tx.create(PointMove, customer=customer, on_date='2026-11-08', reason='Spent', points=-1)
        tx.create(PointBalance, customer=ids[0], points=999)  # A wrong cached total the rebuild corrects.
    jobs = secured.business.jobs
    with secured.database.transaction() as tx:
        receipt = jobs.enqueue(tx, 'rebuild_points', {})
    jobs.run_one(active=stop_after(2))
    assert job(jobs, receipt.id)['state'] == 'queued' and progress(jobs, receipt.id)['done'] == 4
    jobs.run_one()
    balances = {row.customer: row.points for row in secured.database.list(PointBalance, limit=100)}
    assert balances == {ids[0]: 9, ids[1]: 19, ids[3]: 4, ids[4]: 6}
    saved = progress(jobs, receipt.id)
    assert (job(jobs, receipt.id)['state'], saved['done'], saved['total']) == ('succeeded', 5, 5)


def test_evlet_jobs_list_prints_progress(secured, tmp_path, monkeypatch, capsys):
    from evlet.cli import jobs as command
    from evlet.cli.main import main
    jobs = queue(secured, stepper([]), resumable=True)
    secured.business.jobs = jobs
    receipt = submit(jobs)
    jobs.run_one(active=stop_after(1))
    root = tmp_path / 'project'
    for name in ('apps', 'instances/acme'):
        (root / name).mkdir(parents=True)
    monkeypatch.setattr(command, 'load_runtime', lambda project, name: secured if (project, name) == (root, 'acme') else None)
    main(['jobs', 'list', '--instance', 'acme', '--project', str(root)])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ['Job', 'Task', 'State', 'Attempts', 'Progress']
    assert lines[1].split() == [f'#{receipt.id}', 'rebuild', 'queued', '0', '2', 'of', '6', '(33%)', 'Rows', '0', 'to', '1']
