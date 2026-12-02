"""One person through a session, an API key and an MCP client gets the same answer: rows, fields and operations alike."""

import pytest

from evlet import Policy, Rule
from examples.playground.models import Customer, Project, registry
from support import client, http
from support_ai import allow_mcp, connect, mcp_settings, tool


def outcome(status, payload):
    return ('ok', payload) if status == 200 else ('error', status)


@pytest.fixture
def callers(secured):
    """For editor and viewer: call(name, arguments) by session, API key and MCP, and a visible and a hidden customer."""
    mcp_settings(secured, allow_writes=True)
    allow_mcp(secured)
    admin = client(secured)
    made = {}
    for role in ('editor', 'viewer'):
        person = client(secured, role)
        created = admin('POST', '/api/_controls/keys', {'name': f'{role} key', 'user': role,
                                                        'scope': {'access': 'write' if role == 'editor' else 'read', 'models': None}})
        assert created[0] == 201, created
        bearer = {b'authorization': f"Bearer {created[1]['token']}".encode(), b'x-evlet-request': b''}
        access = connect(secured, role, person=person)[1]['access_token']

        def by_session(name, arguments, person=person):
            status, body, _ = person('POST', '/api/_tools/execute', {'tool': name, 'arguments': arguments})
            return outcome(status, body.get('result') if status == 200 else body)

        def by_key(name, arguments, bearer=bearer):
            status, body, _ = http(secured, 'POST', '/api/_tools/execute', {'tool': name, 'arguments': arguments}, headers=bearer)
            return outcome(status, body.get('result') if status == 200 else body)

        def by_mcp(name, arguments, access=access):
            result = tool(secured, access, name, arguments)
            return ('error', result['structuredContent']['status']) if result['isError'] else ('ok', result['structuredContent'])

        made[role] = {'session': by_session, 'key': by_key, 'mcp': by_mcp}
    # Set after the settings above, so a Controls refresh doesn't replace them.
    secured.business.policy = Policy(registry, rules={
        ('viewer', Customer): Rule(read_fields=('customer_name',), scope=lambda user: {'active': True}),
        ('editor', Customer): Rule(operations=('read', 'update'), read_fields=('customer_name',), write_fields=('customer_name',),
                                   scope=lambda user: {'active': True}),
        ('viewer', Project): Rule(()),
    })
    visible = secured.database.create(Customer, customer_name='Visible', email='seen@example.test', active=True)
    hidden = secured.database.create(Customer, customer_name='Hidden', email='hidden@example.test', active=False)
    return made, str(visible.id), str(hidden.id)


def same(calls, name, arguments):
    answers = {origin: call(name, arguments) for origin, call in calls.items()}
    assert len({repr(answer) for answer in answers.values()}) == 1, answers
    return next(iter(answers.values()))


def test_every_entry_point_follows_row_field_and_operation_rules(callers):
    made, visible, hidden = callers
    for role in ('editor', 'viewer'):
        kind, page = same(made[role], 'list_records', {'model': 'customer'})
        assert kind == 'ok' and page['total'] == 1 and page['items'] == [{'id': visible, 'customer_name': 'Visible'}]
        assert same(made[role], 'get_record', {'model': 'customer', 'id': hidden}) == ('error', 404)
        # Filtering or grouping on a field the role can't read is refused, not answered by inference.
        assert same(made[role], 'list_records', {'model': 'customer', 'filters': {'email': 'seen@example.test'}}) == ('error', 403)
        assert same(made[role], 'aggregate_records', {'model': 'customer', 'measures': 'count:count', 'group_by': 'email'})[0] == 'error'
    assert same(made['viewer'], 'list_records', {'model': 'project'}) == ('error', 403)
    editor, viewer = made['editor'], made['viewer']
    assert same(editor, 'update_record', {'model': 'customer', 'id': visible, 'values': {'email': 'changed@example.test'}}) == ('error', 403)
    assert same(editor, 'update_record', {'model': 'customer', 'id': hidden, 'values': {'customer_name': 'Leaked'}}) == ('error', 404)
    # A delete the role can't make is refused at once, not turned into an approval request.
    assert same(editor, 'delete_record', {'model': 'customer', 'id': visible}) == ('error', 403)
    assert same(viewer, 'create_record', {'model': 'customer', 'values': {'customer_name': 'No'}}) == ('error', 403)
    assert same(viewer, 'update_record', {'model': 'customer', 'id': visible, 'values': {'customer_name': 'No'}}) == ('error', 403)
    for index, call in enumerate(editor.values()):
        kind, record = call('update_record', {'model': 'customer', 'id': visible, 'values': {'customer_name': f'Renamed {index}'}})
        assert kind == 'ok' and record['customer_name'] == f'Renamed {index}'


def test_the_playground_offers_its_service_as_a_tool(secured):
    editor, viewer = client(secured, 'editor'), client(secured, 'viewer')
    project = editor('POST', '/api/project', {'title': 'Fit-out', 'children': {'tasks': [{'title': 'Order', 'done': True}, {'title': 'Fit', 'done': False}]}})
    services = editor('POST', '/api/_tools/execute', {'tool': 'list_services', 'arguments': {}})[1]['result']['services']
    assert [service['name'] for service in services] == ['playground.project_overview']
    body = {'tool': 'call_service', 'arguments': {'service': 'playground.project_overview', 'arguments': {'project': project[1]['id']}}}
    assert editor('POST', '/api/_tools/execute', body)[1]['result'] == {
        'project': 'Fit-out', 'status': 'planned', 'progress': 0, 'budget': '0.00', 'tasks': 2, 'done': 1}
    # The service declares (Project, 'read'): the route checks that, not the tool.
    assert viewer('POST', '/api/_tools/execute', body)[1]['result']['done'] == 1


def test_the_playground_offers_its_digest_to_mcp_clients_only(secured):
    editor = client(secured, 'editor')
    assert editor('POST', '/api/project', {'title': 'Fit-out'})[0] == 201
    body = {'tool': 'call_service', 'arguments': {'service': 'playground.project_digest', 'arguments': {}}}
    status, refused, _ = editor('POST', '/api/_tools/execute', body)
    assert status == 403 and 'MCP clients only' in str(refused)
    # Its own route is a plain service: the limit is only on which AI entry point may use it as a tool.
    assert editor('GET', '/api/_services/playground.project_digest')[1] == [{'project': 'Fit-out', 'status': 'planned', 'progress': 0}]
    mcp_settings(secured, allow_writes=True)
    allow_mcp(secured)
    access = connect(secured, 'editor', person=editor)[1]['access_token']
    listed = tool(secured, access, 'list_services', {})['structuredContent']['services']
    assert {service['name']: service['offered_to'] for service in listed} == {
        'playground.project_overview': ['eva', 'mcp'], 'playground.project_digest': ['mcp']}
    called = tool(secured, access, 'call_service', {'service': 'playground.project_digest', 'arguments': {}})
    assert not called['isError'] and called['structuredContent'] == [{'project': 'Fit-out', 'status': 'planned', 'progress': 0}]
