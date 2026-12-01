"""Eva's scheduled tasks: parsing, the jobs schedule, read-only runs, the owner's access and an administrator's pause."""

import json

from evlet.auth import User
from support import client
from support_ai import NEVER, call, setting


def task_body(**extra):
    return {'name': 'Weekly projects', 'instructions': 'Summarise projects.', 'cron': '0 9 * * 1', 'timezone': 'Asia/Dubai', **extra}


def enqueue_as_editor(app, task_id):
    with app.database.transaction() as tx:
        row = tx.connection.execute("SELECT id, username, role FROM evlet_users WHERE username='editor'").fetchone()
        app.business.jobs.enqueue(tx, 'eva_task', {'task': task_id, 'manual': True}, user=User(*row))


def test_tasks_run_as_their_owner_through_the_jobs_system_and_read_only(eva):
    app, script = eva
    editor = client(app, 'editor')
    parsed = editor('POST', '/api/_eva/tasks/parse', {'text': 'Every Monday at 9 AM, review my projects and summarise them.', 'timezone': 'Asia/Dubai'})[1]
    assert parsed['cron'] == '0 9 * * 1' and parsed['summary'] == 'Mondays at 09:00' and len(parsed['next']) == 3
    assert parsed['instructions'] == 'Review my projects and summarise them.'
    assert editor('POST', '/api/_eva/tasks', task_body(cron='*/5 * * * *'))[0] == 422
    task = editor('POST', '/api/_eva/tasks', task_body(instructions=parsed['instructions']))
    assert task[0] == 201 and task[1]['next_run_at']
    task_id = task[1]['id']
    with app.database._connection() as connection:
        schedule = connection.execute('SELECT expression, timezone FROM evlet_calendar_schedules WHERE name=?', (f'eva_task_{task_id}',)).fetchone()
    assert tuple(schedule) == ('0 9 * * 1', 'Asia/Dubai')
    script.turns = [[call('list_records', model='project')], [('text', 'No projects yet.')]]
    assert editor('POST', f'/api/_eva/tasks/{task_id}/run', {})[0] == 202
    assert app.business.jobs.run_one()
    details = editor('GET', f'/api/_eva/tasks/{task_id}')[1]
    assert details['last_status'] == 'done' and details['runs'][0]['status'] == 'done'
    result = editor('GET', f"/api/_eva/conversations/{details['runs'][0]['conversation_id']}")[1]
    assert result['conversation']['task_id'] == task_id and result['messages'][-1]['content'] == 'No projects yet.'
    # Read only by default: the request offered no writing tools.
    assert not {'create_record', 'update_record', 'create_file'} & {tool['function']['name'] for tool in script.requests[0]['tools']}
    assert 'scheduled task' in script.requests[0]['messages'][0]['content']
    assert editor('PATCH', f'/api/_eva/tasks/{task_id}', {'active': False})[1]['active'] is False
    assert editor('PATCH', f'/api/_eva/tasks/{task_id}', {'active': True})[1]['active'] is True


def test_losing_eva_stops_a_task_at_its_next_run(eva):
    app, script = eva
    task = client(app, 'editor')('POST', '/api/_eva/tasks', task_body())[1]
    with app.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_users SET allow_eva=0 WHERE username='editor'")
    enqueue_as_editor(app, task['id'])
    assert app.business.jobs.run_one()
    with app.database._connection() as connection:
        last = connection.execute('SELECT status, error FROM evlet_eva_task_runs ORDER BY id DESC LIMIT 1').fetchone()
        active = connection.execute('SELECT active FROM evlet_eva_tasks').fetchone()[0]
        enabled = connection.execute("SELECT enabled FROM evlet_schedules WHERE name LIKE 'eva_task_%'").fetchone()[0]
    assert last['status'] == 'skipped' and 'no longer allowed' in last['error'] and active == 0 and not enabled
    assert script.requests == []


def test_an_administrators_pause_holds_against_the_owner(eva):
    app, script = eva
    editor, admin = client(app, 'editor'), client(app)
    task = editor('POST', '/api/_eva/tasks', task_body())[1]
    name = f"schedule.eva_task_{task['id']}.active"
    assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': name, 'value': False}]})[0] == 200
    paused = editor('GET', f"/api/_eva/tasks/{task['id']}")[1]
    assert paused['active'] is False and paused['paused_by_admin'] is True and paused['next_run_at'] is None
    # The owner can't turn it back on, run it now, or re-enable it by changing the timing.
    assert editor('PATCH', f"/api/_eva/tasks/{task['id']}", {'active': True})[0] == 409
    assert editor('POST', f"/api/_eva/tasks/{task['id']}/run", {})[0] == 409
    assert editor('PATCH', f"/api/_eva/tasks/{task['id']}", {'cron': '0 10 * * 1'})[0] == 200
    with app.database._connection() as connection:
        assert connection.execute('SELECT enabled FROM evlet_schedules WHERE name=?', (f"eva_task_{task['id']}",)).fetchone()[0] == 0
    # A job queued before the pause doesn't run either.
    enqueue_as_editor(app, task['id'])
    assert app.business.jobs.run_one()
    with app.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_eva_task_runs').fetchone()[0] == 0
    assert script.requests == []
    assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': name, 'value': None}]})[0] == 200
    assert editor('PATCH', f"/api/_eva/tasks/{task['id']}", {'active': True})[1]['active'] is True


def test_a_task_that_read_stored_data_skips_its_changes(eva):
    app, script = eva
    setting(app, 'eva.confirm', NEVER)
    editor = client(app, 'editor')
    project = editor('POST', '/api/project', {'title': 'Nightly'})[1]
    task = editor('POST', '/api/_eva/tasks', task_body(name='Tidy', instructions='Tidy projects'))[1]
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_eva_tasks SET allow_changes=1 WHERE id=?', (task['id'],))
    script.turns = [[call('list_records', model='project')],
                    [call('update_record', model='project', id=project['id'], values={'title': 'Changed at night'})], [('text', 'Done.')]]
    assert editor('POST', f"/api/_eva/tasks/{task['id']}/run", {})[0] == 202
    assert app.business.jobs.run_one()
    assert editor('GET', f"/api/project/{project['id']}")[1]['title'] == 'Nightly'
    failed = json.loads(script.requests[2]['messages'][-1]['content'])
    assert failed['status'] == 403 and 'scheduled run' in failed['error']
