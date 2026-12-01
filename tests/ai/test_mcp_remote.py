"""Remote MCP tools: the workspace's AI settings, Controls and the personal AI page, jobs, the log and protocol details."""

import json

import pytest

import evlet.assistants
from evlet import Activity, Database, Model, Registry, Rule, Task, Text
from examples.playground.models import Customer
from support import client, http
from support_ai import ORIGIN, add_user, allow_mcp, approve, connect, mcp_settings, raw, rpc, start, tool, tools, user_id


def test_tools_follow_writes_hidden_models_disabled_tools_rate_and_the_switch(secured):
    access = connect(secured, 'viewer')[1]['access_token']
    write = connect(secured, 'editor')[1]['access_token']
    readonly = connect(secured, 'editor', allow_changes=False)[1]['access_token']
    # Writes stay off while mcp.allow_writes is off, even for a client that may make changes.
    assert 'create_record' not in tools(secured, write)
    result = tool(secured, write, 'create_record', {'model': 'customer', 'values': {'customer_name': 'Blocked'}})
    assert result['isError'] and 'turned off changes' in result['structuredContent']['error']
    mcp_settings(secured, allow_writes=True)
    assert 'create_record' in tools(secured, write) and 'create_record' not in tools(secured, readonly)
    assert tool(secured, write, 'create_record', {'model': 'customer', 'values': {'customer_name': 'From Claude'}})['structuredContent']['customer_name'] == 'From Claude'
    assert tool(secured, readonly, 'create_record', {'model': 'customer', 'values': {'customer_name': 'No'}})['structuredContent']['status'] == 403
    # A viewer's assistant has the viewer's access, even when the client may make changes.
    assert 'create_record' not in tools(secured, access)
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_mcp_clients SET allow_changes=1 WHERE user_id=?', (user_id(secured, 'viewer'),))
    assert tool(secured, access, 'create_record', {'model': 'customer', 'values': {'customer_name': 'No'}})['structuredContent']['status'] == 403
    # Hidden models never appear, even to an admin; the browser still sees them.
    admin = connect(secured, 'admin')[1]['access_token']
    mcp_settings(secured, hidden_models=['Customer'])
    names = [item['name'] for item in tool(secured, admin, 'discover_models', {})['structuredContent']['models']]
    assert 'customer' not in names and 'project' in names
    assert tool(secured, admin, 'list_records', {'model': 'customer'})['isError']
    assert client(secured)('GET', '/api/customer')[0] == 200
    # Disabled tools, and a rate per client that counts refused calls too.
    mcp_settings(secured, disabled_tools=['list_records'], rate=3)
    admin = connect(secured, 'admin')[1]['access_token']
    assert 'list_records' not in tools(secured, admin)
    assert tool(secured, admin, 'list_records', {'model': 'project'})['structuredContent']['status'] == 403
    for _ in range(2):
        assert tool(secured, admin, 'get_record', {'model': 'project', 'id': '7zzzzzzzzzzzz'})['structuredContent']['status'] == 404
    assert tool(secured, admin, 'discover_models', {})['structuredContent']['status'] == 429
    assert not tool(secured, write, 'discover_models', {})['isError']
    # Turning MCP off stops every client and hides the metadata.
    mcp_settings(secured, enabled=False)
    status, data, _ = rpc(secured, write, 'ping')
    assert status == 403 and data['error'] == 'AI access is turned off for this workspace.'
    assert raw(secured, 'GET', '/.well-known/oauth-authorization-server')[0] == 404


def test_chosen_apps_only_narrow_and_tokens_never_reach_other_routes(secured):
    controls = secured.business.controls
    controls.apps = [{'id': 'crm', 'version': '', 'models': ['Customer']}, {'id': 'projects', 'version': '', 'models': ['Project']}]
    controls.app_of = {'Customer': 'crm', 'Project': 'projects'}
    _, tokens, person = connect(secured, 'editor')
    page = person('GET', '/api/_settings/me/ai')[1]
    assert page['apps'] == ['crm', 'projects'] and page['chosen'] is None
    assert person('PATCH', '/api/_settings/me/ai', {'apps': ['crm', 'billing']})[0] == 422
    assert person('PATCH', '/api/_settings/me/ai', {'apps': ['crm']})[1]['chosen'] == ['crm']
    names = [item['name'] for item in tool(secured, tokens['access_token'], 'discover_models', {})['structuredContent']['models']]
    assert 'customer' in names and 'project' not in names
    bearer = {b'authorization': f"Bearer {tokens['access_token']}".encode()}
    for path in ('/api/customer', '/api/_settings/me/ai', '/api/_controls/state', '/api/auth/session'):
        status, data, _ = http(secured, 'GET', path, headers=bearer)
        assert status in (401, 403) or data.get('user') is None


def test_controls_shows_totals_and_clients_and_signs_one_out(secured):
    mcp_settings(secured, allow_writes=True)
    editor = connect(secured, 'editor')[1]['access_token']
    viewer = connect(secured, 'viewer', allow_changes=False)[1]['access_token']
    tool(secured, editor, 'discover_models', {})
    tool(secured, editor, 'create_record', {'model': 'customer', 'values': {'customer_name': 'Made'}})
    tool(secured, editor, 'update_record', {'model': 'customer', 'id': '7zzzzzzzzzzzz', 'values': {'name': 'Gone'}})
    tool(secured, viewer, 'list_records', {'model': 'customer'})
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_mcp_clients SET allow_changes=1 WHERE user_id=?', (user_id(secured, 'viewer'),))
    tool(secured, viewer, 'create_record', {'model': 'project', 'values': {'title': 'Denied'}})
    admin = client(secured)
    status, overview, _ = admin('GET', '/api/_controls/mcp')
    assert status == 200 and overview['address'] == ORIGIN + '/_/mcp'
    assert overview['totals'] == {'reads': 2, 'writes': 2, 'denied': 1}
    assert sorted(row['username'] for row in overview['clients']) == ['editor', 'viewer']
    # Totals only: no request list or tool names.
    assert 'requests' not in overview and 'tool' not in json.dumps(overview)
    assert client(secured, 'editor')('GET', '/api/_controls/mcp')[0] == 404
    editor_client = next(row['id'] for row in overview['clients'] if row['username'] == 'editor')
    assert len(admin('DELETE', f'/api/_controls/mcp/{editor_client}')[1]['clients']) == 1
    assert rpc(secured, editor, 'ping')[0] == 401
    users = {row['username']: row for row in admin('GET', '/api/_controls/users')[1]['items']}
    assert users['viewer']['assistants'] == 1 and users['editor']['assistants'] == 0
    admin('PATCH', f"/api/_controls/users/{users['viewer']['id']}", {'sessions': 'end'})
    assert rpc(secured, viewer, 'ping')[0] == 401
    with secured.database._connection() as connection:
        audit = [tuple(row) for row in connection.execute("SELECT target, detail FROM evlet_audit WHERE area='MCP'")]
    assert ('Claude · editor', 'Signed out') in audit and ('mcp.allow_writes', 'Changed') in audit


def test_refusals_from_settings_count_as_denied(secured):
    mcp_settings(secured, disabled_tools=['list_records'])
    access = connect(secured, 'editor')[1]['access_token']
    assert tool(secured, access, 'list_records', {'model': 'project'})['isError']
    assert tool(secured, access, 'create_record', {'model': 'project', 'values': {'title': 'No'}})['isError']
    assert client(secured)('GET', '/api/_controls/mcp')[1]['totals'] == {'reads': 0, 'writes': 0, 'denied': 2}


def test_the_personal_page_shows_only_my_assistants_and_requests(secured):
    _, tokens, person = connect(secured, 'editor')
    other = connect(secured, 'viewer')[1]['access_token']
    tool(secured, tokens['access_token'], 'get_record', {'model': 'project', 'id': '7zzzzzzzzzzzz'})
    tool(secured, other, 'discover_models', {})
    page = person('GET', '/api/_settings/me/ai')[1]
    assert page['address'] == ORIGIN + '/_/mcp' and page['enabled'] is True and page['writes'] is False
    assert [item['client_name'] for item in page['clients']] == ['Claude'] and page['clients'][0]['calls'] == 1
    assert [(item['tool'], item['model'], item['outcome']) for item in page['requests']] == [('get_record', 'project', 'failed')]
    mine = page['clients'][0]['id']
    assert person('PATCH', f'/api/_settings/me/ai/{mine}', {'allow_changes': False})[1]['clients'][0]['allow_changes'] is False
    theirs = client(secured, 'viewer')('GET', '/api/_settings/me/ai')[1]['clients'][0]['id']
    assert person('DELETE', f'/api/_settings/me/ai/{theirs}')[0] == 404
    assert person('DELETE', f'/api/_settings/me/ai/{mine}')[1]['clients'] == []
    assert rpc(secured, tokens['access_token'], 'ping')[0] == 401
    # A password change signs assistants out, like browser sessions.
    assert rpc(secured, other, 'ping')[0] == 200
    secured.business.auth.update_user(user_id(secured, 'viewer'), {'password': 'another long test password'})
    assert rpc(secured, other, 'ping')[0] == 401


def test_settings_are_validated_and_the_local_connector_follows_them(secured):
    allow_mcp(secured)
    admin = client(secured)
    for name, value in (('mcp.rate', 61), ('mcp.rate', 0), ('mcp.allow_writes', 'yes'), ('mcp.hidden_models', ['Nope']), ('mcp.disabled_tools', ['drop_table'])):
        assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': name, 'value': value}]})[0] == 422
    # evlet mcp marks its requests; the application then applies the same settings.
    stdio = {b'x-evlet-client': b'mcp'}
    assert admin('GET', '/api/_discovery', headers=stdio)[1]['capabilities']['assistant'] == {'writes': False, 'rate': 60, 'disabled_tools': []}
    assert 'assistant' not in admin('GET', '/api/_discovery')[1]['capabilities']
    assert admin('POST', '/api/customer', {'customer_name': 'Local'}, headers=stdio)[0] == 403
    mcp_settings(secured, hidden_models=['Customer'], allow_writes=True)
    assert admin('GET', '/api/customer', headers=stdio)[0] in (403, 404)
    assert admin('POST', '/api/project', {'title': 'Local'}, headers=stdio)[0] == 201
    mcp_settings(secured, enabled=False)
    assert admin('GET', '/api/_discovery', headers=stdio)[0] == 403


@pytest.fixture
def queued(secured, monkeypatch):
    """The project_progress task records the user each job runs as; returns (users seen, a project)."""
    seen = []
    monkeypatch.setitem(secured.business.jobs.tasks, 'project_progress', Task('project_progress', lambda tx, job, payload: seen.append(job.user)))
    mcp_settings(secured, allow_writes=True)
    return seen, client(secured)('POST', '/api/project', {'title': 'Queued'})[1]


def test_actions_wait_for_approval_and_their_jobs_keep_the_narrowing(secured, queued):
    seen, project = queued
    mcp_settings(secured, hidden_models=['Customer'])
    _, tokens, person = connect(secured, 'admin')
    arguments = {'model': 'project', 'id': project['id'], 'action': 'refresh_progress'}
    waiting = tool(secured, tokens['access_token'], 'run_action', arguments)
    assert waiting['isError'] and waiting['structuredContent']['status'] == 403 and 'approval' in waiting['structuredContent']['error']
    approve(person)
    assert not tool(secured, tokens['access_token'], 'run_action', arguments)['isError']
    assert secured.business.jobs.run_one()
    assert seen[0].access is not None and seen[0].access.assistant > 0
    assert not secured.business.policy.allows(seen[0], Customer, 'read')


def test_an_approval_belongs_to_the_assistant_that_asked(secured, queued):
    _, project = queued
    _, first, person = connect(secured, 'admin')
    second = connect(secured, 'admin', person=person)[1]
    arguments = {'model': 'project', 'id': project['id'], 'action': 'refresh_progress'}
    assert tool(secured, first['access_token'], 'run_action', arguments)['isError']
    approve(person)
    other = tool(secured, second['access_token'], 'run_action', arguments)
    assert other['isError'] and 'approval' in other['structuredContent']['error']
    assert not tool(secured, first['access_token'], 'run_action', arguments)['isError']


def test_jobs_of_a_disconnected_assistant_fail_plainly(secured, queued):
    seen, project = queued
    _, tokens, person = connect(secured, 'admin')
    arguments = {'model': 'project', 'id': project['id'], 'action': 'refresh_progress'}
    tool(secured, tokens['access_token'], 'run_action', arguments)
    approve(person)
    job = tool(secured, tokens['access_token'], 'run_action', arguments)['structuredContent']['_job']['id']
    person('DELETE', f"/api/_settings/me/ai/{person('GET', '/api/_settings/me/ai')[1]['clients'][0]['id']}")
    secured.business.jobs.run_one()
    assert seen == []
    with secured.database._connection() as connection:
        row = connection.execute('SELECT state, error FROM evlet_jobs WHERE id=?', (job,)).fetchone()
    assert tuple(row) == ('failed', 'The AI assistant that queued this job was disconnected.')


def test_calls_leave_the_personal_page_after_thirty_days_and_the_log_after_ninety(secured):
    _, tokens, person = connect(secured, 'editor')
    tool(secured, tokens['access_token'], 'discover_models', {})
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_tool_calls SET at=at-31*86400')
    assert person('GET', '/api/_settings/me/ai')[1]['requests'] == []
    secured.business.tools.pruned = 0
    secured.business.initialize()
    with secured.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_tool_calls').fetchone()[0] == 1
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_tool_calls SET at=at-60*86400')
    secured.business.tools.pruned = 0
    secured.business.initialize()
    with secured.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_tool_calls').fetchone()[0] == 0


def test_protocol_details(secured):
    _, tokens, _ = connect(secured)
    bearer = {b'content-type': b'application/json', b'authorization': f"Bearer {tokens['access_token']}".encode()}
    # Responses from the client are accepted and ignored.
    assert raw(secured, 'POST', '/_/mcp', b'{"jsonrpc":"2.0","id":5,"result":{}}', bearer)[0] == 202
    assert raw(secured, 'POST', '/_/mcp', b'{"jsonrpc":"2.0","id":5,"error":{"code":1,"message":"x"}}', bearer)[0] == 202
    ping = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
    assert raw(secured, 'POST', '/_/mcp', ping, {**bearer, b'mcp-protocol-version': b'1999-01-01'})[0] == 400
    assert raw(secured, 'POST', '/_/mcp', ping, {**bearer, b'mcp-protocol-version': b'2025-06-18'})[0] == 200
    assert raw(secured, 'POST', '/_/mcp', b'{"jsonrpc":"2.0","id":1,"method":"ping","x":"' + b'a' * 70000 + b'"}', bearer)[0] == 413


def test_requests_other_than_tool_calls_have_a_light_rate(secured, monkeypatch):
    monkeypatch.setattr(evlet.assistants, 'LIGHT_RATE', 3)
    access = connect(secured)[1]['access_token']
    assert [rpc(secured, access, 'ping')[0] for _ in range(4)] == [200, 200, 200, 429]


def test_malformed_envelopes_are_rate_limited_without_logging_tool_calls(secured, monkeypatch):
    monkeypatch.setattr(evlet.assistants, 'LIGHT_RATE', 2)
    access = connect(secured)[1]['access_token']
    headers = {b'content-type': b'application/json', b'authorization': f'Bearer {access}'.encode()}
    assert raw(secured, 'POST', '/_/mcp', b'{bad', headers)[0] == 400
    assert rpc(secured, access, 'tools/call', {'name': []})[1]['error']['code'] == -32602
    assert raw(secured, 'POST', '/_/mcp', b'{bad', headers)[0] == 429
    with secured.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_tool_calls').fetchone()[0] == 0


@pytest.mark.parametrize('name,arguments,disabled,expected', [
    ('list_records', {'model': 'project', 'unexpected': 'x'}, False, 422),
    ('list_records', {'model': 'project'}, True, 403),
    ('list_records', [], False, 422),
    ('get_record', {'model': 'x' * 5000, 'id': 2**100}, False, 422),
    ('not_a_tool', {}, False, 404),
])
def test_rejected_calls_count_toward_the_rate_and_are_logged_once(secured, name, arguments, disabled, expected):
    access = connect(secured)[1]['access_token']
    mcp_settings(secured, rate=1, **({'disabled_tools': ['list_records']} if disabled else {}))
    first = rpc(secured, access, 'tools/call', {'name': name, 'arguments': arguments})[1]
    if expected == 404:
        assert first['error']['code'] == -32602
    else:
        assert first['result']['isError'] and first['result']['structuredContent']['status'] == expected
    for _ in range(2):
        refused = tool(secured, access, name, arguments)
        assert refused['isError'] and refused['structuredContent']['status'] == 429
    with secured.database._connection() as connection:
        assert connection.execute("SELECT count(*) FROM evlet_tool_calls WHERE origin='mcp'").fetchone()[0] == 1


class Memo(Model):
    class Meta:
        activity = Activity()
    permissions = {role: Rule(('read', 'create', 'update', 'delete')) for role in ('admin', 'editor')}
    title = Text(default='')


def test_assistant_writes_are_recorded_as_the_person_via_the_client(tmp_path):
    app = start(Database(tmp_path / 'memo.sqlite3', Registry(Memo)))
    add_user(app, 'editor')
    mcp_settings(app, allow_writes=True)
    _, tokens, person = connect(app, 'editor')
    created = tool(app, tokens['access_token'], 'create_record', {'model': 'memo', 'values': {'title': 'From Claude'}})
    assert not created.get('isError') and created['structuredContent']['title'] == 'From Claude', created
    url = f"/api/memo/{created['structuredContent']['id']}"
    assert person('PATCH', url, {'title': 'By hand'}, headers={b'if-match': person('GET', url)[2][b'etag']})[0] == 200
    page = client(app)('GET', url + '/activity')[1]
    by_hand, by_claude = page['items']
    assert page['users'][str(by_claude['actor'])] == 'editor' and by_claude['actor'] == by_hand['actor']
    assert by_claude['kind'] == 'created' and by_claude['via'] == 'Claude' and 'via' not in by_claude['data']
    assert 'via' not in by_hand
