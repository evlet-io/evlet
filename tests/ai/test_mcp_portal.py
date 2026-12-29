"""A portal that connects its people's assistants (Frontend.assistants): OAuth and /_/mcp on its host, with its own services as the tools."""

import json
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from evlet import ApiScope, AppDefinition, Application, Frontend, Host, LocalAuth, Policy, Rule
from evlet.auth import AccessError
from evlet.models import ValidationError
from evlet.routing import resolve_routes
from evlet.services import Endpoint
from examples.playground.models import Customer, registry
from support_ai import CALLBACK, connect, form, mcp_settings, pkce, raw, rpc
from support_web import DESK, PORTAL, add_user, sign_in

HOST = 'http://' + PORTAL.decode()


def note_read(context, name: str):
    """Read a note."""
    return {'name': name, 'by': context.user.username}


def note_write(context, name: str, text: str = ''):
    """Write a note."""
    if name == 'bad':
        raise ValidationError({'name': 'Choose another name'})
    return {'saved': name}


def forward(context, name: str):
    """Ask another system, during which this database stays free for others."""
    with context._business.database.transaction(), pytest.raises(AccessError):
        context.create(Customer, title=name)
    return {'sent': name}


ENDPOINTS = (Endpoint('shop.forward', forward, 'POST', (Customer, 'read'), tool='mcp', readonly=True),
             Endpoint('shop.note_read', note_read, 'GET', (Customer, 'read'), tool='mcp'),
             Endpoint('shop.note_write', note_write, 'POST', (Customer, 'read'), tool='mcp'),
             Endpoint('shop.plain', note_read, 'GET', (Customer, 'read')),  # in the scope, not a tool
             Endpoint('shop.staff', note_read, 'GET', (Customer, 'read'), tool='mcp'))  # a tool, not in the scope


def make(secured, folder, **values):
    (folder / 'shop').mkdir(exist_ok=True)
    (folder / 'shop' / 'index.html').write_text('<!doctype html><title>Shop</title>')
    front = Frontend('front', kind='static', dist='shop', path='/shop', auth='portal', api=('shop.portal',), **values)
    scope = ApiScope('portal', endpoints=('shop.forward', 'shop.note_read', 'shop.note_write', 'shop.plain'))
    routes = resolve_routes([('shop', AppDefinition(frontends=(front,), api_scopes=(scope,)))], None,
                            {'hosts': (Host('portal.localhost', root=front),)}, port=8000, roots={'shop': folder})
    auth = LocalAuth(secured.database, origins=routes.origins(), realms=routes.realms(), secure_cookies=False)
    app = Application(secured.database, auth=auth, routes=routes, apis=ENDPOINTS,
                      policy=Policy(registry, rules={('portal', Customer): Rule(('read',))}))
    app.initialize()
    add_user(app, 'buyer', 'portal')
    return app


@pytest.fixture
def shop(secured, tmp_path):
    return make(secured, tmp_path, assistants='/connect')


def call(app, token, method, params=None, host=PORTAL):
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, **({'params': params} if params is not None else {})}).encode()
    return raw(app, 'POST', '/_/mcp', body, {b'content-type': b'application/json', b'authorization': b'Bearer ' + token.encode()}, host=host)


def tool(app, token, service, **arguments):
    return call(app, token, 'tools/call', {'name': service, 'arguments': arguments})[1]


def join(app, allow_changes=True):
    """Connect buyer's assistant on the portal host. Returns (client id, tokens, buyer)."""
    buyer = sign_in(app, 'buyer', PORTAL)[2]
    registered = raw(app, 'POST', '/_/oauth/register', json.dumps({'client_name': 'Claude', 'redirect_uris': [CALLBACK]}).encode(),
                     {b'content-type': b'application/json'}, host=PORTAL)[1]
    verifier, challenge = pkce()
    query = urlencode({'response_type': 'code', 'client_id': registered['client_id'], 'redirect_uri': CALLBACK, 'code_challenge': challenge,
                       'code_challenge_method': 'S256', 'state': 'xyz', 'resource': HOST + '/_/mcp'})
    status, _, headers = raw(app, 'GET', '/_/oauth/authorize?' + query, host=PORTAL)
    assert status == 302 and headers[b'location'].decode() == '/connect?' + query  # the portal's own page asks
    assert raw(app, 'GET', '/connect?' + query, host=PORTAL)[0] == 200
    status, info, _ = buyer('GET', '/api/_oauth/authorize?' + query)
    assert status == 200 and info['client'] == 'Claude' and info['user'] == 'buyer', info
    status, approved, _ = buyer('POST', '/api/_oauth/authorize', {'query': query, 'approve': True, 'allow_changes': allow_changes})
    assert status == 200, approved
    code = {name: values[0] for name, values in parse_qs(urlsplit(approved['redirect']).query).items()}
    assert code['iss'] == HOST
    exchange = {'grant_type': 'authorization_code', 'code': code['code'], 'redirect_uri': CALLBACK, 'client_id': registered['client_id'], 'code_verifier': verifier}
    assert form(app, '/_/oauth/token', exchange)[1]['error'] == 'invalid_grant'  # the desk's host gives a portal's person nothing
    status, tokens, _ = form(app, '/_/oauth/token', exchange, host=PORTAL)
    assert status == 200, tokens
    return registered['client_id'], tokens, buyer


def test_the_portal_host_describes_itself(shop):
    resource = raw(shop, 'GET', '/.well-known/oauth-protected-resource/_/mcp', host=PORTAL)[1]
    assert resource['resource'] == HOST + '/_/mcp' and resource['authorization_servers'] == [HOST]
    assert raw(shop, 'GET', '/.well-known/oauth-authorization-server', host=PORTAL)[1]['token_endpoint'] == HOST + '/_/oauth/token'
    status, _, headers = call(shop, 'evm_' + 'a' * 43, 'ping')
    assert status == 401 and HOST.encode() in headers[b'www-authenticate']


def test_the_tools_are_the_portals_own_services_by_name(shop):
    mcp_settings(shop, allow_writes=True)
    _, tokens, buyer = join(shop)
    token = tokens['access_token']
    listed = call(shop, token, 'tools/list')[1]['result']['tools']
    assert [(item['name'], item['title'], item['annotations']['readOnlyHint']) for item in listed] == [
        ('forward', 'Forward', False), ('note_read', 'Note read', True), ('note_write', 'Note write', False)]
    assert listed[2]['inputSchema']['required'] == ['name'] and listed[1]['description'] == 'Read a note.'
    assert tool(shop, token, 'note_read', name='a')['result']['structuredContent'] == {'name': 'a', 'by': 'buyer'}
    assert tool(shop, token, 'note_write', name='a')['result']['structuredContent'] == {'saved': 'a'}  # no approval in Evlet
    assert tool(shop, token, 'forward', name='a')['result']['structuredContent'] == {'sent': 'a'}
    refused = tool(shop, token, 'note_write', name='bad')['result']
    assert refused['isError'] and 'Choose another name' in refused['content'][0]['text']
    assert tool(shop, token, 'note_read')['result']['isError']  # name is missing
    for other in ('staff', 'plain', 'list_records', 'call_service', 'discover_models'):
        assert tool(shop, token, other, name='a')['error']['message'] == 'Unknown tool'
    # The person sees and ends the connection on the portal.
    client = buyer('GET', '/api/_settings/me/ai')[1]['clients'][0]
    assert client['client_name'] == 'Claude' and client['calls'] == 5
    assert buyer('DELETE', f"/api/_settings/me/ai/{client['id']}")[0] == 200
    assert call(shop, token, 'ping')[0] == 401


def test_changes_need_the_setting_and_the_persons_choice(shop):
    _, tokens, _ = join(shop)
    names = lambda token: [item['name'] for item in call(shop, token, 'tools/list')[1]['result']['tools']]
    assert names(tokens['access_token']) == ['note_read']
    assert tool(shop, tokens['access_token'], 'note_write', name='a')['result']['isError']
    mcp_settings(shop, allow_writes=True)
    assert names(tokens['access_token']) == ['forward', 'note_read', 'note_write']
    _, reading, _ = join(shop, allow_changes=False)
    assert names(reading['access_token']) == ['note_read']
    assert tool(shop, reading['access_token'], 'note_write', name='a')['result']['isError']


def test_tokens_and_sessions_stay_in_their_realm(shop):
    client_id, tokens, buyer = join(shop)
    assert call(shop, tokens['access_token'], 'ping', host=DESK)[0] == 401
    refresh = {'grant_type': 'refresh_token', 'refresh_token': tokens['refresh_token'], 'client_id': client_id}
    assert form(shop, '/_/oauth/token', refresh)[0] == 400
    fresh = form(shop, '/_/oauth/token', refresh, host=PORTAL)[1]
    assert call(shop, fresh['access_token'], 'ping')[0] == 200
    desk = connect(shop)[1]['access_token']
    assert rpc(shop, desk, 'ping')[0] == 200 and call(shop, desk, 'ping')[0] == 401
    mcp_settings(shop, enabled=False)
    assert call(shop, fresh['access_token'], 'ping')[0] == 403


def test_a_portal_without_the_page_connects_nothing(secured, tmp_path):
    app = make(secured, tmp_path)
    buyer = sign_in(app, 'buyer', PORTAL)[2]
    assert raw(app, 'GET', '/.well-known/oauth-authorization-server', host=PORTAL)[0] == 404
    assert call(app, 'evm_' + 'a' * 43, 'ping')[0] == 404
    assert buyer('GET', '/api/_oauth/authorize')[0] == 404 and buyer('GET', '/api/_settings/me/ai')[0] == 404


@pytest.mark.parametrize('values', [{'auth': 'desk'}, {'auth': None}, {'api': ()}, {'routing': 'pages'}, {'assistants': 'connect'}, {'assistants': '/a/b'}])
def test_only_a_portal_with_a_scope_can_connect_assistants(values):
    with pytest.raises(ValueError, match='assistants'):
        Frontend('shop', **{'kind': 'static', 'dist': 'shop', 'path': '/shop', 'auth': 'portal', 'api': ('shop.portal',), 'assistants': '/connect', **values})
