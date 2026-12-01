"""OAuth 2.1 for remote MCP at /_/mcp: metadata, registration, consent, PKCE codes, token rotation, revocation and limits."""

import base64
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import evlet.assistants
from evlet.controls import grant
from support import client, http
from support_ai import (CALLBACK, ORIGIN, allow_mcp, authorize_query, code_for, connect, form, pkce, raw, register, rpc, tool,
                        user_id)


def test_metadata_and_the_bearer_challenge(secured):
    status, resource, _ = raw(secured, 'GET', '/.well-known/oauth-protected-resource/_/mcp')
    assert status == 200 and resource['resource'] == ORIGIN + '/_/mcp' and resource['authorization_servers'] == [ORIGIN]
    assert raw(secured, 'GET', '/.well-known/oauth-protected-resource')[1]['resource'] == ORIGIN
    server = raw(secured, 'GET', '/.well-known/oauth-authorization-server')[1]
    assert server['issuer'] == ORIGIN and server['code_challenge_methods_supported'] == ['S256']
    assert server['token_endpoint'] == ORIGIN + '/_/oauth/token' and server['registration_endpoint'] == ORIGIN + '/_/oauth/register'
    assert raw(secured, 'GET', '/.well-known/oauth-authorization-server/_/mcp')[0] == 404
    status, _, headers = rpc(secured, 'evm_' + 'a' * 43, 'ping')
    assert status == 401
    assert b'resource_metadata="http://127.0.0.1:8000/.well-known/oauth-protected-resource/_/mcp"' in headers[b'www-authenticate']
    assert raw(secured, 'GET', '/_/mcp')[0] == 405
    assert raw(secured, 'GET', '/_/other')[0] == 404
    assert raw(secured, 'GET', '/.well-known/oauth-authorization-server', headers={b'origin': b'https://evil.test'})[0] == 403


def test_only_the_primary_host_serves_mcp_and_oauth(secured):
    for method, path in (('GET', '/.well-known/oauth-authorization-server'), ('GET', '/.well-known/oauth-protected-resource'),
                         ('POST', '/_/oauth/register'), ('POST', '/_/mcp'), ('GET', '/_/oauth/authorize')):
        assert raw(secured, method, path, b'{}', {b'content-type': b'application/json'}, host=b'portal.localhost:8000')[0] == 404


def test_consent_page_is_the_desk_shell_with_its_csp(secured):
    status, page, headers = raw(secured, 'GET', '/_/oauth/authorize?client_id=x')
    assert status == 200 and b'<div id="evlet-app">' in page and b"frame-ancestors 'none'" in headers[b'content-security-policy']


def test_full_flow_rotates_refresh_tokens_and_revokes(secured):
    client_id, tokens, _ = connect(secured)
    init = rpc(secured, tokens['access_token'], 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'Claude', 'version': '1'}})[1]
    assert init['result']['protocolVersion'] == '2025-06-18' and init['result']['capabilities'] == {'tools': {}}
    assert rpc(secured, tokens['access_token'], 'notifications/initialized', id=None)[0] == 202
    assert tool(secured, tokens['access_token'], 'discover_models', {})['structuredContent']['total'] >= 1
    refresh = {'grant_type': 'refresh_token', 'refresh_token': tokens['refresh_token'], 'client_id': client_id}
    # A public client sends no secret.
    assert form(secured, '/_/oauth/token', {**refresh, 'client_secret': 'whatever'})[0] == 401
    status, fresh, _ = form(secured, '/_/oauth/token', refresh)
    assert status == 200 and fresh['refresh_token'] != tokens['refresh_token']
    assert rpc(secured, tokens['access_token'], 'ping')[0] == 401 and rpc(secured, fresh['access_token'], 'ping')[0] == 200
    # Another client can't use this client's refresh token.
    other = register(secured)[1]
    assert form(secured, '/_/oauth/token', {**refresh, 'refresh_token': fresh['refresh_token'], 'client_id': other['client_id']})[1]['error'] == 'invalid_grant'
    # Replaying a rotated refresh token signs the connection out.
    status, replay, _ = form(secured, '/_/oauth/token', refresh)
    assert status == 400 and replay['error'] == 'invalid_grant'
    assert rpc(secured, fresh['access_token'], 'ping')[0] == 401
    assert form(secured, '/_/oauth/token', {**refresh, 'refresh_token': fresh['refresh_token']})[0] == 400
    # Revoking either token ends the connection.
    client_id, tokens, _ = connect(secured)
    assert form(secured, '/_/oauth/revoke', {'token': tokens['refresh_token'], 'client_id': client_id})[0] == 200
    assert rpc(secured, tokens['access_token'], 'ping')[0] == 401
    assert form(secured, '/_/oauth/token', {**refresh, 'refresh_token': tokens['refresh_token'], 'client_id': client_id})[1]['error'] == 'invalid_grant'
    with secured.database._connection() as connection:
        stored = json.dumps([list(row) for table in ('evlet_mcp_tokens', 'evlet_oauth_codes', 'evlet_audit') for row in connection.execute(f'SELECT * FROM {table}')])
        details = [row[0] for row in connection.execute("SELECT detail FROM evlet_audit WHERE area='MCP'")]
    assert tokens['access_token'] not in stored and tokens['refresh_token'] not in stored and tokens['access_token'][4:] not in stored
    assert 'Client connected, can make changes' in details and 'Signed out by the client' in details


def test_codes_are_single_use_and_bound_to_client_redirect_and_verifier(secured):
    allow_mcp(secured)
    registered = register(secured)[1]
    verifier, challenge = pkce()
    person = client(secured, 'editor')
    query = authorize_query(registered['client_id'], challenge)
    # Consent needs the session's CSRF token.
    assert http(secured, 'POST', '/api/_oauth/authorize', {'query': query, 'approve': True}, cookie=person.cookie)[0] == 403
    code = parse_qs(urlsplit(person('POST', '/api/_oauth/authorize', {'query': query, 'approve': True})[1]['redirect']).query)['code'][0]
    with secured.database._connection() as connection:
        assert connection.execute("SELECT detail FROM evlet_audit WHERE area='MCP' ORDER BY id DESC").fetchone()[0] == 'Consent given'
    exchange = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': CALLBACK, 'client_id': registered['client_id'], 'code_verifier': verifier}
    other = register(secured)[1]
    for wrong in ({'code_verifier': pkce()[0]}, {'redirect_uri': CALLBACK + '/x'}, {'client_id': other['client_id']}):
        assert form(secured, '/_/oauth/token', {**exchange, **wrong})[1]['error'] == 'invalid_grant'
    assert form(secured, '/_/oauth/token', {**exchange, 'client_id': 'mcp_unknown'})[0] == 401
    status, tokens, _ = form(secured, '/_/oauth/token', exchange)
    assert status == 200
    with secured.database._connection() as connection:
        assert connection.execute("SELECT detail FROM evlet_audit WHERE area='MCP' ORDER BY id DESC").fetchone()[0] == 'Client connected'
    # Replaying the code signs its connection out.
    assert form(secured, '/_/oauth/token', exchange)[1]['error'] == 'invalid_grant'
    assert rpc(secured, tokens['access_token'], 'ping')[0] == 401
    denied = person('POST', '/api/_oauth/authorize', {'query': query, 'approve': False})[1]['redirect']
    assert parse_qs(urlsplit(denied).query) == {'error': ['access_denied'], 'state': ['xyz'], 'iss': [ORIGIN]}


@pytest.mark.parametrize('uri', ['http://evil.example/cb', 'javascript:alert(1)', 'https://claude.ai/cb#frag', 'https://user:pw@claude.ai/cb',
                                 '/relative', 'myapp:/cb', 'https://claude.ai/c b', 'https://cläude.ai/cb'])
def test_registration_rejects_unsafe_redirect_uris(secured, uri):
    status, data, _ = register(secured, (uri,))
    assert status == 400 and data['error'] == 'invalid_redirect_uri'


def test_authorize_never_redirects_to_unregistered_addresses(secured):
    allow_mcp(secured)
    registered = register(secured, (CALLBACK, 'http://127.0.0.1:33418/callback', 'com.example.app:/cb'))[1]
    _, challenge = pkce()
    person = client(secured, 'editor')
    for redirect in (CALLBACK + 'x', CALLBACK + '/../evil', 'https://evil.example/api/mcp/auth_callback', 'http://127.0.0.1:33419/callback'):
        status, data, _ = person('GET', '/api/_oauth/authorize?' + authorize_query(registered['client_id'], challenge, redirect))
        assert status == 400 and 'address' in data['error']
    assert person('GET', '/api/_oauth/authorize?' + authorize_query('mcp_unknown', challenge))[0] == 400
    for extra in ({'code_challenge_method': 'plain'}, {'code_challenge': 'short'}, {'response_type': 'token'}, {'resource': 'https://other.test/_/mcp'}):
        assert person('GET', '/api/_oauth/authorize?' + authorize_query(registered['client_id'], challenge, **extra))[0] == 400
    assert person('GET', '/api/_oauth/authorize?' + authorize_query(registered['client_id'], challenge, 'http://127.0.0.1:33418/callback'))[0] == 200
    assert http(secured, 'GET', '/api/_oauth/authorize?' + authorize_query(registered['client_id'], challenge))[0] == 401


def test_registration_and_token_endpoints_are_rate_limited_per_network(secured):
    for _ in range(20):
        assert register(secured)[0] == 201
    assert register(secured)[0] == 429
    other = raw(secured, 'POST', '/_/oauth/register', json.dumps({'redirect_uris': [CALLBACK]}).encode(), {b'content-type': b'application/json'}, address='10.0.0.9')
    assert other[0] == 201
    refresh = {'grant_type': 'refresh_token', 'refresh_token': 'x', 'client_id': 'mcp_none'}
    for _ in range(60):
        form(secured, '/_/oauth/token', refresh)
    assert form(secured, '/_/oauth/token', refresh)[0] == 429
    # Behind a trusted proxy, the address it reports is the one counted.
    secured.business.auth.client_address = lambda scope: '10.1.1.1'
    assert form(secured, '/_/oauth/token', refresh)[0] == 401


def test_confidential_clients_need_their_secret(secured):
    status, registered, _ = register(secured, token_endpoint_auth_method='client_secret_basic')
    assert status == 201 and registered['client_secret'].startswith('evs_')
    headers = {b'content-type': b'application/x-www-form-urlencoded'}
    body = b'grant_type=refresh_token&refresh_token=x'
    wrong = base64.b64encode(f"{registered['client_id']}:wrong".encode())
    status, data, response = raw(secured, 'POST', '/_/oauth/token', body, {**headers, b'authorization': b'Basic ' + wrong})
    assert status == 401 and data['error'] == 'invalid_client' and response[b'www-authenticate'] == b'Basic'
    right = base64.b64encode(f"{registered['client_id']}:{registered['client_secret']}".encode())
    status, data, _ = raw(secured, 'POST', '/_/oauth/token', body, {**headers, b'authorization': b'Basic ' + right})
    assert status == 400 and data['error'] == 'invalid_grant'
    # A basic client may not send its secret in the form.
    assert form(secured, '/_/oauth/token', {'grant_type': 'refresh_token', 'refresh_token': 'x', 'client_id': registered['client_id'],
                                            'client_secret': registered['client_secret']})[0] == 401
    with secured.database._connection() as connection:
        assert registered['client_secret'] not in json.dumps([list(row) for row in connection.execute('SELECT * FROM evlet_oauth_clients')])


def test_unused_codes_end_with_sessions_password_changes_and_break_glass(secured):
    admin = client(secured)
    editor = user_id(secured, 'editor')
    exchange = code_for(secured)
    admin('PATCH', f'/api/_controls/users/{editor}', {'sessions': 'end'})
    assert form(secured, '/_/oauth/token', exchange)[1]['error'] == 'invalid_grant'
    exchange = code_for(secured)
    admin('PATCH', f'/api/_controls/users/{editor}', {'password': 'another long test password'})
    assert form(secured, '/_/oauth/token', exchange)[1]['error'] == 'invalid_grant'
    _, tokens, _ = connect(secured, 'viewer')
    exchange = code_for(secured, 'viewer')
    grant(secured.database.path, 'viewer')
    assert rpc(secured, tokens['access_token'], 'ping')[0] == 401
    assert form(secured, '/_/oauth/token', exchange)[1]['error'] == 'invalid_grant'


def test_registration_cap_ignores_signed_out_connections_and_recovers(secured, monkeypatch):
    monkeypatch.setattr(evlet.assistants, 'MAX_CLIENTS', 3)
    for _ in range(3):
        connect(secured, 'editor')
    status, data, _ = register(secured)
    assert status == 503 and data['error'] == 'temporarily_unavailable'
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_oauth_clients SET created_at=0')
        tx.connection.execute('UPDATE evlet_mcp_clients SET revoked_at=1')
    assert register(secured)[0] == 201
    secured.business.assistants.pruned = 0
    secured.business.assistants.prune()
    with secured.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_mcp_clients').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM evlet_oauth_clients').fetchone()[0] == 1


def test_a_person_has_a_bounded_number_of_connected_assistants(secured, monkeypatch):
    monkeypatch.setattr(evlet.assistants, 'MAX_PER_USER', 2)
    connect(secured, 'editor')
    connect(secured, 'editor')
    registered = register(secured)[1]
    _, challenge = pkce()
    status, data, _ = client(secured, 'editor')('POST', '/api/_oauth/authorize', {'query': authorize_query(registered['client_id'], challenge), 'approve': True})
    assert status == 409 and 'Disconnect one' in data['error']


def test_portal_roles_lose_their_assistants(secured):
    client_id, tokens, _ = connect(secured, 'editor')
    assert tool(secured, tokens['access_token'], 'discover_models', {})['structuredContent']['models']
    with secured.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_users SET role='portal' WHERE username='editor'")
    assert rpc(secured, tokens['access_token'], 'tools/list')[0] == 401
    status, payload, _ = form(secured, '/_/oauth/token', {'grant_type': 'refresh_token', 'refresh_token': tokens['refresh_token'], 'client_id': client_id})
    assert status == 400 and payload['error'] == 'invalid_grant'
