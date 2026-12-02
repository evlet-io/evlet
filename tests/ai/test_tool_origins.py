"""An app's own tools for Eva only or MCP only: @api(tool='eva' or 'mcp'), on real SQLite through the Tool Engine."""

import pytest

from evlet import Database, Model, Registry, Rule, Text, api
from evlet.auth import KeyAccess, User
from evlet.connector import ConnectorError
from evlet.services import Endpoint
from support import client
from support_ai import start


class Note(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    title = Text(required=True)


@api(method='GET', permission=(Note, 'read'), tool=True)
def count_notes(context):
    """How many notes there are."""
    return {'count': context.count(Note)}


@api(method='GET', permission=(Note, 'read'), tool='eva')
def eva_titles(context):
    """Note titles, for Eva only."""
    return {'titles': [note.title for note in context.list(Note, limit=10)['rows']]}


@api(method='GET', permission=(Note, 'read'), tool='mcp')
def mcp_digest(context):
    """Every note, for MCP clients only."""
    return {'notes': len(context.list(Note, limit=100)['rows'])}


ORIGINS = {'eva': KeyAccess(True, None, None, None, 'eva'), 'schedule': KeyAccess(True, None, None, None, 'schedule'),
           'mcp': KeyAccess(True, None, None, 7), 'api': KeyAccess(True, None, 1)}
SERVICES = {'test.count': {'eva', 'schedule', 'mcp', 'api'}, 'test.eva': {'eva', 'schedule'}, 'test.mcp': {'mcp'}}


@pytest.fixture
def app(tmp_path):
    app = start(Database(tmp_path / 'origins.sqlite3', Registry(Note)), apis=(
        Endpoint('test.count', count_notes, 'GET', (Note, 'read'), tool=True),
        Endpoint('test.eva', eva_titles, 'GET', (Note, 'read'), tool='eva'),
        Endpoint('test.mcp', mcp_digest, 'GET', (Note, 'read'), tool='mcp')))
    admin = client(app)
    assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': 'mcp.allow_writes', 'value': True}]})[0] == 200
    assert admin('POST', '/api/note', {'title': 'First'})[0] == 201
    return app


def caller(origin):
    return User(1, 'admin', 'admin', access=ORIGINS[origin])


@pytest.mark.parametrize('origin', sorted(ORIGINS))
def test_each_origin_lists_and_calls_only_the_services_offered_to_it(app, origin):
    tools = app.business.tools
    listed = tools.execute(caller(origin), 'list_services', {})['services']
    assert {service['name'] for service in listed} == {name for name, origins in SERVICES.items() if origin in origins}
    for name, origins in SERVICES.items():
        if origin in origins:
            assert tools.execute(caller(origin), 'call_service', {'service': name, 'arguments': {}})
            continue
        with pytest.raises(ConnectorError) as refused:
            tools.execute(caller(origin), 'call_service', {'service': name, 'arguments': {}})
        assert refused.value.status == 403 and 'only' in refused.value.message


def test_the_listing_says_who_a_service_is_for(app):
    tools = app.business.tools
    eva = {service['name']: service['offered_to'] for service in tools.execute(caller('eva'), 'list_services', {})['services']}
    mcp = {service['name']: service['offered_to'] for service in tools.execute(caller('mcp'), 'list_services', {})['services']}
    assert eva == {'test.count': ['eva', 'mcp'], 'test.eva': ['eva']}
    assert mcp == {'test.count': ['eva', 'mcp'], 'test.mcp': ['mcp']}


def test_a_refused_origin_is_logged_as_denied_and_the_route_is_unaffected(app):
    tools = app.business.tools
    with pytest.raises(ConnectorError, match='offered to Eva only'):
        tools.execute(caller('mcp'), 'call_service', {'service': 'test.eva', 'arguments': {}})
    with pytest.raises(ConnectorError, match='offered to MCP clients only'):
        tools.execute(caller('eva'), 'call_service', {'service': 'test.mcp', 'arguments': {}})
    assert tools.execute(caller('schedule'), 'call_service', {'service': 'test.eva', 'arguments': {}}) == {'titles': ['First']}
    admin = client(app)
    mcp_log = admin('GET', '/api/_controls/tools?origin=mcp&tool=call_service')[1]['items']
    eva_log = admin('GET', '/api/_controls/tools?origin=eva&tool=call_service')[1]['items']
    assert [(item['outcome'], item['error']) for item in mcp_log] == [('denied', 'This service is offered to Eva only, not to MCP clients or API keys.')]
    assert [(item['outcome'], item['error']) for item in eva_log] == [('denied', 'This service is offered to MCP clients only, not to Eva or API keys.')]
    # Plain API callers reach every service at its own route.
    assert admin('GET', '/api/_services/test.eva')[1] == {'titles': ['First']}
    assert admin('GET', '/api/_services/test.mcp')[1] == {'notes': 1}


def test_a_person_without_the_permission_learns_nothing_about_the_limit(app):
    with pytest.raises(ConnectorError) as refused:
        app.business.tools.execute(User(1, 'viewer', 'viewer', access=ORIGINS['mcp']), 'call_service', {'service': 'test.eva', 'arguments': {}})
    assert refused.value.status in (403, 404) and 'only' not in str(refused.value)


@pytest.mark.parametrize('value', ['both', 'MCP', 'schedule', 1, 0, None, ('eva',)])
def test_other_tool_values_are_refused(value):
    with pytest.raises(ValueError):
        api(method='GET', permission=(Note, 'read'), tool=value)
    with pytest.raises(ValueError):
        Endpoint('test.bad', count_notes, 'GET', (Note, 'read'), tool=value)


def test_public_endpoints_still_cannot_be_tools():
    for value in (True, 'eva', 'mcp'):
        with pytest.raises(ValueError):
            api(method='GET', permission=(Note, 'read'), public=True, tool=value)
