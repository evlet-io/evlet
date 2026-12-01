"""A job claim that never ran its handler, cancelled or blocked by a busy database, keeps the job and its attempt."""

from dataclasses import replace
import threading

import evlet.jobs as jobs_module
from evlet import JobQueue, Task


def queue(app, handler):
    jobs = JobQueue(app.database, [Task('work', handler, retry_delay=2)], events=app.business.events)
    jobs.initialize()
    return jobs


def submit(jobs):
    with jobs.database.transaction() as tx:
        return jobs.enqueue(tx, 'work', {'value': 1})


def row(jobs, job_id):
    with jobs.database._connection() as db:
        return dict(db.execute('SELECT * FROM evlet_jobs WHERE id=?', (job_id,)).fetchone())


def test_a_cancelled_claim_returns_its_attempt_even_for_a_one_attempt_task(secured):
    jobs = queue(secured, lambda tx, context, payload: None)
    jobs.tasks['work'] = replace(jobs.tasks['work'], max_attempts=1)
    receipt = submit(jobs)
    assert not jobs.execute(jobs.claim(), active=lambda: False)
    assert (row(jobs, receipt.id)['state'], row(jobs, receipt.id)['attempts']) == ('queued', 0)
    assert jobs.run_one()
    assert row(jobs, receipt.id)['state'] == 'succeeded'


def test_a_busy_database_before_the_handler_keeps_the_job_and_its_attempt(secured, monkeypatch):
    from contextlib import contextmanager
    calls = []
    jobs = queue(secured, lambda tx, context, payload: calls.append(context.attempt))
    receipt = submit(jobs)
    claim = jobs.claim()
    original = jobs.database._connection

    @contextmanager
    def short_wait():
        with original() as connection:
            connection.execute('PRAGMA busy_timeout=10')
            yield connection
    monkeypatch.setattr(jobs.database, '_connection', short_wait)
    locked, done = threading.Event(), threading.Event()

    def writer():
        with original() as connection:
            connection.execute('BEGIN IMMEDIATE')
            locked.set()
            assert done.wait(5)
            connection.commit()
    blocker = threading.Thread(target=writer)
    report = jobs_module.logger.exception

    def logged(*args, **kwargs):
        # The failure is reported before the claim is given back: free the database for that write.
        done.set()
        blocker.join(5)
        report(*args, **kwargs)
    monkeypatch.setattr(jobs_module.logger, 'exception', logged)
    blocker.start()
    try:
        assert locked.wait(2)
        assert not jobs.execute(claim)
    finally:
        done.set()
        blocker.join(5)
    assert calls == []
    state = row(jobs, receipt.id)
    assert state['state'] == 'queued' and state['attempts'] == 0
    assert jobs.run_one(now=state['run_at'])
    assert calls == [1]
