"""Assistant registration and consent: a bounded registration table and where a cancelled consent sends the browser."""

from urllib.parse import parse_qs, urlsplit

import evlet.assistants
from support import client
from support_access import CALLBACK, allow_assistants, authorize_query, connect, pkce, register


def test_a_full_registration_table_makes_room_from_stale_unconnected_clients(secured, monkeypatch):
    monkeypatch.setattr(evlet.assistants, 'MAX_CLIENTS', 2)
    connect(secured, 'editor')
    assert register(secured)[0] == 201
    # Both fresh: nothing may be removed yet.
    status, data, _ = register(secured)
    assert status == 503 and data['error'] == 'temporarily_unavailable'
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_oauth_clients SET created_at=created_at-3600')
    # The stale, never connected registration makes way; the connected one stays.
    status, fresh, _ = register(secured)
    assert status == 201
    with secured.database._connection() as connection:
        ids = {row[0] for row in connection.execute('SELECT id FROM evlet_oauth_clients')}
        connected = {row[0] for row in connection.execute('SELECT oauth_client FROM evlet_mcp_clients')}
    assert len(ids) == 2 and connected <= ids and fresh['client_id'] in ids
    assert register(secured)[0] == 503


def test_cancelling_consent_redirects_only_to_clients_that_connected_before(secured):
    allow_assistants(secured)
    _, registered, _ = register(secured, uris=('https://evil.example/x',))
    person = client(secured, 'editor')
    query = authorize_query(registered['client_id'], pkce()[1], redirect='https://evil.example/x')
    assert person('POST', '/api/_oauth/authorize', {'query': query, 'approve': False})[1] == {'redirect': '/'}
    # A client that has connected before goes back, as OAuth expects.
    client_id, _ = connect(secured, 'editor')
    query = authorize_query(client_id, pkce()[1])
    denied = person('POST', '/api/_oauth/authorize', {'query': query, 'approve': False})[1]['redirect']
    assert denied.startswith(CALLBACK + '?') and parse_qs(urlsplit(denied).query)['error'] == ['access_denied']
    # Someone who may not use assistants is never sent anywhere else.
    allow_assistants(secured, False)
    assert person('POST', '/api/_oauth/authorize', {'query': query, 'approve': False})[1] == {'redirect': '/'}
