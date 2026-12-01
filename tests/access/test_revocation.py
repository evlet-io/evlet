"""Ending access: what each way of ending a person's access revokes, through one matrix of credentials."""

import pytest

from evlet.controls import grant, reset_two_step_from_shell
from support import PASSWORD, client
from support_access import approved_code, connect, controls_user, create_key, form, rpc, save, with_key

EVERYTHING = ('browser', 'access', 'key', 'code', 'refresh')
ENDED = {'browser': False, 'access': False, 'code': False, 'refresh': False}


def credentials(app, role='editor'):
    """One of each: a browser session, an assistant's access and refresh tokens, an API key and an unused authorization code."""
    assert save(client(app), ('setting', 'mcp.allow_writes', True))[0] == 200
    client_id, tokens = connect(app, role)
    key = create_key(client(app), 'Script', user=role)[1]['token']
    return {'browser': client(app, role), 'client_id': client_id, 'tokens': tokens, 'key': key, 'code': approved_code(app, role)}


def alive(app, held):
    """Which credentials still work. The refresh token is checked last, since using it rotates it."""
    refresh = {'grant_type': 'refresh_token', 'refresh_token': held['tokens']['refresh_token'], 'client_id': held['client_id']}
    return {
        'browser': held['browser']('GET', '/api/_settings/me')[0] == 200,
        'access': rpc(app, held['tokens']['access_token'], 'ping')[0] == 200,
        'key': with_key(app, held['key'], 'GET', '/api/customer')[0] == 200,
        'code': form(app, '/_/oauth/token', held['code'])[0] == 200,
        'refresh': form(app, '/_/oauth/token', refresh)[0] == 200,
    }


def last_users_audit(app):
    with app.database._connection() as db:
        return db.execute("SELECT detail FROM evlet_audit WHERE area='Users' ORDER BY id DESC").fetchone()[0]


def test_everything_works_before_anything_ends(settled):
    assert alive(settled, credentials(settled)) == dict.fromkeys(EVERYTHING, True)


def test_a_password_change_in_settings_ends_sessions_and_assistants_and_can_revoke_keys(settled):
    held = credentials(settled)
    person = client(settled, 'editor')
    assert person('GET', '/api/_settings/me')[1]['security']['api_keys'] == 1
    assert person('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': PASSWORD + ' changed', 'revoke_keys': 'yes'})[0] == 422
    assert person('POST', '/api/_settings/me/password', {'current': PASSWORD, 'new': PASSWORD + ' changed'})[0] == 200
    assert alive(settled, held) == {**ENDED, 'key': True}
    # The device that changed the password stays signed in.
    assert person('GET', '/api/_settings/me')[0] == 200
    status, body, _ = person('POST', '/api/_settings/me/password', {'current': PASSWORD + ' changed', 'new': PASSWORD + ' again',
                                                                   'revoke_keys': True})
    assert (status, body) == (200, {'changed': True, 'revoked_keys': 1})
    assert with_key(settled, held['key'], 'GET', '/api/customer')[0] == 401
    assert person('GET', '/api/_settings/me')[1]['security']['api_keys'] == 0
    assert last_users_audit(settled).endswith('Revoked 1 API key')


def test_signing_out_everywhere_from_controls_keeps_keys_unless_asked(settled):
    admin, editor = client(settled), controls_user(client(settled), 'editor')['id']
    held = credentials(settled)
    assert admin('PATCH', f'/api/_controls/users/{editor}', {'sessions': 'end', 'revoke_keys': False})[0] == 204
    assert alive(settled, held) == {**ENDED, 'key': True}
    held = credentials(settled)
    assert controls_user(admin, 'editor')['keys'] == 2
    # The choice goes with signing out, as an explicit true or false.
    assert admin('PATCH', f'/api/_controls/users/{editor}', {'revoke_keys': True})[0] == 422
    assert admin('PATCH', f'/api/_controls/users/{editor}', {'sessions': 'end', 'revoke_keys': 1})[0] == 422
    assert admin('PATCH', f'/api/_controls/users/{editor}', {'sessions': 'end', 'revoke_keys': True})[0] == 204
    assert alive(settled, held) == {**ENDED, 'key': False}
    assert controls_user(admin, 'editor')['keys'] == 0
    assert last_users_audit(settled) == 'Signed out everywhere · Revoked 2 API keys'


@pytest.mark.parametrize('how', ['two-step reset in controls', 'two-step reset in the shell', 'deactivation', 'break glass'])
def test_takeover_recovery_ends_everything_including_keys(settled, how):
    role = 'viewer' if how == 'break glass' else 'editor'
    held = credentials(settled, role)
    admin, person = client(settled), controls_user(client(settled), role)['id']
    if how == 'two-step reset in controls':
        assert admin('PATCH', f'/api/_controls/users/{person}', {'two_step': 'reset'})[0] == 204
    elif how == 'two-step reset in the shell':
        reset_two_step_from_shell(settled.database.path, role)
    elif how == 'deactivation':
        assert admin('PATCH', f'/api/_controls/users/{person}', {'active': False})[0] == 204
        # Reactivating does not bring anything back.
        assert admin('PATCH', f'/api/_controls/users/{person}', {'active': True})[0] == 204
    else:
        grant(settled.database.path, role)
    assert alive(settled, held) == {**ENDED, 'key': False}
