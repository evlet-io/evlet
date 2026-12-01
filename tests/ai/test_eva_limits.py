"""Eva's limits: allowances and cost holds, rates, step and time limits, access lost mid-run, and the Controls page."""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

import evlet.eva
from evlet import AI, qb
from evlet.eva import QuotaError
from examples.playground.models import Project
from support import client
from support_ai import NEVER, RATES, Script, ask, call, make_eva, run_row, setting, usage, user_id


def test_allowances_stop_new_requests_and_say_when_they_reset(eva):
    app, script = eva
    setting(app, 'eva.user_limit', {'amount': 1, 'unit': 'requests', 'period': 'week'})
    script.turns = [[('text', 'One.'), usage()]]
    editor = client(app, 'editor')
    conversation, _, _ = ask(app, editor, 'First')
    status = editor('GET', '/api/_eva')[1]['allowance']
    assert status['exhausted'] and status['used'] == 1 and status['resets_text']
    refused = editor('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'Second'})
    assert refused[0] == 429 and 'resets' in refused[1]['error']
    # A request is held at its largest cost (the full answer length) before it is sent.
    setting(app, 'eva.user_limit', {'amount': '0.05', 'unit': 'aed', 'period': 'week'})
    stored = ask(app, editor, 'Third', conversation)[2]
    assert stored['runs'][-1]['status'] == 'failed' and stored['runs'][-1]['error'].startswith('quota:person:')
    # The instance allowance applies to everyone: 0.0132 is already spent.
    setting(app, 'eva.user_limit', {'amount': None, 'unit': 'aed', 'period': 'week'})
    setting(app, 'eva.instance_limit', {'amount': '0.01', 'unit': 'aed', 'period': 'month'})
    assert editor('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'Fourth'})[0] == 429


def test_concurrent_reservations_cannot_share_the_last_of_an_allowance(eva):
    app, _ = eva
    setting(app, 'eva.user_limit', {'amount': 2, 'unit': 'requests', 'period': 'day'})
    app.business.controls.refresh()
    editor = user_id(app, 'editor')

    def take(_):
        try:
            return app.business.eva.reserve(editor, 'eva', tokens=10)
        except QuotaError:
            return None
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(take, range(8)))
    assert sum(result is not None for result in results) == 2


def test_an_aed_allowance_needs_a_rate_for_the_model(eva):
    app, _ = eva
    admin, editor = client(app), client(app, 'editor')
    setting(app, 'eva.model', 'Fast')
    assert admin('GET', '/api/_controls/eva')[1]['missing_rates'] == ['Fast']
    # Without an AED limit, a model with no rate still works; its cost shows as zero.
    conversation, _, stored = ask(app, editor, 'Hello')
    assert stored['runs'][0]['status'] == 'completed'
    setting(app, 'eva.user_limit', {'amount': '25.00', 'unit': 'aed', 'period': 'week'})
    refused = editor('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'Again'})
    assert refused[0] == 409 and 'no rate' in refused[1]['error']
    setting(app, 'eva.rates', {**RATES, 'Fast': {'input': '1.00', 'cached': '0.25', 'output': '4.00'}})
    assert admin('GET', '/api/_controls/eva')[1]['missing_rates'] == []
    assert ask(app, editor, 'Again', conversation)[2]['runs'][-1]['status'] == 'completed'


def test_controls_shows_configuration_and_exact_usage_and_people_get_ai_switches(eva):
    app, script = eva
    script.turns = [[('text', 'Hi.'), usage(1_000_000, 100_000)]]
    ask(app, client(app, 'editor'), 'Hello')
    admin = client(app)
    config = admin('GET', '/api/_controls/eva')[1]
    assert config['configured'] and config['models'] == ['Standard', 'Fast'] and config['connector'] is None and config['allowed_users'] == 3
    report = admin('GET', '/api/_controls/eva/usage?period=month')[1]
    # 1,000,000 input at 7.35 and 100,000 output at 29.38 per million: AED 10.29.
    assert report['totals']['cost'] == '10.29' and report['totals']['requests'] == 1
    assert report['people'][0]['username'] == 'editor' and report['people'][0]['cost'] == '10.29'
    assert report['conversations'][0]['username'] == 'editor' and 'title' not in report['conversations'][0]
    viewer = next(item for item in admin('GET', '/api/_controls/users')[1]['items'] if item['username'] == 'viewer')
    assert viewer['allow_eva'] is True and viewer['allow_mcp'] is False
    assert admin('PATCH', f"/api/_controls/users/{viewer['id']}", {'allow_eva': False})[0] in (200, 204)
    assert client(app, 'viewer')('GET', '/api/_eva')[0] == 404
    assert admin('PATCH', f"/api/_controls/users/{viewer['id']}", {'allow_eva': 'no'})[0] == 422


def test_eva_settings_are_validated(eva):
    app, _ = eva
    admin = client(app)
    for name, value in (('eva.confirm', {'create': 'maybe'}), ('eva.model', 'Unknown'), ('eva.max_steps', 100), ('eva.disabled_tools', ['drop_table']),
                        ('eva.user_limit', {'amount': '1.001', 'unit': 'aed', 'period': 'week'})):
        assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': name, 'value': value}]})[0] == 422, name
    assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': 'eva.model', 'value': 'Fast'}]})[0] == 200


@pytest.mark.parametrize('bad', [0, -1, 1001, True, 2.0, '4'])
def test_capacity_limits_are_checked_and_off_by_default(bad):
    assert AI().max_concurrent_runs is None and AI().max_runs_per_user is None
    with pytest.raises(ValueError):
        AI(max_concurrent_runs=bad)
    with pytest.raises(ValueError):
        AI(max_runs_per_user=bad)


def test_batched_tools_stop_at_the_exact_limit_and_leave_valid_history(eva):
    app, script = eva
    setting(app, 'eva.max_tools', 1)
    script.turns = [[('tool_call', {'id': f'call-{index}', 'name': 'list_records', 'arguments': '{"model":"project"}'}) for index in range(3)]]
    person = client(app, 'editor')
    conversation, run, stored = ask(app, person, 'Read projects')
    assert run_row(app, run)['tool_calls'] == 1 and len(stored['runs'][0]['activities']) == 1
    ask(app, person, 'Continue', conversation)
    replies = [item for item in script.requests[-1]['messages'] if item['role'] == 'tool']
    # Every call the model made has an answer, so the next request is valid.
    assert {item['tool_call_id'] for item in replies} == {'call-0', 'call-1', 'call-2'}
    assert sum('Not executed' in item['content'] for item in replies) == 2


def test_resuming_an_approval_keeps_the_tool_budget(eva):
    app, script = eva
    setting(app, 'eva.max_tools', 1)
    setting(app, 'eva.confirm', {**NEVER, 'create': 'ask'})
    script.turns = [[('tool_call', {'id': f'create-{index}', 'name': 'create_record',
                                    'arguments': json.dumps({'model': 'project', 'values': {'title': f'Budget {index}'}})}) for index in range(3)]]
    person = client(app, 'editor')
    _, run, stored = ask(app, person, 'Create')
    assert person('POST', f"/api/_tools/approvals/{stored['runs'][0]['activities'][0]['approval']['id']}", {'approve': True})[0] == 200
    app.business.eva.wait(run)
    assert run_row(app, run)['tool_calls'] == 1
    assert person('GET', '/api/project?q=Budget')[1]['total'] == 1


def test_losing_eva_during_a_run_stops_the_next_step(eva):
    app, script = eva
    script.turns = [[call('list_records', model='project')], [('text', 'never')]]

    def revoke():
        with app.database.transaction() as tx:
            tx.connection.execute("UPDATE evlet_users SET allow_eva=0 WHERE username='editor'")
    script.before[1] = revoke
    editor = client(app, 'editor')
    conversation = editor('POST', '/api/_eva/conversations', {})[1]['id']
    run = editor('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'List'})[1]['run']['id']
    app.business.eva.wait(run)
    row = run_row(app, run)
    with app.database._connection() as connection:
        calls = connection.execute("SELECT count(*) FROM evlet_tool_calls WHERE origin='eva'").fetchone()[0]
    assert row['status'] == 'failed' and 'no longer allowed' in row['error'] and calls == 0


@pytest.mark.parametrize('permission', ['allow_eva', 'active'])
def test_a_resumed_batch_checks_account_access_before_each_tool(eva, monkeypatch, permission):
    app, script = eva
    setting(app, 'eva.confirm', {**NEVER, 'create': 'ask'})
    script.turns = [[call('create_record', model='project', values={'title': 'Approved first'}), call('list_records', model='project')]]
    person = client(app, 'editor')
    _, run, stored = ask(app, person, 'Create then read')
    execute, completed = app.business.tools.execute, []

    def revoke_after_first(user, name, *args, **kwargs):
        result = execute(user, name, *args, **kwargs)
        completed.append(name)
        if len(completed) == 1:
            with app.database.transaction() as tx:
                tx.connection.run(qb.update('evlet_users', **{permission: 0}).where(id=user.id))
        return result
    monkeypatch.setattr(app.business.tools, 'execute', revoke_after_first)
    assert person('POST', f"/api/_tools/approvals/{stored['runs'][0]['activities'][0]['approval']['id']}", {'approve': True})[0] == 200
    app.business.eva.wait(run)
    saved = run_row(app, run)
    assert completed == ['create_record'] and saved['status'] == 'failed' and saved['tool_calls'] == 1
    assert app.database.count(Project) == 1


def test_the_time_limit_closes_the_provider_and_skips_late_calls(tmp_path, monkeypatch, hashed):
    now, closed = [0.0], []

    class Slow:
        def stream(self, request):
            try:
                yield 'text', 'Started'
                now[0] = 11.0
                yield call('create_record', model='project', values={'title': 'Too late'})
            finally:
                closed.append(True)
    monkeypatch.setattr(evlet.eva, 'time', SimpleNamespace(time=time.time, sleep=time.sleep, monotonic=lambda: now[0]))
    app = make_eva(tmp_path, monkeypatch, hashed, Slow())
    setting(app, 'eva.max_seconds', 10)
    person = client(app, 'editor')
    _, run, stored = ask(app, person, 'Work')
    assert closed == [True] and run_row(app, run)['status'] == 'completed'
    assert 'time limit' in stored['messages'][-1]['content']
    assert person('GET', '/api/project?q=Too')[1]['total'] == 0


def test_runs_nobody_is_working_on_never_block_a_chat(eva):
    app, _ = eva
    editor = client(app, 'editor')
    conversation, _, _ = ask(app, editor, 'First')
    owner, now = user_id(app, 'editor'), int(time.time())
    insert = ('INSERT INTO evlet_eva_runs(conversation_id,user_id,origin,model,status,started_at,updated_at,process) '
              "VALUES (?,?,'eva','Standard','running',?,?,?)")
    with app.database.transaction() as tx:
        # Another process started this run and stopped: still "running", silent for six minutes.
        stuck = tx.connection.execute(insert, (conversation, owner, now - 400, now - 360, 'gone')).lastrowid
    stored = ask(app, editor, 'Second', conversation)[2]
    statuses = {item['id']: item['status'] for item in stored['runs']}
    assert statuses[stuck] == 'failed' and stored['runs'][-1]['status'] == 'completed'
    # Stopping a run whose thread is gone closes it at once.
    with app.database.transaction() as tx:
        orphan = tx.connection.execute(insert, (conversation, owner, now, now, app.business.eva.process)).lastrowid
    assert editor('POST', f'/api/_eva/runs/{orphan}/cancel', {})[1]['status'] == 'cancelled'
    assert editor('DELETE', f'/api/_eva/conversations/{conversation}')[0] == 204


def test_reservation_storage_upgrades_without_losing_unexpired_holds(tmp_path, monkeypatch, hashed):
    app = make_eva(tmp_path, monkeypatch, hashed, Script())
    worker = app.business.eva
    owner = user_id(app, 'editor')
    hold = worker.reserve(owner, 'eva', tokens=10)
    # The layout before holds were tied to runs; the reservations live in the Eva side file.
    with sqlite3.connect(app.database.files()[3]) as connection:
        connection.execute('ALTER TABLE evlet_eva_reservations DROP COLUMN run_id')
    worker.initialize()
    with app.database._connection() as connection:
        saved = connection.run(qb.select('evlet_eva_reservations').where(id=hold)).one()
        assert saved['run_id'] is None and saved['tokens'] == 10 and saved['requests'] == 1
        _, held, _ = worker.used(connection, 'person', {'amount': 1, 'unit': 'requests', 'period': 'day'}, owner, int(time.time()))
    assert held == 1
