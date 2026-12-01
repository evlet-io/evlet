"""The connector: HTTPClient pinned to one tenant's session and MCPServer over it, against a live tenant server and wire fakes."""

import io
import json

import pytest

from evlet import ConnectorError, HTTPClient, MCPServer
from evlet.connector import origin
from examples.playground.models import Project
from support import PASSWORD


def initialize(server):
    result = server.message({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                             'params': {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'tests', 'version': '1'}}})
    assert result['result']['capabilities'] == {'tools': {}}
    assert server.message({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) is None
    return server


def invoke(server, name, arguments):
    return server.message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})


def approved(live, server, name, arguments):
    """A tool that needs approval: the first call waits, the person approves, the same call runs."""
    waiting = invoke(server, name, arguments)['result']
    assert waiting['isError'] and 'approval' in waiting['structuredContent']['error'] and waiting['structuredContent']['fields']['approval']
    live.approve()
    return invoke(server, name, arguments)['result']['structuredContent']


def test_tools_use_the_tenants_authentication_permissions_actions_and_validation(live, tmp_path):
    client = live.signed()
    server = initialize(MCPServer(client, allow_writes=True))
    project_id = live.project_path().rsplit('/', 1)[1]
    assert invoke(server, 'get_record', {'model': 'project', 'id': project_id})['result']['structuredContent']['title'] == 'alpha'
    created = invoke(server, 'create_record', {'model': 'project', 'values': {'title': 'Connector', 'children': {'tasks': [{'title': 'Complete', 'done': True}]}}})
    record_id = created['result']['structuredContent']['id']
    rejected = invoke(server, 'update_record', {'model': 'project', 'id': record_id, 'values': {'docstate': 'done'}})['result']
    assert rejected['isError'] and rejected['structuredContent']['status'] == 422
    invalid = invoke(server, 'create_record', {'model': 'project', 'values': {'title': ''}})['result']
    assert invalid['isError'] and 'title' in invalid['structuredContent']['fields']
    assert approved(live, server, 'change_state', {'model': 'project', 'id': record_id, 'rule': 'start'})['docstate'] == 'active'
    job = approved(live, server, 'run_action', {'model': 'project', 'id': record_id, 'action': 'refresh_progress'})['_job']
    assert invoke(server, 'job_status', {'id': job['id']})['result']['structuredContent']['state'] == 'queued'
    live.apps['alpha'].business.jobs.run_one()
    assert invoke(server, 'job_status', {'id': job['id']})['result']['structuredContent']['state'] == 'succeeded'
    assert invoke(server, 'get_record', {'model': 'project', 'id': record_id})['result']['structuredContent']['progress'] == 100
    assert approved(live, server, 'delete_record', {'model': 'project', 'id': record_id}) == {'deleted': True}
    assert live.signed('beta').get(live.project_path('beta'))['title'] == 'beta'
    assert live.apps['beta'].database.count(Project) == 1
    # The session file is private and holds no password; it is never overwritten.
    file = tmp_path / 'session.json'
    client.save(file)
    assert file.stat().st_mode & 0o777 == 0o600 and PASSWORD not in file.read_text()
    assert HTTPClient.load(file).get(live.project_path())['title'] == 'alpha'
    with pytest.raises(FileExistsError):
        client.save(file)


def test_a_read_only_connector_and_a_viewer_cannot_dispatch_changes(live):
    reader = initialize(MCPServer(live.signed()))
    assert all(tool['annotations']['readOnlyHint'] for tool in reader.available())
    result = invoke(reader, 'create_record', {'model': 'customer', 'values': {'customer_name': 'Blocked'}})['result']
    assert result['isError'] and result['structuredContent']['status'] == 403
    viewer = initialize(MCPServer(live.signed(role='viewer'), allow_writes=True))
    # The Playground's read-only service and answer_prompt keep their own permission checks.
    assert all(tool['annotations']['readOnlyHint'] or tool['name'] in ('call_service', 'answer_prompt') for tool in viewer.available())
    result = invoke(viewer, 'create_record', {'model': 'customer', 'values': {'customer_name': 'Blocked'}})['result']
    assert result['isError'] and result['structuredContent']['status'] == 403
    for value in ('../auth/users', 'customer/1', '_jobs', 'project?limit=100', 'project%2F1'):
        assert invoke(viewer, 'get_record', {'model': value, 'id': '0000000000001'})['result']['structuredContent']['status'] == 422, value
    assert invoke(viewer, 'get_record', {'model': 'project', 'id': True})['result']['isError']
    assert invoke(viewer, 'discover_models', {'url': 'https://other.test'})['result']['isError']


def test_tools_enforce_row_and_field_rules_of_the_live_application(live):
    admin = live.signed()
    visible = admin.request('POST', '/api/customer', {'customer_name': 'Visible', 'email': 'private@example.test', 'active': True})[0]
    hidden = admin.request('POST', '/api/customer', {'customer_name': 'Hidden', 'email': 'hidden@example.test', 'active': False})[0]
    server = initialize(MCPServer(live.signed(role='editor'), allow_writes=True))
    page = invoke(server, 'list_records', {'model': 'customer'})['result']['structuredContent']
    assert page['total'] == 1 and page['items'] == [{'id': visible['id'], 'customer_name': 'Visible'}]
    for name, arguments, status in (('get_record', {'id': hidden['id']}, 404),
                                    ('update_record', {'id': hidden['id'], 'values': {'customer_name': 'Leaked'}}, 404),
                                    ('update_record', {'id': visible['id'], 'values': {'email': 'changed@example.test'}}, 403),
                                    ('list_records', {'filters': {'email': 'private@example.test'}}, 403)):
        assert invoke(server, name, {'model': 'customer', **arguments})['result']['structuredContent']['status'] == status, (name, arguments)
    schema = invoke(server, 'describe_model', {'model': 'customer'})['result']['structuredContent']
    assert [field['name'] for field in schema['fields']] == ['customer_name']
    updated = invoke(server, 'update_record', {'model': 'customer', 'id': visible['id'], 'values': {'customer_name': 'Updated'}})
    assert updated['result']['structuredContent']['customer_name'] == 'Updated'


def test_sessions_cannot_replay_across_tenants_or_survive_revocation(live):
    username = live.add_person('admin')
    alpha = live.signed(username=username)
    with pytest.raises(ConnectorError) as failure:
        HTTPClient(live.url('beta'), cookie=alpha.cookie, csrf=alpha.csrf).get('/api/_discovery')
    assert failure.value.status == 401
    with pytest.raises(ConnectorError) as failure:
        HTTPClient(live.url('beta'), cookie=alpha.cookie, csrf=alpha.csrf).request(
            'POST', '/api/_tools/execute', {'tool': 'list_records', 'arguments': {'model': 'project'}})
    assert failure.value.status == 401
    with live.apps['alpha'].database._connection() as connection:
        user = connection.execute('SELECT id FROM evlet_users WHERE username=?', (username,)).fetchone()[0]
    live.apps['alpha'].business.auth.update_user(user, {'password': 'replacement long test password'})
    with pytest.raises(ConnectorError) as failure:
        alpha.get(live.project_path())
    assert failure.value.status == 401
    gamma = live.signed('gamma')
    live.catalog.set_active('gamma', False)
    with pytest.raises(ConnectorError) as failure:
        gamma.get('/api/_discovery')
    assert failure.value.status == 421


def test_tool_calls_stay_in_their_tenant_and_its_log(live):
    def logged(slug):
        with live.apps[slug].database._connection() as connection:
            return connection.execute("SELECT count(*) FROM evlet_tool_calls WHERE origin='api'").fetchone()[0]
    before = {slug: logged(slug) for slug in ('alpha', 'beta')}
    listing = {'tool': 'list_records', 'arguments': {'model': 'project'}}
    titles = [item['title'] for item in live.signed().request('POST', '/api/_tools/execute', listing)[0]['result']['items']]
    assert 'alpha' in titles and 'beta' not in titles
    assert [item['title'] for item in live.signed('beta').request('POST', '/api/_tools/execute', listing)[0]['result']['items']] == ['beta']
    assert {slug: logged(slug) - before[slug] for slug in before} == {'alpha': 1, 'beta': 1}


@pytest.mark.parametrize('url', ['http://example.test', 'http://127.0.0.1.evil.test', 'https://user:secret@example.test', 'https://example.test/api',
                                 'https://example.test?q=x', 'file:///tmp/a', 'https://example.test\n', 'http://alpha..localhost'])
def test_origin_rejects_unsafe_or_ambiguous_destinations(url):
    with pytest.raises(ValueError):
        origin(url)


def test_session_files_refuse_links_loose_permissions_and_oversized_content(tmp_path):
    path = tmp_path / 'session'
    HTTPClient('http://127.0.0.1:8000', cookie='evlet_session=' + 'a' * 43, csrf='b' * 64).save(path)
    (tmp_path / 'link').symlink_to(path)
    with pytest.raises(OSError):
        HTTPClient.load(tmp_path / 'link')
    path.chmod(0o644)
    with pytest.raises(ValueError):
        HTTPClient.load(path)
    path.chmod(0o600)
    path.write_text('x' * 16385)
    with pytest.raises(ValueError):
        HTTPClient.load(path)


def test_the_protocol_lifecycle_errors_notifications_input_bounds_and_rate():
    class Client:
        calls = 0

        def get(self, path):
            self.calls += 1
            return {'tools': [{'name': 'discover_models', 'description': 'List models', 'input_schema': {'type': 'object'}, 'kind': 'read'}]}

        def request(self, method, path, body):
            self.calls += 1
            if body['tool'] != 'discover_models':
                raise ConnectorError(404, 'Unknown tool')
            return {'result': {'models': []}}, None
    client = Client()
    server = MCPServer(client)
    assert server.message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})['error']['code'] == -32000
    initialize(server)
    assert 'error' not in server.message({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
    assert invoke(server, 'unknown', {})['error']['code'] == -32602
    # A notification gets no answer and calls nothing.
    before = client.calls
    assert server.message({'jsonrpc': '2.0', 'method': 'tools/call', 'params': {'name': 'discover_models'}}) is None
    assert client.calls == before
    output = io.BytesIO()
    server.serve(io.BytesIO(b'{"jsonrpc":"2.0","id":9,"id":10,"method":"ping"}\nnot-json\n[]\n'), output)
    assert [json.loads(line)['error']['code'] for line in output.getvalue().splitlines()] == [-32700, -32700, -32600]
    output = io.BytesIO()
    server.serve(io.BytesIO(b'x' * (128 * 1024 + 1)), output)
    assert json.loads(output.getvalue())['error']['code'] == -32700
    # Sixty calls a minute: the unknown call above spent one.
    for _ in range(59):
        server.call('discover_models', {})
    with pytest.raises(ConnectorError) as failure:
        server.call('discover_models', {})
    assert failure.value.status == 429


def test_the_client_does_not_follow_redirects_or_forward_the_session(wire):
    client, requests = wire
    with pytest.raises(ConnectorError) as failure:
        client.get('/api/redirect')
    assert failure.value.status == 302 and [path for path, _ in requests] == ['/api/redirect']


@pytest.mark.parametrize('path', ['duplicate', 'nonfinite', 'array', 'oversized', 'text'])
def test_the_client_rejects_unusable_or_unbounded_responses(wire, path):
    with pytest.raises(ConnectorError) as failure:
        wire[0].get('/api/' + path)
    assert failure.value.status == 502


def test_the_client_never_retries_an_uncertain_write(wire):
    client, requests = wire
    with pytest.raises(ConnectorError) as failure:
        client.request('POST', '/api/customer', {'customer_name': 'Once'})
    assert failure.value.status == 503 and 'never retried' in failure.value.message
    assert [path for path, _ in requests] == ['/api/customer']
    with pytest.raises(ConnectorError) as failure:
        client.request('POST', '/api/customer', {'customer_name': 'x' * 65536})
    assert failure.value.status == 413 and len(requests) == 1
