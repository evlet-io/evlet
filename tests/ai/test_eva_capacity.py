"""Eva capacity and Stop: places held until a worker really exits, cost holds, approvals while busy, and late work never done."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import threading
import time

import pytest

from evlet import qb
from evlet.eva import Eva, QuotaError
from evlet.tools import ApprovalNeeded
from support import client
from support_ai import NEVER, Blocked, Script, ask, call, make_eva, run_row, send, setting, user_id, wait_all


def limited(app, **limits):
    worker = app.business.eva
    worker.ai = replace(worker.ai, **limits)
    return worker


@pytest.fixture
def blocked(tmp_path, monkeypatch, hashed):
    """(app, provider): Eva whose provider waits for provider.release, one run at a time and one per person."""
    provider = Blocked()
    app = make_eva(tmp_path, monkeypatch, hashed, provider)
    limited(app, max_concurrent_runs=1, max_runs_per_user=1)
    yield app, provider
    provider.release.set()
    wait_all(app.business.eva)


def test_a_stopped_run_holds_its_place_until_the_worker_exits(blocked):
    app, provider = blocked
    person = client(app, 'editor')
    conversation, response = send(person)
    run = response[1]['run']['id']
    assert response[0] == 202 and provider.entered.wait(5)
    # The worker is alive: Stop flags it, and the run stays running (and counted) until the worker stops.
    assert person('POST', f'/api/_eva/runs/{run}/cancel', {})[1]['status'] == 'stopping'
    assert run_row(app, run)['status'] == 'running' and run_row(app, run)['cancel'] == 1
    # Stop and Send cannot stack a second worker on this chat, nor take a second place.
    assert person('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'Again'})[0] == 409
    assert send(person)[1][0] == 429
    # A second serving process on the same database sees the place taken too.
    with app.database.transaction() as tx:
        assert not Eva(app.business, app.business.eva.ai).admit(tx.connection, user_id(app, 'editor'))
    provider.release.set()
    app.business.eva.wait(run)
    assert provider.closed.is_set() and run_row(app, run)['status'] == 'cancelled'
    with app.database._connection() as connection:
        assert connection.run(qb.select('evlet_eva_events', qb.count()).where(run_id=run, type='run.completed')).value() == 0
    assert send(person)[1][0] == 202


def test_an_expired_cost_hold_stays_until_the_provider_call_ends(blocked):
    app, provider = blocked
    limit = {'amount': 1, 'unit': 'requests', 'period': 'day'}
    setting(app, 'eva.user_limit', limit)
    app.business.controls.refresh()
    worker = app.business.eva
    person = client(app, 'editor')
    run = send(person)[1][1]['run']['id']
    assert provider.entered.wait(5)
    owner = run_row(app, run)['user_id']
    with app.database.transaction(store='eva') as tx:
        before = worker.used(tx.connection, 'person', limit, owner, int(time.time()))
        tx.connection.run(qb.update('evlet_eva_reservations', expires_at=0).where(user_id=owner))
        after = worker.used(tx.connection, 'person', limit, owner, int(time.time()))
    assert before[1] == 1 and after[1] == 1
    with pytest.raises(QuotaError):
        worker.reserve(owner, 'eva', check_only=True, model='Standard')
    assert person('POST', f'/api/_eva/runs/{run}/cancel', {})[1]['status'] == 'stopping'
    with pytest.raises(QuotaError):
        worker.reserve(owner, 'eva', check_only=True, model='Standard')
    provider.release.set()
    worker.wait(run)
    assert run_row(app, run)['status'] == 'cancelled'
    with app.database._connection() as connection:
        spent, held, _ = worker.used(connection, 'person', limit, owner, int(time.time()))
    # A cancelled request was sent, so it counts; its usage is estimated.
    assert spent == 1 and held == 0


def test_stop_answers_while_another_writer_holds_the_main_database(blocked):
    app, provider = blocked
    person = client(app, 'editor')
    run = send(person)[1][1]['run']['id']
    assert provider.entered.wait(5)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with app.database.transaction() as tx:
            tx.connection.run(qb.update('evlet_users', active=1).where(username='editor'))
            result = pool.submit(person, 'POST', f'/api/_eva/runs/{run}/cancel', {}).result(timeout=3)
            assert run_row(app, run)['cancel'] == 1
    assert result[0] == 200 and result[1]['status'] == 'stopping'
    provider.release.set()
    app.business.eva.wait(run)
    assert run_row(app, run)['status'] == 'cancelled'


def test_one_person_cannot_take_another_persons_capacity(blocked):
    app, provider = blocked
    limited(app, max_concurrent_runs=2, max_runs_per_user=1)
    editor, admin = client(app, 'editor'), client(app)
    first = send(editor)[1]
    assert first[0] == 202 and provider.entered.wait(3)
    assert send(editor)[1][0] == 429
    assert send(admin)[1][0] == 202
    assert send(client(app, 'viewer'))[1][0] == 429
    assert editor('GET', '/api/project')[0] == 200


def test_default_limits_cap_neither_people_nor_scheduled_tasks(tmp_path, monkeypatch, hashed):
    provider = Blocked()
    app = make_eva(tmp_path, monkeypatch, hashed, provider)
    people = [client(app, role) for role in ('admin', 'editor', 'viewer')]
    job = None
    try:
        for person in people * 2:
            assert send(person)[1][0] == 202
        task = people[1]('POST', '/api/_eva/tasks', {'name': 'Unbounded task', 'instructions': 'Read', 'cron': '0 9 * * 1', 'timezone': 'Asia/Dubai'})[1]
        assert people[1]('POST', f"/api/_eva/tasks/{task['id']}/run", {})[0] == 202
        job = threading.Thread(target=app.business.jobs.run_one)
        job.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with app.database._connection() as connection:
                running = connection.run(qb.select('evlet_eva_runs', qb.count()).where(status='running')).value()
            if running == 7:
                break
            time.sleep(0.01)
        assert running == 7
    finally:
        provider.release.set()
        if job:
            job.join(10)
        wait_all(app.business.eva)
    with app.database._connection() as connection:
        assert connection.run(qb.select('evlet_eva_task_runs', 'status').where(task_id=task['id'])).value() == 'done'


def test_a_silent_run_without_a_worker_is_reclaimed_and_late_execution_does_nothing(tmp_path, monkeypatch, hashed):
    script = Script()
    app = make_eva(tmp_path, monkeypatch, hashed, script)
    worker = limited(app, max_concurrent_runs=1, max_runs_per_user=1)
    person = client(app, 'editor')
    with monkeypatch.context() as patch:
        patch.setattr(worker, 'spawn', lambda run: None)
        run = send(person, 'Delayed')[1][1]['run']['id']
        with app.database.transaction() as tx:
            assert not worker.admit(tx.connection, user_id(app, 'editor'))
    with app.database.transaction(store='eva') as tx:
        tx.connection.run(qb.update('evlet_eva_runs', updated_at=int(time.time()) - 601).where(id=run))
    with app.database.transaction(store='eva') as tx:
        assert worker.admit(tx.connection, user_id(app, 'editor'))
    assert run_row(app, run)['status'] == 'failed'
    worker.execute(run)
    assert script.requests == []


def test_stop_before_the_thread_starts_frees_the_place_and_blocks_late_execution(tmp_path, monkeypatch, hashed):
    script = Script()
    app = make_eva(tmp_path, monkeypatch, hashed, script)
    worker = limited(app, max_concurrent_runs=1, max_runs_per_user=1)
    person = client(app, 'editor')
    with monkeypatch.context() as patch:
        patch.setattr(worker, 'spawn', lambda run: None)
        conversation, response = send(person, 'Not started')
    run = response[1]['run']['id']
    # No worker reads the flag, so Stop closes the run at once.
    assert person('POST', f'/api/_eva/runs/{run}/cancel', {})[1]['status'] == 'cancelled'
    assert run_row(app, run)['status'] == 'cancelled'
    worker.execute(run)
    assert script.requests == []
    following = send(person, 'Next', conversation)[1]
    assert following[0] == 202
    worker.wait(following[1]['run']['id'])
    assert len(script.requests) == 1


def test_a_run_keeps_its_place_while_the_provider_stream_closes(tmp_path, monkeypatch, hashed):
    closing, finish = threading.Event(), threading.Event()

    class Stream:
        def __init__(self):
            self.items = iter([('text', 'Quick answer')])

        def __iter__(self):
            return self

        def __next__(self):
            return next(self.items)

        def close(self):
            closing.set()
            assert finish.wait(10)

    class Provider:
        def stream(self, request):
            return Stream()
    app = make_eva(tmp_path, monkeypatch, hashed, Provider())
    worker = limited(app, max_concurrent_runs=1)
    person = client(app, 'editor')
    conversation, response = send(person, 'Hello')
    run = response[1]['run']['id']
    try:
        assert closing.wait(5)
        assert run_row(app, run)['status'] == 'running'
        assert send(person, 'Second')[1][0] == 429
    finally:
        finish.set()
        worker.wait(run, 10)
    assert run_row(app, run)['status'] == 'completed'
    assert send(person, 'Second', conversation)[1][0] == 202
    wait_all(worker)


def test_a_cancelled_approval_cannot_resume_or_authorize_a_later_run(eva):
    app, script = eva
    setting(app, 'eva.confirm', {**NEVER, 'create': 'ask'})
    script.turns = [[call('create_record', model='project', values={'title': 'Needs a new approval'})]]
    person = client(app, 'editor')
    _, run, stored = ask(app, person, 'Create')
    approval = stored['runs'][0]['activities'][0]['approval']['id']
    with ThreadPoolExecutor(max_workers=1) as pool:
        with app.database.transaction() as tx:
            tx.connection.run(qb.update('evlet_users', active=1).where(username='editor'))
            result = pool.submit(person, 'POST', f'/api/_eva/runs/{run}/cancel', {}).result(timeout=3)
            assert result[0] == 200 and run_row(app, run)['status'] == 'cancelled'
    assert person('POST', f'/api/_tools/approvals/{approval}', {'approve': True})[0] == 409
    assert person('GET', '/api/_eva')[1]['pending_approvals'] == 0
    assert person('GET', '/api/_tools/approvals')[1]['items'][0]['status'] == 'declined'
    # Even a stale approved row cannot carry consent over to another run.
    with app.database.transaction() as tx:
        tx.connection.run(qb.update('evlet_tool_approvals', status='approved').where(id=approval))
    script.turns = [[call('create_record', model='project', values={'title': 'Needs a new approval'})]]
    stored = ask(app, person, 'Create again')[2]
    assert stored['runs'][0]['status'] == 'awaiting_approval' and stored['runs'][0]['activities'][0]['approval']['id'] != approval
    assert person('GET', '/api/project')[1]['total'] == 0


@pytest.fixture
def busy(eva):
    """A run waiting for approval, and a second run holding Eva's only place until release is set."""
    app, script = eva
    worker = limited(app, max_concurrent_runs=1, max_runs_per_user=1)
    setting(app, 'eva.confirm', {**NEVER, 'create': 'ask'})
    person = client(app, 'editor')
    script.turns = [[call('create_record', model='project', values={'title': 'Waiting'})]]
    _, waiting, stored = ask(app, person, 'Create')
    approval = stored['runs'][0]['activities'][0]['approval']['id']
    entered, release = threading.Event(), threading.Event()
    script.before[2] = lambda: entered.set() or release.wait(10)
    running = send(person)[1][1]['run']['id']
    assert entered.wait(3)
    yield Busy(app, script, person, worker, waiting, approval, running, release)
    release.set()
    wait_all(worker)


class Busy:
    def __init__(self, app, script, person, worker, waiting, approval, running, release):
        self.app, self.script, self.person, self.worker = app, script, person, worker
        self.waiting, self.approval, self.running, self.release = waiting, approval, running, release

    def free(self):
        self.release.set()
        self.worker.wait(self.running)
        self.worker.wait(self.waiting)


def test_an_approval_while_eva_is_full_waits_for_a_place_and_scheduled_runs_are_skipped(busy):
    app, person = busy.app, busy.person
    assert person('POST', f'/api/_tools/approvals/{busy.approval}', {'approve': True})[0] == 200
    with app.database._connection() as connection:
        assert connection.run(qb.select('evlet_tool_approvals', 'status').where(id=busy.approval)).value() == 'approved'
    assert run_row(app, busy.waiting)['status'] == 'awaiting_approval'
    assert person('GET', f'/api/_eva/runs/{busy.waiting}/events')[1]['status'] == 'awaiting_approval'
    assert person('GET', '/api/project?q=Waiting')[1]['total'] == 0
    task = person('POST', '/api/_eva/tasks', {'name': 'Busy task', 'instructions': 'Read projects', 'cron': '0 9 * * 1', 'timezone': 'Asia/Dubai'})[1]
    assert person('POST', f"/api/_eva/tasks/{task['id']}/run", {})[0] == 202
    assert app.business.jobs.run_one()
    with app.database._connection() as connection:
        row = connection.run(qb.select('evlet_eva_task_runs').where(task_id=task['id'])).one()
    assert row['status'] == 'skipped' and 'busy' in row['error'] and len(busy.script.requests) == 2
    # The busy run's end frees the place: the answered run carries on by itself.
    busy.free()
    assert run_row(app, busy.waiting)['status'] == 'completed'
    assert person('GET', '/api/project?q=Waiting')[1]['total'] == 1
    assert person('POST', f'/api/_tools/approvals/{busy.approval}', {'approve': True})[0] == 409


def test_declining_is_never_refused_for_capacity(busy):
    assert busy.person('POST', f'/api/_tools/approvals/{busy.approval}', {'approve': False})[0] == 200
    assert run_row(busy.app, busy.waiting)['status'] == 'awaiting_approval'
    busy.free()
    assert run_row(busy.app, busy.waiting)['status'] == 'completed'
    replies = [item for item in busy.script.requests[-1]['messages'] if item['role'] == 'tool']
    assert 'declined' in replies[-1]['content']
    assert busy.person('GET', '/api/project?q=Waiting')[1]['total'] == 0


def test_an_answered_run_waiting_for_a_place_can_still_be_stopped(busy):
    person = busy.person
    assert person('POST', f'/api/_tools/approvals/{busy.approval}', {'approve': True})[0] == 200
    assert person('POST', f'/api/_eva/runs/{busy.waiting}/cancel', {})[1]['status'] == 'cancelled'
    busy.free()
    assert run_row(busy.app, busy.waiting)['status'] == 'cancelled'
    assert person('GET', '/api/project?q=Waiting')[1]['total'] == 0


def test_stop_during_a_write_reports_the_write_and_then_stops(eva, monkeypatch):
    app, script = eva
    setting(app, 'eva.confirm', NEVER)
    script.turns = [[call('create_record', model='project', values={'title': 'Committed write'}), call('list_records', model='project')]]
    entered, release = threading.Event(), threading.Event()
    execute, ran = app.business.tools.execute, []

    def slow(user, name, *args, **kwargs):
        ran.append(name)
        if name == 'create_record':
            entered.set()
            assert release.wait(10)
        return execute(user, name, *args, **kwargs)
    monkeypatch.setattr(app.business.tools, 'execute', slow)
    person = client(app, 'editor')
    conversation, response = send(person)
    run = response[1]['run']['id']
    try:
        assert entered.wait(3)
        assert person('POST', f'/api/_eva/runs/{run}/cancel', {})[1]['status'] == 'stopping'
        assert run_row(app, run)['status'] == 'running'
        assert person('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'Again'})[0] == 409
    finally:
        release.set()
        app.business.eva.wait(run)
    assert run_row(app, run)['status'] == 'cancelled' and ran == ['create_record']
    assert person('GET', '/api/project?q=Committed')[1]['total'] == 1
    with app.database._connection() as connection:
        kinds = [row[0] for row in connection.run(qb.select('evlet_eva_events', 'type').where(run_id=run).order_by('id'))]
    # The write that committed shows as done, before the run says it stopped.
    assert kinds.index('tool.completed') < kinds.index('run.cancelled')
    assert person('GET', f'/api/_eva/conversations/{conversation}')[1]['runs'][0]['activities'][0]['status'] == 'done'


def test_a_late_approval_pause_cannot_overwrite_a_stop(eva, monkeypatch):
    app, script = eva
    setting(app, 'eva.confirm', {**NEVER, 'create': 'ask'})
    script.turns = [[call('create_record', model='project', values={'title': 'Cancelled approval'})]]
    entered, release = threading.Event(), threading.Event()
    execute = app.business.tools.execute

    def delayed(*args, **kwargs):
        try:
            return execute(*args, **kwargs)
        except ApprovalNeeded:
            entered.set()
            assert release.wait(10)
            raise
    monkeypatch.setattr(app.business.tools, 'execute', delayed)
    person = client(app, 'editor')
    run = send(person)[1][1]['run']['id']
    try:
        assert entered.wait(3)
        assert person('POST', f'/api/_eva/runs/{run}/cancel', {})[1]['status'] == 'stopping'
    finally:
        release.set()
        app.business.eva.wait(run)
    assert run_row(app, run)['status'] == 'cancelled'
    with app.database._connection() as connection:
        assert connection.run(qb.select('evlet_tool_approvals', 'status').where(run_id=run)).value() == 'declined'
    assert person('GET', '/api/project?q=Cancelled')[1]['total'] == 0


def test_a_thread_that_fails_to_start_releases_its_place(eva, monkeypatch):
    app, _ = eva
    worker = limited(app, max_concurrent_runs=1, max_runs_per_user=1)
    person = client(app, 'editor')
    original = threading.Thread.start

    def fail(thread):
        if thread.name.startswith('eva-run-'):
            raise RuntimeError('No thread available')
        return original(thread)
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, 'start', fail)
        assert send(person)[1][0] == 500
    with app.database._connection() as connection:
        assert connection.run(qb.select('evlet_eva_runs').order_by('-id').limit(1)).one()['status'] == 'failed'
    following = send(person)[1]
    assert following[0] == 202
    worker.wait(following[1]['run']['id'])
