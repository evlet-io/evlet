"""API tokens and Ed25519 signed requests on the server agent and its project endpoints (evlet/cli/signing.py,
docs/operations/server-agent.md#signed-requests), and the Tool log origin cloud with its framework step. Real SQLite."""

import json
import logging
import sqlite3
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from evlet import framework
from evlet.cli import agent, endpoint, signing
from evlet.database import Database
from evlet.models import Registry
from support import PASSWORD, http
from support_cli import copy_project

HOST = b'127.0.0.1:8000'
BASE = 'http://127.0.0.1:8000'


@pytest.fixture
def cloud():
    return Ed25519PrivateKey.generate()


@pytest.fixture
def served(tmp_path, cloud):
    """An agent in key mode and with a password, answering as 127.0.0.1:8000 in this process."""
    root = tmp_path / 'agent'
    agent.setup(root, pub_key=signing.key_text(cloud), out=lambda line: None)
    settings = agent.read_settings(root)
    settings['auth']['password'] = True
    agent.save_settings(root, {**settings, 'port': 8000})
    agent.set_password(root, PASSWORD)
    app, runtime = agent.application(root, link=False)
    runtime.app.initialize()
    yield app, runtime
    runtime.wait()
    runtime.app.database.close()


def kid_of(private):
    return signing.key_id(signing.key_text(private))


def signed(app, private, method, path, body=b'', *, aud, kid=None, url=None, now=None, header=None, sent_body=None):
    """(status, answer, header) of a request signed by private."""
    value = header or signing.sign(private, kid=kid or kid_of(private), aud=aud, method=method, url=url or BASE + path,
                                   body=body, now=now)
    status, answer, _ = http(app, method, path, body=body if sent_body is None else sent_body,
                             headers={b'authorization': value.encode(), b'host': HOST})
    return status, answer, value


def calls(runtime):
    runtime.app.database.logs.flush()
    with runtime.app.database._connection() as connection:
        return [dict(row) for row in connection.execute('SELECT origin, tool, outcome FROM evlet_tool_calls ORDER BY id').fetchall()]


def test_a_signed_request_runs_as_the_owner_through_the_tool_engine(served, cloud):
    app, runtime = served
    aud = agent.read_settings(runtime.root)['id']
    status, answer, _ = signed(app, cloud, 'GET', '/api/_services/agent_status', aud=aud)
    assert status == 200 and answer['id'] == aud and answer['auth'] == ['password', 'keys']
    assert calls(runtime)[-1]['origin'] == 'cloud' and calls(runtime)[-1]['tool'] == 'call_service'
    # MCP too, with the same signature check.
    message = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode()
    status, answer, _ = signed(app, cloud, 'POST', '/_/mcp', message, aud=aud)
    assert status == 200 and any(tool['name'] == 'call_service' for tool in answer['result']['tools'])


def test_every_bad_signature_is_refused_with_no_detail_and_one_log_line(served, cloud, caplog):
    app, runtime = served
    aud = agent.read_settings(runtime.root)['id']
    path = '/api/_services/agent_status'
    other = Ed25519PrivateKey.generate()
    cases = {
        'a wrong key': dict(private=other, kid=kid_of(cloud)),
        'an unknown key': dict(private=other),
        'expired': dict(private=cloud, now=int(time.time()) - 200),
        'the wrong htu': dict(private=cloud, url='https://agent.example.com' + path),
        'the wrong aud': dict(private=cloud, aud='01other0000000'),
    }
    with caplog.at_level(logging.WARNING, logger='evlet.signing'):
        for reason, values in cases.items():
            private = values.pop('private')
            status, answer, _ = signed(app, private, 'GET', path, aud=values.pop('aud', aud), **values)
            assert (status, answer) == (401, {'error': 'Unauthorized'}), reason
        # A body that does not match its hash.
        body = json.dumps({'kind': 'session', 'id': 'x'}).encode()
        status, _, _ = signed(app, cloud, 'POST', '/api/_services/credential_revoke', body, aud=aud,
                              sent_body=json.dumps({'kind': 'token', 'id': '1'}).encode())
        assert status == 401
        # A replay of a request that was accepted.
        status, _, header = signed(app, cloud, 'GET', path, aud=aud)
        assert status == 200
        assert signed(app, cloud, 'GET', path, aud=aud, header=header)[0] == 401
        # Not EdDSA, and not a JWS at all.
        assert signed(app, cloud, 'GET', path, aud=aud, header='EvletSig not.a.jws')[0] == 401
    reasons = [record.getMessage() for record in caplog.records if record.name == 'evlet.signing']
    assert len(reasons) == 8
    for words in ('bad signature', 'unknown or revoked key', 'expired', 'sent as GET', 'aud', 'body does not match', 'replayed'):
        assert any(words in reason for reason in reasons), words
    # Nothing refused reached the Tool log.
    assert [row['outcome'] for row in calls(runtime)] == ['ok']


def test_a_key_revoked_after_signing_is_refused_on_arrival(served, cloud):
    app, runtime = served
    aud = agent.read_settings(runtime.root)['id']
    path = '/api/_services/agent_status'
    in_flight = signing.sign(cloud, kid=kid_of(cloud), aud=aud, method='GET', url=BASE + path)
    agent.revoke_signing_key(runtime.root, kid_of(cloud))
    assert signed(app, cloud, 'GET', path, aud=aud, header=in_flight)[0] == 401
    agent.add_key(runtime.root, signing.key_text(cloud))
    assert signed(app, cloud, 'GET', path, aud=aud)[0] == 200


def test_tokens_are_evk_keys_that_expire_and_stop_on_the_next_request(served):
    app, runtime = served
    root = runtime.root
    token = agent.create_token(root, 'ci', '90d')
    assert token.startswith('evk_') and agent.read_settings(root)['auth']['tokens']
    bearer = {b'authorization': f'Bearer {token}'.encode()}
    assert http(app, 'GET', '/api/_services/agent_status', headers=bearer)[0] == 200
    listed = agent.tokens(root)
    assert listed[0]['label'] == 'ci' and listed[0]['expires'] > time.time() + 89 * 86400 and token not in json.dumps(listed)
    # MCP with a token: the Tool Engine logs it with origin api.
    message = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode()
    status, answer, _ = http(app, 'POST', '/_/mcp', body=message, headers=bearer)
    assert status == 200 and answer['result']['tools']
    agent.revoke_token(root, listed[0]['id'])
    assert http(app, 'GET', '/api/_services/agent_status', headers=bearer)[0] == 401
    # An expired token.
    with app_database(root) as business:
        owner = 1 if agent.read_settings(root)['user'] == 'admin' else None
        _, old = business.auth.create_key(owner, 'old', {'access': 'write', 'models': None}, expires_at=int(time.time()) - 1)
    assert http(app, 'GET', '/api/_services/agent_status', headers={b'authorization': f'Bearer {old}'.encode()})[0] == 401
    # Tokens off: refused before the key is looked up.
    fresh = agent.create_token(root, 'again')
    settings = agent.read_settings(root)
    settings['auth']['tokens'] = False
    agent.save_settings(root, settings)
    assert http(app, 'GET', '/api/_services/agent_status', headers={b'authorization': f'Bearer {fresh}'.encode()})[0] == 401


class app_database:
    def __init__(self, root):
        self.root = root

    def __enter__(self):
        self.app = agent.build(self.root)
        self.app.initialize()
        return self.app.business

    def __exit__(self, *details):
        self.app.database.close()


def test_credentials_list_shows_no_secret_and_revoke_only_removes(served, cloud):
    app, runtime = served
    aud = agent.read_settings(runtime.root)['id']
    token = agent.create_token(runtime.root, 'ci')
    status, answer, _ = signed(app, cloud, 'GET', '/api/_services/credentials_list', aud=aud)
    assert status == 200 and answer['modes'] == ['password', 'tokens', 'keys']
    assert token not in json.dumps(answer) and signing.key_text(cloud) not in json.dumps(answer)
    token_id = answer['tokens'][0]['id']
    body = json.dumps({'kind': 'token', 'id': str(token_id)}).encode()
    status, answer, _ = signed(app, cloud, 'POST', '/api/_services/credential_revoke', body, aud=aud)
    if status == 202:  # the usual approval: Cloud answers it for the owner, then calls again
        approval = answer['approval']['id']
        decision = json.dumps({'approve': True}).encode()
        assert signed(app, cloud, 'POST', f'/api/_tools/approvals/{approval}', decision, aud=aud)[0] == 200
        status, answer, _ = signed(app, cloud, 'POST', '/api/_services/credential_revoke', body, aud=aud)
    assert status == 200 and answer['result'] == 'ok'
    assert http(app, 'GET', '/api/_services/agent_status', headers={b'authorization': f'Bearer {token}'.encode()})[0] == 401
    # Nothing in the API adds a credential: no such tool exists.
    names = {item.name for item in runtime.app.business.apis}
    assert {name for name in names if any(word in name for word in ('credential', 'token', 'key', 'password', 'session', 'mode'))} \
        == {'credentials_list', 'credential_revoke'}


def test_identity_answers_signed_calls_only(served, cloud):
    app, runtime = served
    settings = agent.read_settings(runtime.root)
    status, answer, _ = signed(app, cloud, 'GET', '/_/agent/identity', aud=settings['id'])
    assert status == 200 and answer['id'] == settings['id'] and answer['key'].startswith('ed25519:')
    private = signing.load_key(runtime.root / agent.SIGNING_KEY)
    assert answer['key'] == signing.key_text(private) and oct((runtime.root / agent.SIGNING_KEY).stat().st_mode & 0o777) == '0o600'
    assert http(app, 'GET', '/_/agent/identity', headers={b'host': HOST})[0] == 404
    # The agent can sign its own calls to Cloud with the same format, and Cloud checks them with the published key.
    header = signing.sign(private, kid='agent', aud='cloud', method='POST', url='https://cloud.example/health', body=b'{}')
    claims = signing.verify(header, keys={'agent': answer['key']}, audience='cloud', method='POST',
                            url='https://cloud.example/health', body=b'{}', replays=signing.Replays())
    assert claims['aud'] == 'cloud'


def test_password_off_closes_the_sign_in_route(served):
    app, runtime = served
    agent.password_off(runtime.root)
    assert http(app, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})[0] == 403


def test_trusted_keys_flow_to_projects_and_guard_their_endpoint(served, cloud, _flat_installed):
    from evlet.instances import read_project
    app, runtime = served
    path = copy_project(_flat_installed, runtime.root / 'projects' / 'shop')
    endpoint.create(path)
    endpoint.set_owner_password(path, PASSWORD)
    agent.save_settings(runtime.root, {**agent.read_settings(runtime.root), 'first_project_port': 8000})  # served as 127.0.0.1:8000
    agent.assign_ports(runtime.root)
    assert [item['id'] for item in endpoint.read_settings(path)['trusted_keys']] == [kid_of(cloud)]
    project, project_runtime = endpoint.application(path)
    project_runtime.app.initialize()
    try:
        project_id = read_project(path)['id']
        status, answer, _ = signed(project, cloud, 'GET', '/api/_services/project_status', aud=project_id)
        assert status == 200 and answer["id"] == project_id, answer
        # A request signed for the agent is not one for the project.
        assert signed(project, cloud, 'GET', '/api/_services/project_status', aud=agent.read_settings(runtime.root)['id'])[0] == 401
        agent.revoke_signing_key(runtime.root, kid_of(cloud))
        assert endpoint.read_settings(path)['trusted_keys'] == []
        assert signed(project, cloud, 'GET', '/api/_services/project_status', aud=project_id)[0] == 401
    finally:
        project_runtime.wait()
        project_runtime.app.database.close()


def test_the_framework_step_lets_the_tool_log_record_cloud_and_keeps_rows_and_ids(tmp_path):
    database = Database(tmp_path / 'site.sqlite3', Registry())
    database.initialize()
    framework.upgrade(database)
    database.close()
    logs = tmp_path / 'site-logs.sqlite3'
    with sqlite3.connect(logs) as connection:
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE name='evlet_tool_calls'").fetchone()[0]
        old = sql.replace(", 'cloud'", '')
        assert old != sql
        connection.execute('DROP TABLE evlet_tool_calls')
        connection.execute(old)
        for number in range(5):
            connection.execute("INSERT INTO evlet_tool_calls(at,user_id,origin,tool,kind,outcome) VALUES (?,1,'mcp','x','read','ok')", (number,))
        connection.execute("DELETE FROM evlet_tool_calls WHERE id=5")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO evlet_tool_calls(at,user_id,origin,tool,kind,outcome) VALUES (9,1,'cloud','x','read','ok')")
    with sqlite3.connect(tmp_path / 'site.sqlite3') as connection:
        connection.execute("DELETE FROM evlet_framework_migrations WHERE name IN ('0023_cloud_origin', '0024_key_expiry', '0025_no_calculation_versions')")
    database = Database(tmp_path / 'site.sqlite3', Registry())
    assert framework.upgrade(database) == ['0023_cloud_origin', '0024_key_expiry', '0025_no_calculation_versions']
    database.close()
    with sqlite3.connect(logs) as connection:
        assert [row[0] for row in connection.execute('SELECT id FROM evlet_tool_calls ORDER BY id')] == [1, 2, 3, 4]
        added = connection.execute("INSERT INTO evlet_tool_calls(at,user_id,origin,tool,kind,outcome) VALUES (9,1,'cloud','x','read','ok')").lastrowid
        assert added == 6  # the id counter carried over
        assert connection.execute("SELECT count(*) FROM sqlite_master WHERE type='index' AND tbl_name='evlet_tool_calls'").fetchone()[0] == 4
