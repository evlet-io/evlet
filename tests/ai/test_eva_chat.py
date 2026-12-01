"""Eva chats on the Tool Engine: who has Eva, tools run as the person, approvals, history, files, context and the stream."""

import asyncio
import base64
import io
import json
import time
import zipfile

import pytest

from evlet import Policy, Rule
from examples.playground.models import Customer, Project, registry
from support import client
from support_ai import NEVER, ask, call, make_eva, setting, usage


def test_eva_exists_only_when_config_controls_and_the_person_allow_it(tmp_path, monkeypatch, hashed):
    plain = make_eva(tmp_path / 'plain', monkeypatch, hashed, ai=False)
    person = client(plain, 'editor')
    assert person('GET', '/api/_eva')[0] == 404
    # The browser reads this and never asks /api/_eva.
    assert person('GET', '/api/_settings/me')[1]['eva'] is False
    with plain.database._connection() as connection:
        assert not connection.columns('evlet_eva_conversations')
    assert client(plain)('GET', '/api/_controls/eva')[1]['configured'] is False
    # Configured in config.py but not yet turned on in Controls.
    app = make_eva(tmp_path / 'off', monkeypatch, hashed, enabled=False)
    editor = client(app, 'editor')
    assert editor('GET', '/api/_eva')[0] == 404 and editor('GET', '/api/_settings/me')[1]['eva'] is False
    setting(app, 'eva.enabled', True)
    assert editor('GET', '/api/_eva')[0] == 200 and editor('GET', '/api/_settings/me')[1]['eva'] is True
    with app.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_users SET allow_eva=0 WHERE username='editor'")
    assert editor('GET', '/api/_eva')[0] == 404 and editor('GET', '/api/_settings/me')[1]['eva'] is False
    assert editor('POST', '/api/_eva/conversations', {})[0] == 404


def test_chat_runs_tools_as_the_person_and_keeps_history_usage_and_the_log(eva):
    app, script = eva
    script.turns = [[('text', 'Let me look.'), call('list_records', model='project'), usage(1200, 40)],
                    [('text', 'You have '), ('text', 'one project.'), usage(1500, 30, cached=1000)]]
    editor = client(app, 'editor')
    project = editor('POST', '/api/project', {'title': 'Fit-out'})[1]['id']
    conversation, run, stored = ask(app, editor, 'How many projects do I have?')
    assert [message['role'] for message in stored['messages']] == ['user', 'assistant', 'assistant']
    assert stored['messages'][-1]['content'] == 'You have one project.'
    assert stored['conversation']['title'] == 'How many projects do I have?'
    [activity] = stored['runs'][0]['activities']
    assert activity['status'] == 'done' and activity['label'] == 'Read project' and activity['summary'] == '1 record'
    assert activity['records'] == [{'model': 'project', 'id': project}] and activity['inputs'] == {'model': 'project'}
    assert stored['runs'][0]['status'] == 'completed'
    # The provider saw the tools this person may use, and the tool result as data.
    names = {tool['function']['name'] for tool in script.requests[0]['tools']}
    assert {'list_records', 'create_record', 'create_file', 'delete_record'} <= names
    assert script.requests[1]['messages'][-1]['role'] == 'tool' and 'Fit-out' in script.requests[1]['messages'][-1]['content']
    assert script.requests[0]['model'] == 'test-model'
    assert stored['usage']['tokens'] == 1240 + 1530
    log = client(app)('GET', '/api/_controls/tools?origin=eva')[1]['items']
    assert [(item['tool'], item['outcome'], item['client'], item['username']) for item in log] == [('list_records', 'ok', 'Eva', 'editor')]
    # Someone else's chat is not found, admins included.
    assert client(app)('GET', f'/api/_eva/conversations/{conversation}')[0] == 404
    assert client(app, 'viewer')('GET', f'/api/_eva/runs/{run}/events')[0] == 404


def test_a_refused_tool_is_reported_and_eva_carries_on(eva):
    app, script = eva
    script.turns = [[call('create_record', model='project', values={'title': 'Not mine'})], [('text', "Your role can't create projects.")]]
    _, _, stored = ask(app, client(app, 'viewer'), 'Create a project called Not mine')
    [activity] = stored['runs'][0]['activities']
    assert activity['status'] == 'refused' and activity['error']
    assert app.database.count(Project) == 0
    assert json.loads(script.requests[1]['messages'][-1]['content'])['status'] == 403


def test_eva_gets_the_same_answers_as_a_session(eva):
    app, script = eva
    editor = client(app, 'editor')
    app.business.policy = Policy(registry, rules={('editor', Customer): Rule(
        operations=('read', 'update'), read_fields=('customer_name',), write_fields=('customer_name',), scope=lambda user: {'active': True})})
    visible = str(app.database.create(Customer, customer_name='Visible', email='seen@example.test', active=True).id)
    hidden = str(app.database.create(Customer, customer_name='Hidden', email='hidden@example.test', active=False).id)
    calls = [('list_records', {'model': 'customer'}), ('get_record', {'model': 'customer', 'id': hidden}),
             ('update_record', {'model': 'customer', 'id': visible, 'values': {'email': 'x@example.test'}}),
             ('delete_record', {'model': 'customer', 'id': visible})]
    script.turns = [[('tool_call', {'id': f'call_{index}', 'name': name, 'arguments': json.dumps(values)})] for index, (name, values) in enumerate(calls)]
    _, _, stored = ask(app, editor, 'Check customers')
    seen = [json.loads(request['messages'][-1]['content']) for request in script.requests[1:]]
    direct = [editor('POST', '/api/_tools/execute', {'tool': name, 'arguments': values}) for name, values in calls]
    assert seen[0]['items'] == direct[0][1]['result']['items'] == [{'id': visible, 'customer_name': 'Visible'}]
    assert [answer['status'] for answer in seen[1:]] == [status for status, _, _ in direct[1:]] == [404, 403, 403]
    assert [activity['status'] for activity in stored['runs'][0]['activities']] == ['done', 'failed', 'refused', 'refused']


def test_a_change_that_needs_approval_waits_then_runs_exactly_once(eva):
    app, script = eva
    editor = client(app, 'editor')
    project = editor('POST', '/api/project', {'title': 'Approval'})[1]
    script.turns = [[call('change_state', model='project', id=project['id'], rule='start')], [('text', 'Started.')]]
    conversation, run, stored = ask(app, editor, 'Start the Approval project')
    assert stored['runs'][0]['status'] == 'awaiting_approval'
    [activity] = stored['runs'][0]['activities']
    approval = activity['approval']
    assert activity['status'] == 'approval' and approval['summary']['operation'] == 'start' and approval['summary']['record']['title'] == 'Approval'
    assert editor('GET', f"/api/project/{project['id']}")[1]['docstate'] == 'planned'
    # Another message waits until this is answered; only the person answers it.
    assert editor('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': 'And?'})[0] == 409
    assert client(app)('POST', f"/api/_tools/approvals/{approval['id']}", {'approve': True})[0] == 404
    assert editor('POST', f"/api/_tools/approvals/{approval['id']}", {'approve': True})[0] == 200
    app.business.eva.wait(run)
    stored = editor('GET', f'/api/_eva/conversations/{conversation}')[1]
    assert stored['runs'][0]['status'] == 'completed' and stored['messages'][-1]['content'] == 'Started.'
    assert stored['runs'][0]['activities'][0]['status'] == 'done'
    assert editor('GET', f"/api/project/{project['id']}")[1]['docstate'] == 'active'
    assert editor('POST', f"/api/_tools/approvals/{approval['id']}", {'approve': True})[0] == 409
    assert [item['outcome'] for item in client(app)('GET', '/api/_controls/tools?tool=change_state')[1]['items']] == ['ok', 'approval']


def test_a_declined_change_is_not_made(eva):
    app, script = eva
    editor = client(app, 'editor')
    project = editor('POST', '/api/project', {'title': 'Keep'})[1]
    script.turns = [[call('delete_record', model='project', id=project['id'])], [('text', 'I left it.')]]
    conversation, run, stored = ask(app, editor, 'Delete Keep')
    editor('POST', f"/api/_tools/approvals/{stored['runs'][0]['activities'][0]['approval']['id']}", {'approve': False})
    app.business.eva.wait(run)
    assert editor('GET', f'/api/_eva/conversations/{conversation}')[1]['runs'][0]['status'] == 'completed'
    assert editor('GET', f"/api/project/{project['id']}")[0] == 200
    assert 'declined' in script.requests[1]['messages'][-1]['content']


def test_after_reading_stored_data_every_change_asks_even_when_set_to_never(eva):
    app, script = eva
    setting(app, 'eva.confirm', NEVER)
    editor = client(app, 'editor')
    # Only creating, with nothing read: the setting holds and nobody is asked.
    script.turns = [[call('create_record', model='project', values={'title': 'Fresh'})], [('text', 'Created.')]]
    _, _, stored = ask(app, editor, 'Create a project called Fresh')
    assert stored['runs'][0]['status'] == 'completed' and stored['runs'][0]['activities'][0]['status'] == 'done'
    project = editor('GET', '/api/project?q=Fresh')[1]['items'][0]
    # Reading the record first: its text could steer Eva, so the update waits for the person.
    script.turns = [[call('get_record', model='project', id=project['id'])],
                    [call('update_record', model='project', id=project['id'], values={'title': 'Steered'})], [('text', 'Updated.')]]
    conversation, run, stored = ask(app, editor, 'Summarise Fresh')
    assert stored['runs'][0]['status'] == 'awaiting_approval'
    approval = stored['runs'][0]['activities'][-1]['approval']
    assert approval['tool'] == 'update_record' and approval['summary']['after_reading'] is True
    assert editor('GET', f"/api/project/{project['id']}")[1]['title'] == 'Fresh'
    editor('POST', f"/api/_tools/approvals/{approval['id']}", {'approve': False})
    app.business.eva.wait(run)
    # A later message in the same chat still has that record text in view.
    script.turns = [[call('create_record', model='project', values={'title': 'Second'})], [('text', 'Created.')]]
    _, run, stored = ask(app, editor, 'Create Second', conversation)
    assert stored['runs'][-1]['status'] == 'awaiting_approval'
    assert editor('GET', '/api/project?q=Second')[1]['total'] == 0


@pytest.mark.parametrize('without_marker', [False, True])
def test_having_read_stored_data_outlives_the_tool_log_retention(eva, without_marker):
    app, script = eva
    setting(app, 'eva.confirm', NEVER)
    person = client(app, 'editor')
    script.turns = [[call('list_records', model='project')], [('text', 'Read.')]]
    conversation, run, _ = ask(app, person, 'Read')
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_tool_calls SET at=?', (int(time.time()) - 91 * 86400,))
        if without_marker:
            # A chat stored before runs recorded that they read content.
            tx.connection.execute("DELETE FROM evlet_eva_events WHERE type='content.read'")
    app.business.tools.pruned = 0
    app.business.tools.prune()
    assert app.business.tools.read_content(run)
    script.turns = [[call('create_record', model='project', values={'title': 'Needs approval'})]]
    _, _, stored = ask(app, person, 'Create', conversation)
    assert stored['runs'][-1]['status'] == 'awaiting_approval'
    assert stored['runs'][-1]['activities'][0]['approval']['summary']['after_reading'] is True
    assert person('GET', '/api/project?q=Needs')[1]['total'] == 0


def test_files_go_to_the_model_and_eva_can_make_files(eva):
    app, script = eva
    editor = client(app, 'editor')
    upload = editor('POST', '/api/_eva/files', {'name': 'prices.csv', 'content': base64.b64encode(b'item,price\nBolt,2.50\n').decode()})
    assert upload[0] == 201
    assert editor('POST', '/api/_eva/files', {'name': 'fake.pdf', 'content': base64.b64encode(b'not a pdf').decode()})[0] == 422
    script.turns = [[call('create_file', name='prices.xlsx', rows={'rows': [['Item', 'Price'], ['Bolt', 2.5]]})], [('text', 'Here it is.')]]
    _, _, stored = ask(app, editor, 'Make this a spreadsheet', files=[upload[1]['id']])
    parts = script.requests[0]['messages'][-1]['content']
    assert parts[0]['text'] == 'Make this a spreadsheet' and 'Bolt,2.50' in parts[1]['text']
    made = [item for item in stored['files'] if item['kind'] == 'generated']
    assert [item['name'] for item in made] == ['prices.xlsx']
    status, content, headers = editor('GET', f"/api/_eva/files/{made[0]['id']}")
    assert status == 200 and b'attachment' in headers[b'content-disposition']
    sheet = zipfile.ZipFile(io.BytesIO(content)).read('xl/worksheets/sheet1.xml').decode()
    assert 'Bolt' in sheet and '<v>2.5</v>' in sheet
    assert client(app, 'viewer')('GET', f"/api/_eva/files/{made[0]['id']}")[0] == 404
    # Files on records the person can read can be attached too.
    project = editor('POST', '/api/project', {'title': 'Docs'})[1]
    editor('POST', f"/api/project/{project['id']}/attachments", {'name': 'brief.txt', 'content': base64.b64encode(b'Scope').decode()})
    found = editor('GET', '/api/_eva/library?q=brief')[1]['records']
    assert [item['name'] for item in found] == ['brief.txt']
    imported = editor('POST', '/api/_eva/files/import', {'model': 'project', 'id': project['id'], 'file_id': found[0]['file_id']})
    assert imported[0] == 201 and imported[1]['kind'] == 'evlet'


def test_conversations_can_be_searched_renamed_archived_and_deleted(eva):
    app, _ = eva
    editor = client(app, 'editor')
    first, _, _ = ask(app, editor, 'Overdue invoices')
    second, _, _ = ask(app, editor, 'Project margins')
    assert [item['id'] for item in editor('GET', '/api/_eva/conversations?q=overdue')[1]['items']] == [first]
    assert editor('PATCH', f'/api/_eva/conversations/{first}', {'title': 'Collections'})[1]['title'] == 'Collections'
    editor('PATCH', f'/api/_eva/conversations/{second}', {'archived': True})
    listing = editor('GET', '/api/_eva/conversations')[1]
    assert [item['id'] for item in listing['items']] == [first] and listing['archived'] == 1
    assert [item['id'] for item in editor('GET', '/api/_eva/conversations?archived=1')[1]['items']] == [second]
    assert editor('DELETE', f'/api/_eva/conversations/{second}')[0] == 204
    assert editor('GET', f'/api/_eva/conversations/{second}')[0] == 404


def test_chat_pages_include_every_conversation_once_when_times_are_equal(eva):
    app, _ = eva
    person = client(app, 'editor')
    ids = {person('POST', '/api/_eva/conversations', {'title': f'Chat {index}'})[1]['id'] for index in range(53)}
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_eva_conversations SET updated_at=1234')
    first = person('GET', '/api/_eva/conversations')[1]
    second = person('GET', '/api/_eva/conversations?before=' + first['next'])[1]
    assert len(first['items']) == 50 and len(second['items']) == 3 and second['next'] is None
    assert {row['id'] for row in first['items'] + second['items']} == ids
    assert person('GET', '/api/_eva/conversations?before=invalid')[0] == 422


def test_a_record_can_be_the_context_of_a_chat(eva):
    app, script = eva
    editor = client(app, 'editor')
    project = editor('POST', '/api/project', {'title': 'Context'})[1]
    created = editor('POST', '/api/_eva/conversations', {'title': 'Context', 'context': {'model': 'project', 'id': project['id']}})
    assert created[0] == 201 and created[1]['context'] == {'model': 'project', 'id': project['id']}
    ask(app, editor, 'Why is this late?', created[1]['id'])
    assert f"project record with id {project['id']}" in script.requests[0]['messages'][0]['content']
    assert editor('POST', '/api/_eva/conversations', {'context': {'model': 'project', 'id': 999}})[0] == 404


def stream(app, path, cookie, last=None):
    """GET an SSE route and collect every chunk until the response ends."""
    async def run():
        sent = []

        async def receive():
            await asyncio.sleep(5)
            return {'type': 'http.disconnect'}

        async def send(event):
            sent.append(event)
        headers = [(b'host', b'127.0.0.1:8000'), (b'cookie', cookie.encode()), *([(b'last-event-id', last.encode())] if last else [])]
        await app({'type': 'http', 'method': 'GET', 'path': path, 'query_string': b'', 'headers': headers, 'client': ('127.0.0.1', 1)}, receive, send)
        return sent[0]['status'], dict(sent[0]['headers']), b''.join(event.get('body', b'') for event in sent[1:]).decode()
    return asyncio.run(run())


def test_the_stream_replays_stored_events_and_ends(eva):
    app, script = eva
    script.turns = [[('text', 'Hello there.')]]
    editor = client(app, 'editor')
    _, run, _ = ask(app, editor, 'Hi')
    status, headers, text = stream(app, f'/api/_eva/runs/{run}/stream', editor.cookie)
    assert status == 200 and headers[b'content-type'] == b'text/event-stream'
    assert 'event: run.started' in text and 'event: run.completed' in text and 'Hello there.' in text and 'event: end' in text
    last = [line for line in text.splitlines() if line.startswith('id: ')][-1][4:]
    again = stream(app, f'/api/_eva/runs/{run}/stream', editor.cookie, last)[2]
    assert 'run.completed' not in again and 'event: end' in again
    assert stream(app, f'/api/_eva/runs/{run}/stream', client(app, 'viewer').cookie)[0] == 404
