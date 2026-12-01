"""evlet login, describe and logout: a private session file, plain messages when signed out, and a file kept when logout fails."""

import json

import pytest

from evlet import ConnectorError, HTTPClient
from evlet.cli import main
from support import PASSWORD


@pytest.fixture
def password(monkeypatch):
    monkeypatch.setattr('getpass.getpass', lambda prompt: PASSWORD)


def login(live, file, username='admin'):
    main(['login', '--url', live.url(), '--username', username, '--session', str(file)])


def test_login_describe_and_logout_keep_credentials_private(live, tmp_path, password, capsys):
    file = tmp_path / 'session.json'
    login(live, file)
    output = capsys.readouterr().out
    client = HTTPClient.load(file)
    assert PASSWORD not in output and client.cookie not in output and client.csrf not in output
    assert file.stat().st_mode & 0o777 == 0o600
    # An existing session file is never overwritten.
    with pytest.raises(SystemExit):
        login(live, file)
    capsys.readouterr()
    main(['describe', '--session', str(file), '--model', 'project'])
    assert json.loads(capsys.readouterr().out)['name'] == 'project'
    main(['describe', '--session', str(file)])
    assert json.loads(capsys.readouterr().out)['tenant']['slug'] == 'alpha'
    main(['logout', '--session', str(file)])
    assert not file.exists()
    with pytest.raises(ConnectorError) as failure:
        client.get(live.project_path())
    assert failure.value.status == 401


def test_commands_without_a_session_file_say_you_are_signed_out(tmp_path, capsys):
    file = tmp_path / 'session.json'
    for command in (['describe'], ['describe', '--model', 'project'], ['mcp']):
        with pytest.raises(SystemExit) as exit:
            main([*command, '--session', str(file)])
        output = capsys.readouterr()
        assert exit.value.code == 1 and output.out == '' and 'Errno' not in output.err
        assert output.err.strip() == (f"You're signed out: there is no session file at {file}. "
                                      f"Run evlet login --url <url> --username <username> --session {file} first.")
    with pytest.raises(SystemExit):
        main(['logout', '--session', str(file)])
    assert capsys.readouterr().err.strip() == f"You're already signed out: there is no session file at {file}."


@pytest.mark.parametrize('ended', ['expiry', 'revocation'])
def test_logout_clears_an_ended_session_and_allows_signing_in_again(live, tmp_path, password, capsys, ended):
    username = live.add_person('admin')
    client = live.signed(username=username)
    file = tmp_path / 'session.json'
    client.save(file)
    if ended == 'expiry':
        with live.apps['alpha'].database.transaction() as tx:
            tx.connection.execute('UPDATE evlet_sessions SET expires=0 WHERE user_id=(SELECT id FROM evlet_users WHERE username=?)', (username,))
    else:
        client.request('POST', '/api/auth/logout', {})
    main(['logout', '--session', str(file)])
    assert not file.exists() and not capsys.readouterr().err
    login(live, file, username)
    assert HTTPClient.load(file).get('/api/_discovery')['tenant']['slug'] == 'alpha'
    main(['logout', '--session', str(file)])


def test_logout_keeps_the_file_when_the_server_refuses_or_fails(live, tmp_path, monkeypatch):
    client = live.signed()
    file = tmp_path / 'session.json'
    # A wrong CSRF token: the logout is refused, so the session and its file stay.
    HTTPClient(client.url, cookie=client.cookie, csrf='0' * 64).save(file)
    original = file.read_bytes()
    with pytest.raises(SystemExit) as failure:
        main(['logout', '--session', str(file)])
    assert failure.value.code == 1 and file.read_bytes() == original
    assert client.get('/api/_discovery')['tenant']['slug'] == 'alpha'
    file.unlink()
    client.save(file)
    original = file.read_bytes()

    def unavailable(self, method, path, body=None):
        assert (method, path) == ('POST', '/api/auth/logout')
        raise ConnectorError(500, 'Application request failed')
    with monkeypatch.context() as patch:
        patch.setattr(HTTPClient, 'request', unavailable)
        with pytest.raises(SystemExit) as failure:
            main(['logout', '--session', str(file)])
    assert failure.value.code == 1 and file.read_bytes() == original
    main(['logout', '--session', str(file)])
    assert not file.exists()


def test_logout_keeps_the_file_when_the_connection_drops(wire, tmp_path):
    client, requests = wire
    file = tmp_path / 'session.json'
    client.save(file)
    original = file.read_bytes()
    with pytest.raises(SystemExit) as failure:
        main(['logout', '--session', str(file)])
    assert failure.value.code == 1 and file.read_bytes() == original
    assert [path for path, _ in requests] == ['/api/auth/logout']
