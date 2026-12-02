"""Fixtures of the ai area: Eva on the Playground with a scripted provider, and personal mailboxes with fake servers."""

import base64

import pytest

from evlet import mailboxes
from support_ai import APP_PASSWORD, Script, imap_server, mailbox_app, make_eva, oauth_server, smtp_server, wait_all


@pytest.fixture
def eva(tmp_path, monkeypatch, hashed):
    """(app, script): the Playground with Eva on, answering from script.turns."""
    script = Script()
    app = make_eva(tmp_path / 'eva', monkeypatch, hashed, script)
    yield app, script
    wait_all(app.business.eva)


@pytest.fixture
def mail():
    """(imap, smtp, provider): fake servers on loopback that accept the editor's and viewer's app password and
    the provider's access tokens."""
    tokens = set()
    logins = {('editor@acme.test', APP_PASSWORD), ('viewer@acme.test', APP_PASSWORD)}
    servers = imap_server(logins, tokens), smtp_server(logins, tokens), oauth_server(tokens)
    yield servers
    for server in servers:
        server.stop()


@pytest.fixture
def mailbox(tmp_path, monkeypatch):
    """The mailbox app; its fake mail servers listen on this machine, which personal mailboxes may not reach outside the tests."""
    monkeypatch.setattr(mailboxes, 'PUBLIC_SERVERS_ONLY', False)
    monkeypatch.setenv('EVLET_SECRET_KEY', base64.urlsafe_b64encode(b'k' * 32).decode())
    return mailbox_app(tmp_path / 'mail.sqlite3')


@pytest.fixture(scope='session')
def live(tmp_path_factory, hashed):
    """A tenant server on a loopback port, in a thread of this worker: alpha, beta and gamma, each with admin, editor and viewer
    (MCP allowed, AI writes on) and one project named after the tenant. Tests that end sessions or change people use their own users."""
    from support_ai import start_live
    server = start_live(tmp_path_factory.mktemp('connector'), hashed)
    yield server
    server.stop()


@pytest.fixture
def wire():
    """(client, requests): an HTTPClient for a fake server that redirects, sends unusable bodies and drops POST replies."""
    from support_ai import start_wire
    client, requests, stop = start_wire()
    yield client, requests
    stop()
