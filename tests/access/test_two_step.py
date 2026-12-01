"""Two-step sign-in: enrolment, codes and backup codes, required roles, verified sessions, re-checks and resets."""

import base64
import logging
import os

import pytest

import evlet.auth as auth_module
import evlet.settings as settings_module
from evlet import secrets as vault
from evlet.auth import TWO_STEP_FIRST
from evlet.controls import TWO_STEP, reset_two_step_from_shell
from evlet.routing import ControlsAccess
from evlet.settings import KEY_PROBLEM, TOO_MANY_CODES, VERIFY, totp
from support import PASSWORD, client, http
from support_access import (ENTER_CODE, b32, cookie_of, create_key, enrol, open_controls, save, session_client, sign_in, step,
                            travel, user_id, wrong_code)


def two_step(c):
    return c('GET', '/api/_settings/me')[1]['security']['two_step']


def require_two_step_for_controls(app):
    routes = type(app.routes)(**{**app.routes.__dict__, 'controls': ControlsAccess(require_two_step=True)})
    app.routes = app.business.routes = app.business.controls.routes = routes


def test_enrolment_then_codes_sign_in_once_each(settled):
    app = settled
    editor = client(app, 'editor')
    assert two_step(editor) == {'on': False, 'since': None, 'agent': '', 'codes': 0, 'required': False, 'available': True, 'verified': False}
    assert editor('POST', '/api/_settings/me/two-step', {})[1]['fields'] == {'password': 'Enter your password.'}
    started = editor('POST', '/api/_settings/me/two-step', {'password': PASSWORD})[1]
    raw = b32(started['secret'])
    assert started['uri'].startswith('otpauth://totp/') and len(raw) == 20
    assert editor('POST', '/api/_settings/me/two-step/confirm', {'code': wrong_code(raw)})[0] == 422
    codes = editor('POST', '/api/_settings/me/two-step/confirm', {'code': totp(raw, step())})[1]['codes']
    assert len(codes) == 8 and len(set(codes)) == 8
    with app.database._connection() as db:
        row = db.execute("SELECT two_step_secret, backup_codes FROM evlet_user_profile p JOIN evlet_users u ON u.id=p.user_id "
                         "WHERE u.username='editor'").fetchone()
    # The secret is sealed and the backup codes are hashed, then sealed: neither is stored as given.
    assert raw not in bytes(row['two_step_secret']) and not any(code in row['backup_codes'] for code in codes)
    # A password alone no longer signs in; a code does, and a code is used only once.
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})
    assert status == 200 and data['two_step'] == 'code' and b'set-cookie' not in headers and 'csrf' not in data
    code = totp(raw, step(1))
    assert http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': '12345'})[1] == {'error': 'That code is not right. Try again.'}
    status, payload, headers = http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': code})
    assert status == 200 and payload['user']['username'] == 'editor' and b'set-cookie' in headers
    assert http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': code})[0] == 401
    replay = http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[1]
    assert http(app, 'POST', '/api/auth/login', {'ticket': replay['ticket'], 'code': code})[1] == {'error': 'That code is not right. Try again.'}
    # A ticket takes a few wrong codes, then the sign-in starts over.
    for _ in range(3):
        http(app, 'POST', '/api/auth/login', {'ticket': replay['ticket'], 'code': '999999'})
    assert http(app, 'POST', '/api/auth/login', {'ticket': replay['ticket'], 'code': '999998'})[1] == {'error': 'That code is not right. Sign in again.'}
    # Backup codes work once, however they are typed.
    for backup, expected in ((codes[0], 200), (codes[0].replace('-', '').upper(), 401)):
        assert sign_in(app, 'editor', backup)[0] == expected
    status, data, headers = sign_in(app, 'editor', codes[1])
    me = session_client(app, cookie_of(headers), data['csrf'])
    assert two_step(me)['codes'] == 6 and two_step(me)['on']
    # Not required for editor: it can be turned off, with a code.
    assert me('POST', '/api/_settings/me/two-step/off', {'password': PASSWORD})[1]['fields'] == ENTER_CODE
    assert me('POST', '/api/_settings/me/two-step/off', {'password': PASSWORD, 'code': codes[2]})[1] == {'on': False}
    assert http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[1]['user']['username'] == 'editor'


def test_a_required_role_sets_it_up_at_sign_in_and_cannot_turn_it_off(settled):
    app = settled
    status, data, headers = http(app, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})
    assert status == 200 and data['two_step'] == 'setup' and data['secret'] and b'set-cookie' not in headers
    raw = b32(data['secret'])
    assert http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': 'abcdef'})[0] == 401
    status, payload, headers = http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': totp(raw, step())})
    assert status == 200 and len(payload['backup_codes']) == 8
    admin = session_client(app, cookie_of(headers), payload['csrf'])
    assert two_step(admin) | {'since': None} == {'on': True, 'since': None, 'agent': 'an unknown device', 'codes': 8, 'required': True,
                                                 'available': True, 'verified': True}
    assert admin('POST', '/api/_settings/me/two-step/off', {'code': payload['backup_codes'][0]})[:2] == (409, {'error': 'Required for your role'})
    # Controls' two_step_roles decides who else must use it.
    assert save(admin, ('setting', 'security.two_step_roles', ['admin', 'editor']))[0] == 200
    assert http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[1]['two_step'] == 'setup'
    assert admin('GET', '/api/_controls/state')[1]['two_step'] is True


def test_without_a_secret_key_two_step_is_unavailable_and_controls_asks_no_code(secured):
    admin = client(secured)
    assert two_step(admin) == {'on': False, 'since': None, 'agent': '', 'codes': 0, 'required': False, 'available': False, 'verified': False}
    status, payload, _ = admin('POST', '/api/_settings/me/two-step', {'password': PASSWORD})
    assert status == 409 and 'cryptography package and a secret key' in payload['error']
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_sessions SET two_step=NULL')
    assert save(admin, ('setting', 'security.password_min', 20))[0] == 200


def test_a_lost_key_is_never_replaced_and_sign_in_answers_503(settled, tmp_path):
    enrol(settled, 'editor')
    (tmp_path / 'secret.key').unlink()
    assert http(settled, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[:2] == (503, {'error': KEY_PROBLEM})
    viewer = client(settled, 'viewer')
    assert two_step(viewer)['available'] is False
    assert viewer('POST', '/api/_settings/me/two-step', {'password': PASSWORD})[:2] == (503, {'error': KEY_PROBLEM})
    # A required role can't slip past with a password while the key is gone.
    assert http(settled, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})[:2] == (503, {'error': KEY_PROBLEM})
    assert not (tmp_path / 'secret.key').exists()


def test_controls_can_require_a_session_that_finished_two_step(settled):
    app = settled
    require_two_step_for_controls(app)
    admin = client(app)
    assert admin('GET', '/api/_controls/state')[0] == 200
    # This checks the routes rule alone, so roles that open Controls are not required to use two-step here.
    assert save(admin, ('setting', 'security.controls_two_step', False))[0] == 200
    editor, raw, _ = enrol(app, 'editor')
    open_controls(app, 'editor')
    # Enrolling from a password-only session does not verify that session.
    assert editor('GET', '/api/_controls/state')[:2] == (403, {'error': TWO_STEP})
    status, data, headers = sign_in(app, 'editor', totp(raw, step(1)))
    verified = session_client(app, cookie_of(headers), data['csrf'])
    assert verified('GET', '/api/_controls/state')[0] == 200
    assert two_step(verified)['verified'] is True


def test_a_required_role_without_a_verified_session_uses_nothing(settled):
    app = settled
    editor = client(app, 'editor')
    _, key = app.business.auth.create_key(user_id(app, 'editor'), 'Script', {'access': 'write', 'models': None})
    admin = client(app)
    assert admin('GET', '/api/_controls/state')[0] == 200
    with app.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_sessions SET two_step=NULL WHERE user_id=?", (user_id(app, 'admin'),))
    assert admin('GET', '/api/_controls/state')[:2] == (401, {'error': TWO_STEP_FIRST})
    # A role that becomes required: every surface of an older session, records to pages, until it is set up.
    assert save(client(app), ('setting', 'security.two_step_roles', ['admin', 'editor']))[0] == 200
    for method, path, body in (('GET', '/api/customer', None), ('POST', '/api/customer', {'name': 'x'}), ('GET', '/api/schema', None),
                               ('GET', '/api/_settings/me', None), ('POST', '/api/_settings/me/two-step', {'password': PASSWORD}),
                               ('GET', '/api/_settings/me/keys', None)):
        assert editor(method, path, body)[:2] == (401, {'error': TWO_STEP_FIRST}), (method, path)
    assert editor('GET', '/api/auth/session')[1]['user'] is None
    assert editor('GET', '/settings/profile')[0] == 302
    # API keys are not sessions: they keep working.
    assert http(app, 'GET', '/api/customer', headers={b'authorization': f'Bearer {key}'.encode(), b'x-evlet-request': b''})[0] == 200
    assert http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[1]['two_step'] == 'setup'
    assert client(app, 'editor')('GET', '/api/customer')[0] == 200


def test_roles_that_open_controls_must_use_two_step_by_default(settled):
    app = settled
    editor = client(app, 'editor')
    assert editor('GET', '/api/customer')[0] == 200
    open_controls(app, 'editor')
    controls = app.business.controls
    controls.refresh()
    assert controls.settings['security.controls_two_step'] is True and controls.two_step_required('editor')
    assert 'editor' in app.business.settings.required_roles() and not controls.two_step_required('viewer')
    # A session from before the rule uses nothing until two-step is set up.
    assert editor('GET', '/api/customer')[:2] == (401, {'error': TWO_STEP_FIRST})
    data = http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[1]
    assert data['two_step'] == 'setup'
    status, payload, headers = http(app, 'POST', '/api/auth/login', {'ticket': data['ticket'], 'code': totp(b32(data['secret']), step())})
    assert status == 200 and len(payload['backup_codes']) == 8
    verified = session_client(app, cookie_of(headers), payload['csrf'])
    assert verified('GET', '/api/_controls/state')[0] == 200
    assert two_step(verified)['required'] is True
    # The editor opens Controls but cannot loosen its own rule; only an admin can.
    assert save(verified, ('setting', 'security.controls_two_step', False))[:2] == (
        403, {'error': 'Only an admin can change two-step sign-in for roles that open Controls.'})
    assert save(verified, ('setting', 'security.controls_two_step', 'off'))[0] == 422
    assert save(client(app), ('setting', 'security.controls_two_step', False))[0] == 200
    controls.refresh()
    assert not controls.two_step_required('editor') and 'editor' not in app.business.settings.required_roles()
    with app.database._connection() as db:
        row = db.execute("SELECT actor, area FROM evlet_audit WHERE target='security.controls_two_step'").fetchone()
    assert dict(row) == {'actor': 'admin', 'area': 'Security'}
    # Switched off, a role listed in two_step_roles still needs it.
    assert save(client(app), ('setting', 'security.two_step_roles', ['editor']))[0] == 200
    controls.refresh()
    assert controls.two_step_required('editor')


def test_enrolment_is_audited_shown_and_reset_by_admins_and_the_shell(settled):
    app = settled
    editor, _, _ = enrol(app, 'editor')
    admin = client(app)
    users = {item['username']: item for item in admin('GET', '/api/_controls/users')[1]['items']}
    assert users['editor']['two_step']['agent'] == 'an unknown device' and users['viewer']['two_step'] is None
    with app.database._connection() as db:
        details = [row[0] for row in db.execute("SELECT detail FROM evlet_audit WHERE area='Users' ORDER BY id")]
    assert 'Two-step sign-in set up from an unknown device' in details
    assert admin('PATCH', f"/api/_controls/users/{users['editor']['id']}", {'two_step': 'reset', 'role': 'viewer'})[0] == 422
    assert admin('PATCH', f"/api/_controls/users/{users['editor']['id']}", {'two_step': 'reset'})[0] == 204
    assert editor('GET', '/api/_settings/me')[0] == 401
    assert http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD})[1]['user']['username'] == 'editor'
    with app.database._connection() as db:
        assert db.execute("SELECT actor FROM evlet_audit WHERE area='Users' ORDER BY id DESC LIMIT 1").fetchone()[0] == 'admin'
    # From the server shell, audited as cli: an admin enrols again at the next sign-in.
    reset_two_step_from_shell(app.database.path, 'admin')
    assert http(app, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})[1]['two_step'] == 'setup'
    with app.database._connection() as db:
        assert tuple(db.execute('SELECT actor, target FROM evlet_audit ORDER BY id DESC LIMIT 1').fetchone()) == ('cli', 'admin')
    with pytest.raises(ValueError, match='No user'):
        reset_two_step_from_shell(app.database.path, 'nobody')


def test_sensitive_changes_ask_a_code_with_two_step_on_and_the_password_without(settled):
    editor, raw, codes = enrol(settled, 'editor')
    for path in ('/api/_settings/me/two-step/codes', '/api/_settings/me/two-step/off'):
        # A right password does not stand in for the code.
        for body in ({}, {'password': PASSWORD}, {'code': '000000'}):
            assert editor('POST', path, body)[1]['fields'] == ENTER_CODE
    fresh = editor('POST', '/api/_settings/me/two-step/codes', {'code': codes[0]})[1]['codes']
    assert len(fresh) == 8
    # The old codes no longer work.
    assert editor('POST', '/api/_settings/me/two-step/off', {'code': codes[1]})[0] == 422
    assert editor('POST', '/api/_settings/me/email', {'email': 'e@example.com', 'password': PASSWORD})[1]['fields'] == ENTER_CODE
    assert editor('POST', '/api/_settings/me/email', {'email': 'e@example.com', 'code': fresh[0]})[0] == 200
    key = {'name': 'Script', 'scope': {'access': 'read', 'models': None}}
    assert editor('POST', '/api/_settings/me/keys', {**key, 'password': PASSWORD})[1]['fields'] == ENTER_CODE
    assert editor('POST', '/api/_settings/me/keys', {**key, 'code': '000000'})[1]['fields'] == ENTER_CODE
    status, created, _ = editor('POST', '/api/_settings/me/keys', {**key, 'code': fresh[1]})
    assert status == 201 and created['token'].startswith('evk_')
    new = PASSWORD + ' changed'
    assert editor('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': new})[1]['fields'] == ENTER_CODE
    assert editor('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': new, 'code': '000000'})[0] == 422
    # The current password is still needed with a right code.
    assert editor('POST', '/api/_settings/me/password', {'current': 'not the password at all', 'new': new, 'code': fresh[2]})[1]['fields'] == {
        'current': 'Your current password is not right.'}
    assert editor('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': new, 'code': fresh[2]})[:2] == (
        200, {'changed': True, 'revoked_keys': 0})
    assert editor('POST', '/api/_settings/me/two-step/off', {'code': totp(raw, step(1))})[1] == {'on': False}
    # With two-step sign-in off, the password is asked instead.
    assert editor('POST', '/api/_settings/me/two-step', {})[1]['fields'] == {'password': 'Enter your password.'}
    assert editor('POST', '/api/_settings/me/two-step', {'password': 'not the password at all'})[1]['fields'] == {
        'password': 'Your password is not right.'}
    assert editor('POST', '/api/_settings/me/email', {'email': 'e@example.com', 'code': fresh[3]})[1]['fields'] == {'password': 'Enter your password.'}
    assert editor('POST', '/api/_settings/me/email', {'email': 'e@example.com', 'password': new})[0] == 200
    assert create_key(editor, personal=True)[1]['fields'] == {'password': 'Your password is not right.'}
    # Without two-step sign-in the current password is enough to change it.
    assert client(settled, 'viewer')('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': new})[0] == 200


def test_wrong_codes_are_limited_per_account_across_networks_for_a_window(settled, monkeypatch):
    clock = travel(monkeypatch, settings_module, auth_module)
    _, raw, _ = enrol(settled, 'editor')
    for attempt in range(settings_module.CODE_TRIES):
        assert sign_in(settled, 'editor', wrong_code(raw), client=f'10.0.{attempt}.1')[0] == 401
    assert sign_in(settled, 'editor', totp(raw, step()), client='10.9.9.9')[:2] == (429, {'error': TOO_MANY_CODES})
    clock.advance(settings_module.CODE_WINDOW)
    assert sign_in(settled, 'editor', totp(raw, int(clock.time() // 30)), client='10.9.9.9')[0] == 200


def test_controls_changes_ask_for_a_code_at_most_every_ten_minutes(settled, monkeypatch):
    app = settled
    clock = travel(monkeypatch, settings_module)
    admin = client(app)
    codes = app._test_codes['admin']
    change = lambda value: save(admin, ('setting', 'security.password_min', value))
    # Signing in with a code counts as a fresh check.
    assert change(20)[0] == 200
    clock.advance(settings_module.VERIFIED_SECONDS + 1)
    # Reading never asks; every change does, including an admin setting someone else's password.
    assert admin('GET', '/api/_controls/state')[0] == 200 and admin('GET', '/api/_controls/users')[0] == 200
    assert change(21)[:2] == (403, {'error': VERIFY})
    editor = user_id(app, 'editor')
    for method, path, body in (('PATCH', f'/api/_controls/users/{editor}', {'password': PASSWORD + ' reset'}),
                               ('PATCH', f'/api/_controls/users/{editor}', {'sessions': 'end'}),
                               ('POST', '/api/_controls/roles', {'id': 'ops', 'base': 'editor'}),
                               # The older account routes are Controls changes too.
                               ('PATCH', f'/api/auth/users/{editor}', {'role': 'admin'}),
                               ('PATCH', f'/api/auth/users/{editor}', {'password': PASSWORD + ' reset'}),
                               ('PATCH', f'/api/auth/users/{editor}', {'two_step': 'reset'}),
                               ('POST', '/api/auth/users', {'username': 'newbie', 'password': PASSWORD, 'role': 'viewer'})):
        assert admin(method, path, body)[:2] == (403, {'error': VERIFY}), (method, path, body)
    assert admin('GET', '/api/auth/users')[0] == 200
    with app.database._connection() as db:
        assert db.execute("SELECT role FROM evlet_users WHERE username='editor'").fetchone()[0] == 'editor'
        assert db.execute("SELECT count(*) FROM evlet_users WHERE username='newbie'").fetchone()[0] == 0
    assert admin('POST', '/api/_settings/me/two-step/verify', {'code': '00000000'})[1]['fields'] == ENTER_CODE
    status, body, _ = admin('POST', '/api/_settings/me/two-step/verify', {'code': codes.pop()})
    assert status == 200 and body['until'] - body['verified'] == 600
    assert change(21)[0] == 200
    assert admin('PATCH', f'/api/_controls/users/{editor}', {'password': PASSWORD + ' reset'})[0] == 204
    assert admin('POST', '/api/auth/users', {'username': 'newbie', 'password': PASSWORD, 'role': 'viewer'})[0] == 201
    assert http(app, 'POST', '/api/auth/login', {'username': 'editor', 'password': PASSWORD + ' reset'})[0] == 200


@pytest.mark.parametrize('kind', ['time code', 'backup code'])
def test_a_code_cannot_be_used_twice_by_requests_that_race(settled, kind):
    _, raw, codes = enrol(settled, 'editor')
    editor_id, settings = user_id(settled, 'editor'), settled.business.settings

    def profile():
        with settled.database._connection() as db:
            return dict(db.execute('SELECT * FROM evlet_user_profile WHERE user_id=?', (editor_id,)).fetchone())
    stale = profile()
    code = totp(raw, step(1)) if kind == 'time code' else codes[0]
    assert sign_in(settled, 'editor', code)[0] == 200
    # A second request that read the profile before the first one wrote it still loses, with any code.
    with settled.database.transaction() as tx:
        assert settings._use_code(tx.connection, editor_id, stale, code) is False
        if kind == 'backup code':
            assert settings._use_code(tx.connection, editor_id, stale, codes[1]) is False
    if kind == 'backup code':
        # Nothing was lost: the other seven codes are still there and still work.
        assert len(settings.codes(profile())) == 7
        assert sign_in(settled, 'editor', codes[1])[0] == 200


def test_start_warns_and_controls_lists_required_roles_that_cannot_use_two_step(secured, tmp_path, monkeypatch, caplog):
    admin = client(secured)
    unavailable = lambda: [item for item in secured.business.controls.system.attention([], 0) if item['page'] == 'security']
    # An application without a secret key has no two-step sign-in by design, so nothing is listed.
    assert unavailable() == []
    secured.business.secret_key = tmp_path / 'secret.key'
    monkeypatch.setattr(vault, 'cryptography_installed', lambda: False)
    with caplog.at_level(logging.WARNING, logger='evlet.settings'):
        secured.business.settings.initialize()
    assert 'need two-step sign-in, but the cryptography package is not installed' in caplog.text
    # Sign-in still works with a password.
    assert http(secured, 'POST', '/api/auth/login', {'username': 'admin', 'password': PASSWORD})[1]['user']['username'] == 'admin'
    assert save(admin, ('setting', 'security.two_step_roles', ['admin', 'editor']))[0] == 200
    [item] = [entry for entry in admin('GET', '/api/_controls/state')[1]['attention'] if entry['page'] == 'security']
    assert item['title'] == 'Two-step sign-in is unavailable for admin, editor' and 'cryptography package is not installed' in item['text']
    monkeypatch.setattr(vault, 'cryptography_installed', lambda: True)
    (tmp_path / 'secret.key').write_bytes(base64.urlsafe_b64encode(os.urandom(32)) + b'\n')
    os.chmod(tmp_path / 'secret.key', 0o644)
    [item] = unavailable()
    assert 'can be read by other users' in item['text']
    os.chmod(tmp_path / 'secret.key', 0o600)
    assert unavailable() == []
    # Admin's session predates the requirement taking effect, so it signs in again and sets two-step up.
    assert admin('GET', '/api/_controls/state')[:2] == (401, {'error': TWO_STEP_FIRST})


def test_codes_follow_the_clock(settled, monkeypatch):
    clock = travel(monkeypatch, settings_module)
    _, raw, _ = enrol(settled, 'editor')
    # A code from a minute and a half ahead is not accepted yet; it is once the clock gets there.
    later = totp(raw, step(3))
    assert sign_in(settled, 'editor', later)[0] == 401
    clock.advance(90)
    assert sign_in(settled, 'editor', later)[0] == 200
