"""Personal mailboxes signed in with OAuth: PKCE, the callback page, sealed tokens, refresh, revocation and provider addresses."""

import asyncio
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from evlet import connectors
from evlet import mailboxes as module
from support import client
from support_ai import drain, imap_server, links, mailbox_id, message, page_of, raw, stored, switch


def provider_settings(provider, imap, smtp, **extra):
    base = f'http://127.0.0.1:{provider.port}'
    return {'settings': {'client_id': 'client-1', 'authorize_url': base + '/authorize', 'token_url': base + '/token', 'revoke_url': base + '/revoke',
                         'imap_host': '127.0.0.1', 'imap_port': imap.port, 'smtp_host': '127.0.0.1', 'smtp_port': smtp.port, **extra},
            'secrets': {'client_secret': 'provider-secret-3a9'}}


def come_back(app, person, query):
    """The provider's cross-site redirect arrives without the SameSite=Strict cookie; the page then posts from this origin, with it."""
    status, page, headers = raw(app, 'GET', f'/_/mail/callback?{query}', headers={b'sec-fetch-site': b'cross-site'})
    assert status == 200 and headers[b'content-type'].startswith(b'text/html') and b"script-src 'self'" in headers[b'content-security-policy']
    assert b'<script>' not in page and b'src="/_/mail/continue.js"' in page
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', page.decode()))
    status, _, headers = raw(app, 'POST', '/_/mail/callback', urlencode(fields).encode(), {
        b'content-type': b'application/x-www-form-urlencoded', b'cookie': person.cookie.encode(), b'origin': b'http://127.0.0.1:8000',
        b'sec-fetch-site': b'same-origin'})
    assert status == 302
    return headers[b'location'].decode()


def sign_in(app, person, provider, *, approve=True):
    """Start, approve at the fake provider as a browser would, and come back. Returns (location, state)."""
    url = urlsplit(person('POST', '/api/_settings/me/mailbox/oauth', {'provider': 'google'})[1]['url'])
    params = {name: values[0] for name, values in parse_qs(url.query).items()}
    assert params['code_challenge_method'] == 'S256' and params['redirect_uri'] == 'http://127.0.0.1:8000/_/mail/callback'
    assert params['client_id'] == 'client-1' and params['access_type'] == 'offline' and len(params['state']) >= 40
    code = 'code-' + params['state'][:8]
    provider.codes[code] = {'redirect_uri': params['redirect_uri'], 'challenge': params['code_challenge']}
    query = f"code={code}&state={params['state']}" if approve else f"error=access_denied&state={params['state']}"
    return come_back(app, person, query), params['state']


def setup_google(app, mail, **extra):
    imap, smtp, provider = mail
    switch(app, True)
    assert client(app)('PUT', '/api/_controls/connectors/mail_google', provider_settings(provider, imap, smtp, **extra))[0] == 200


def test_oauth_with_pkce_sealed_tokens_refresh_and_revocation(mailbox, mail):
    imap, smtp, provider = mail
    switch(mailbox, True)
    editor = client(mailbox, 'editor')
    assert editor('POST', '/api/_settings/me/mailbox/oauth', {'provider': 'google'})[0] == 409
    setup_google(mailbox, mail)
    assert editor('GET', '/api/_settings/me/mailbox')[1]['providers'] == {'microsoft': False, 'google': True}
    assert sign_in(mailbox, editor, provider, approve=False)[0] == '/settings/email?mail=denied'
    location, state = sign_in(mailbox, editor, provider)
    assert location == '/settings/email?mail=connected'
    # The state is single use.
    assert come_back(mailbox, editor, f'code=x&state={state}') == '/settings/email?mail=expired'
    # Another person's attempt neither finishes nor burns the state; a post from elsewhere is refused.
    url = urlsplit(editor('POST', '/api/_settings/me/mailbox/oauth', {'provider': 'google'})[1]['url'])
    other_state = parse_qs(url.query)['state'][0]
    assert come_back(mailbox, client(mailbox, 'viewer'), f'code=x&state={other_state}') == '/settings/email?mail=expired'
    with mailbox.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_mail_states').fetchone()[0] == 1
    forged = raw(mailbox, 'POST', '/_/mail/callback', urlencode({'code': 'x', 'state': other_state}).encode(), {
        b'content-type': b'application/x-www-form-urlencoded', b'cookie': editor.cookie.encode(), b'origin': b'https://evil.test'})
    assert forged[0] == 403
    assert raw(mailbox, 'GET', '/_/mail/continue.js')[1] == b'document.forms[0].submit();\n'
    exchange = next(item for item in provider.requests if item['grant_type'] == 'authorization_code')
    assert len(exchange['code_verifier']) >= 43 and exchange['redirect_uri'] == 'http://127.0.0.1:8000/_/mail/callback'
    page = editor('GET', '/api/_settings/me/mailbox')[1]['mailbox']
    assert (page['provider'], page['address'], page['status']) == ('google', 'editor@acme.test', 'connected')
    text = stored(mailbox)
    for secret in ('access-1', 'refresh-1', 'provider-secret-3a9', exchange['code_verifier']):
        assert secret not in text
    # A token about to expire is refreshed before the sync signs in with it.
    imap.mail.append(message(1, 'buyer@acme.test', 'Hello over OAuth'))
    provider.expires_in = 60
    sign_in(mailbox, editor, provider)
    drain(mailbox)
    assert [item['grant_type'] for item in provider.requests][-1] == 'refresh_token'
    assert [data['subject'] for _, _, data in links(mailbox)] == ['Hello over OAuth']
    # A revoked sign-in ends: the tokens are deleted and syncing stops until the person connects again.
    provider.revoked |= provider.refresh
    imap.mail.append(message(2, 'buyer@acme.test', 'After revoke'))
    editor('POST', '/api/_settings/me/mailbox/sync')
    drain(mailbox)
    page = editor('GET', '/api/_settings/me/mailbox')[1]['mailbox']
    assert page['status'] == 'reconnect' and page['error'] == 'Your Google Workspace sign-in ended. Connect your mailbox again.'
    with mailbox.database._connection() as connection:
        assert connection.execute('SELECT secrets FROM evlet_mailboxes').fetchone()[0] is None
    assert len(links(mailbox)) == 1


def test_only_a_revoked_grant_ends_a_sign_in_and_disconnecting_revokes_it(mailbox, mail):
    imap, _, provider = mail
    setup_google(mailbox, mail)
    editor = client(mailbox, 'editor')
    provider.expires_in = 60
    sign_in(mailbox, editor, provider)
    drain(mailbox)
    provider.client_error = 'invalid_client'
    imap.mail.append(message(1, 'buyer@acme.test', 'While misconfigured'))
    mailbox.business.mailboxes.sync(mailbox_id(mailbox))
    page = page_of(mailbox)
    assert page['status'] == 'error' and 'Ask an admin' in page['error'] and links(mailbox) == []
    with mailbox.database._connection() as connection:
        assert connection.execute('SELECT secrets FROM evlet_mailboxes').fetchone()[0] is not None
    provider.client_error = None
    mailbox.business.mailboxes.sync(mailbox_id(mailbox))
    assert [data['subject'] for _, _, data in links(mailbox)] == ['While misconfigured'] and page_of(mailbox)['status'] == 'connected'
    editor('DELETE', '/api/_settings/me/mailbox')
    assert any(token.startswith('refresh-') for token in provider.revoked if token)


def test_a_changed_connector_cannot_redirect_a_persons_tokens(mailbox, mail):
    imap, smtp, provider = mail
    setup_google(mailbox, mail)
    editor = client(mailbox, 'editor')
    sign_in(mailbox, editor, provider)
    other = imap_server(tokens=provider.tokens)
    try:
        client(mailbox)('PUT', '/api/_controls/connectors/mail_google', provider_settings(provider, other, smtp))
        editor('POST', '/api/_settings/me/mailbox/sync')
        drain(mailbox)
        assert other.log == [] and any(line.startswith('AUTHENTICATE') for line in imap.log)
    finally:
        other.stop()


def test_provider_addresses_follow_the_address_rules(mailbox, mail):
    imap, smtp, provider = mail
    editor = client(mailbox, 'editor')
    setup_google(mailbox, mail, authorize_url='http://accounts.example.test/auth')
    assert editor('POST', '/api/_settings/me/mailbox/oauth', {'provider': 'google'})[1]['fields'] == {'provider': connectors.NOT_ALLOWED}
    setup_google(mailbox, mail, token_url='https://169.254.169.254/token')
    assert sign_in(mailbox, editor, provider)[0] == '/settings/email?mail=failed'
    assert provider.requests == []


def test_an_id_token_without_an_audience_is_refused(mailbox, mail, monkeypatch):
    setup_google(mailbox, mail)
    monkeypatch.setattr(module, 'claims', lambda token: {'email': 'editor@acme.test'})
    assert sign_in(mailbox, client(mailbox, 'editor'), mail[2])[0] == '/settings/email?mail=failed'


def test_the_callback_query_stays_out_of_the_access_log_scope(mailbox):
    """Uvicorn logs the request's scope after the response: the code and state must not be in it."""
    scope = {'type': 'http', 'method': 'GET', 'path': '/_/mail/callback', 'query_string': b'code=mailbox-code-7f3&state=state-91c',
             'scheme': 'http', 'headers': [(b'host', b'127.0.0.1:8000'), (b'sec-fetch-site', b'cross-site')], 'client': ('127.0.0.1', 1234)}
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b''}

    async def push(event):
        sent.append(event)
    asyncio.run(mailbox(scope, receive, push))
    assert sent[0]['status'] == 200 and scope['query_string'] == b''
    # The page still carries both values on to the same-origin post.
    assert b'value="mailbox-code-7f3"' in sent[1]['body'] and b'value="state-91c"' in sent[1]['body']
