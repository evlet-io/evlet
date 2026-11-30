"""The Tool Engine over /api/_tools: one tool list for Eva, MCP and the API, the person's permissions, approvals and one log."""

import json

import pytest

from evlet import Column, Database, Integer, Model, Registry, Report, Rule, State, Text, api
from evlet.auth import KeyAccess, User
from evlet.connector import ConnectorError
from evlet.services import Endpoint
from evlet.tools import BY_NAME, ApprovalNeeded, arguments, redacted
from support import client
from support_ai import add_user, key, start, user_id


class Ticket(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    title = Text(required=True)
    copies = Integer(default=0)


class Tickets(Report):
    title = 'Tickets'
    permissions = ('admin',)
    term = Text(default='')
    columns = (Column('id', type='integer'), Column('name'), Column('title'), Column('copies', type='integer'))

    def run(self):
        filters = {'title__contains': self.term} if self.term else {}
        return self.context.list(Ticket, filters=filters, limit=self.context.limit, offset=self.context.offset)


@api(method='GET', permission=(Ticket, 'read'))
def count_tickets(context, term: str = ''):
    return {'count': context.count(Ticket, filters={'title': term} if term else {})}


@api(permission=(Ticket, 'update'), tool=True)
def rename_ticket(context, ticket: str, name: str):
    """Rename one ticket."""
    context.update(Ticket, ticket, title=name)
    return {'renamed': ticket}


class Shipment(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update'))}
    title = Text(default='')
    docstate = State(
        State.Step('draft'), State.Step('packed'), State.Step('sent', final=True), State.Step('lost', final=True),
        rules=(State.Move('draft', 'packed', 'Pack', key='packed'),
               State.Move('packed', 'sent', 'Send', key='sent', by=('admin',)),
               State.Move(('draft', 'packed'), 'lost', 'Mark lost', key='lost')))


@pytest.fixture
def app(tmp_path):
    return start(Database(tmp_path / 'tools.sqlite3', Registry(Ticket)), reports=(Tickets,), apis=(
        Endpoint('test.count', count_tickets, 'GET', (Ticket, 'read')),
        Endpoint('test.rename', rename_ticket, 'POST', (Ticket, 'update'), tool=True)))


@pytest.fixture
def moves(tmp_path):
    return start(Database(tmp_path / 'moves.sqlite3', Registry(Shipment)))


def execute(caller, tool, **values):
    return caller('POST', '/api/_tools/execute', {'tool': tool, 'arguments': values})


def test_the_listing_follows_the_callers_access_and_the_app(app):
    names = {tool['name'] for tool in client(app)('GET', '/api/_tools')[1]['tools']}
    assert {'list_records', 'create_record', 'run_report', 'list_reports', 'list_services', 'call_service', 'delete_record'} <= names
    # No jobs, actions or State in this app, and Eva's own file tool is Eva's.
    assert not {'job_status', 'run_action', 'change_state', 'create_file'} & names
    reader = {tool['name']: tool for tool in key(app, 'admin', 'read')('GET', '/api/_tools')[1]['tools']}
    assert all(tool['kind'] == 'read' for tool in reader.values()) and 'list_records' in reader
    assert reader['list_records']['input_schema']['additionalProperties'] is False


def test_api_key_calls_run_as_the_key_and_are_logged_without_values(app):
    writer, reader = key(app, 'admin', 'write'), key(app, 'admin', 'read')
    created = execute(writer, 'create_record', model='ticket', values={'title': 'Leak'})
    assert created[0] == 200 and created[1]['result']['title'] == 'Leak'
    ticket = created[1]['result']['id']
    assert execute(reader, 'list_records', model='ticket')[1]['result']['total'] == 1
    # A read-only key's writes are refused through the tool route too.
    assert execute(reader, 'update_record', model='ticket', id=ticket, values={'title': 'Changed'})[0] == 403
    assert execute(reader, 'list_records', model='ticket', limit=1000)[0] == 422
    assert execute(reader, 'drop_tables')[0] == 404
    report = execute(reader, 'run_report', report='Tickets', filters={'term': 'Le'})
    assert report[0] == 200 and report[1]['result']['total'] == 1 and report[1]['result']['view'] == '/reports/Tickets?term=Le'
    assert execute(reader, 'list_reports')[1]['result']['reports'][0]['name'] == 'Tickets'
    # The API asks no approval: the key is the person's own program.
    assert execute(writer, 'update_record', model='ticket', id=ticket, values={'title': 'Fixed'})[1]['result']['title'] == 'Fixed'
    assert execute(writer, 'delete_record', model='ticket', id=ticket)[1]['result'] == {'deleted': True}
    log = client(app)('GET', '/api/_controls/tools?origin=api')[1]['items']
    assert [(item['tool'], item['outcome'], item['client']) for item in log][:3] == [
        ('delete_record', 'ok', 'write script'), ('update_record', 'ok', 'write script'), ('list_reports', 'ok', 'read script')]
    assert ('update_record', 'denied') in [(item['tool'], item['outcome']) for item in log]
    assert all('Leak' not in json.dumps(item) and 'Fixed' not in json.dumps(item) for item in log)
    update = next(item for item in log if item['tool'] == 'update_record' and item['outcome'] == 'ok')
    assert update['inputs'] == {'model': 'ticket', 'id': ticket, 'values': ['title']}


def test_only_opted_in_services_are_tools(app):
    admin = client(app)
    ticket = admin('POST', '/api/ticket', {'title': 'Old'})[1]['id']
    services = execute(admin, 'list_services')[1]['result']['services']
    assert [service['name'] for service in services] == ['test.rename']
    assert services[0]['description'] == 'Rename one ticket.' and services[0]['arguments']['required'] == ['ticket', 'name']
    assert execute(admin, 'call_service', service='test.count')[0] == 404
    assert execute(admin, 'call_service', service='test.rename', arguments={'ticket': ticket, 'name': 'New'})[1]['result'] == {'renamed': ticket}
    assert admin('GET', f'/api/ticket/{ticket}')[1]['title'] == 'New'
    with pytest.raises(ValueError):
        api(permission=(Ticket, 'read'), public=True, tool=True)


def test_approvals_are_answered_only_by_their_person_in_a_session(app):
    admin = client(app)
    assert admin('GET', '/api/_tools/approvals')[1] == {'items': []}
    assert admin('POST', '/api/_tools/approvals/1', {'approve': True})[0] == 404
    assert key(app, 'admin', 'write')('GET', '/api/_tools/approvals')[0] == 403


@pytest.mark.parametrize('tool,values', [
    ('update_record', {'model': 'ticket', 'id': '0000000000001'}),
    ('update_record', {'model': '../auth', 'id': '0000000000001', 'values': {}}),
    ('change_state', {'model': 'ticket', 'id': '0000000000001', 'operation': 'post'}),
    ('change_state', {'model': 'ticket', 'id': '0000000000001', 'rule': '../actions/delete'}),
])
def test_arguments_are_checked_against_the_tool_schema(tool, values):
    with pytest.raises(ConnectorError):
        arguments(BY_NAME[tool], values)


def test_logged_inputs_keep_names_not_values():
    assert redacted({'model': 'x', 'values': {'salary': 1}, 'search': 'secret', 'filters': {'email': 'a@b'}}) == \
        {'model': 'x', 'values': ['salary'], 'search': '…', 'filters': ['email']}


def test_change_state_makes_moves_through_the_move_route(moves):
    admin, editor = client(moves), add_user(moves, 'editor')
    assert 'change_state' in {tool['name'] for tool in editor('GET', '/api/_tools')[1]['tools']}
    shipment = admin('POST', '/api/shipment', {'title': 'Box'})[1]['id']
    moved = execute(editor, 'change_state', model='shipment', id=shipment, rule='packed')
    assert moved[0] == 200 and moved[1]['result']['docstate'] == 'packed'
    # A move for other roles is refused as the route refuses it.
    assert execute(editor, 'change_state', model='shipment', id=shipment, rule='sent')[0] == 403
    assert admin('GET', f'/api/shipment/{shipment}')[1]['docstate'] == 'packed'
    assert execute(admin, 'change_state', model='shipment', id=shipment, rule='draft')[0] == 404
    assert execute(admin, 'change_state', model='shipment', id=shipment, rule='sent')[1]['result']['docstate'] == 'sent'
    assert execute(admin, 'change_state', model='shipment', id=shipment, rule='lost')[0] == 409
    assert execute(admin, 'change_state', model='shipment', id=shipment, rule='a/../b')[0] == 422
    log = admin('GET', '/api/_controls/tools?tool=change_state')[1]['items']
    assert [item['outcome'] for item in log] == ['failed', 'failed', 'ok', 'failed', 'denied', 'ok']
    assert log[-1]['inputs'] == {'model': 'shipment', 'id': shipment, 'rule': 'packed'}


def test_an_assistant_asks_before_a_move_and_never_for_one_the_role_lacks(moves):
    admin = client(moves)
    add_user(moves, 'editor')
    shipment = admin('POST', '/api/shipment', {'title': 'Box'})[1]['id']
    eva = User(user_id(moves, 'editor'), 'editor', 'editor', access=KeyAccess(True, None, None, None, 'eva'))
    tools = moves.business.tools
    with pytest.raises(ApprovalNeeded) as asked:
        tools.execute(eva, 'change_state', {'model': 'shipment', 'id': shipment, 'rule': 'packed'})
    assert asked.value.approval['summary']['group'] == 'confirm' and asked.value.approval['summary']['operation'] == 'packed'
    # A move into a final state is destructive.
    with pytest.raises(ApprovalNeeded) as asked:
        tools.execute(eva, 'change_state', {'model': 'shipment', 'id': shipment, 'rule': 'lost'})
    assert asked.value.approval['summary']['group'] == 'destructive'
    # Nobody is asked to approve a move that does not start here, or one for another role.
    with pytest.raises(ConnectorError) as refused:
        tools.execute(eva, 'change_state', {'model': 'shipment', 'id': shipment, 'rule': 'sent'})
    assert refused.value.status == 409
    admin('POST', f'/api/shipment/{shipment}/moves/packed', {}, headers={b'if-match': admin('GET', f'/api/shipment/{shipment}')[2][b'etag']})
    with pytest.raises(ConnectorError) as refused:
        tools.execute(eva, 'change_state', {'model': 'shipment', 'id': shipment, 'rule': 'sent'})
    assert refused.value.status == 403
    assert len(tools.approvals(eva, pending_only=True)) == 2
