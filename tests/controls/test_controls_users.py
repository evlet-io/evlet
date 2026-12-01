"""Controls users and API keys: the last-admin guard, the audit log, bounded pages and their query checks."""

import json
import sqlite3

import pytest

from evlet import qb
from evlet.auth import LAST_ADMIN
from support import PASSWORD, client, http
from support_controls import add_user, audit_rows, password_hash, user_id


def test_users_wrap_local_auth_with_the_last_admin_guard(secured):
    # An ordinary admin, the only one that counts: the built-in Administrator has no password here.
    add_user(secured, 'owner', 'admin')
    with secured.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_users SET password='' WHERE username='admin'")
    admin = client(secured, 'owner')
    me = next(user for user in admin('GET', '/api/_controls/users')[1]['items'] if user['username'] == 'owner')
    assert me['sessions'] == 1 and me['active'] is True
    assert admin('PATCH', f"/api/_controls/users/{me['id']}", {'role': 'viewer'})[:2] == (409, {'error': LAST_ADMIN})
    assert admin('PATCH', f"/api/_controls/users/{me['id']}", {'role': 'nobody'})[0] == 422
    before = len(audit_rows(secured, 'id'))
    # A refused change writes nothing, not even the part that alone would pass.
    assert admin('PATCH', f"/api/_controls/users/{me['id']}", {'active': False, 'password': 'z' * 30})[0] == 409
    assert len(audit_rows(secured, 'id')) == before
    assert admin('POST', '/api/_controls/users', {'username': 'fatima', 'password': PASSWORD, 'role': 'editor'})[0] == 201
    fatima = client(secured, 'fatima')
    assert admin('PATCH', f"/api/_controls/users/{user_id(admin, 'fatima')}", {'sessions': 'end'})[0] == 204
    assert fatima('GET', '/api/schema')[0] == 401
    assert [detail for (detail,) in audit_rows(secured, 'detail', where="area='Users'")] == ['Added as editor', 'Signed out everywhere']


@pytest.mark.parametrize('body', [
    {'username': 'abc', 'password': PASSWORD, 'self': 1}, {'username': 'abc', 'password': PASSWORD, 'check': 'x'},
    {'username': 'abc', 'password': PASSWORD, 'role': ['admin']},
])
def test_unknown_user_fields_are_refused(secured, body):
    assert client(secured)('POST', '/api/_controls/users', body)[0] == 422


def test_a_password_set_by_a_role_that_is_not_admin_is_named_in_the_audit_log(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'ops', 'base': 'viewer'})[0] == 201
    assert admin('PATCH', '/api/_controls/roles/ops', {'opens_controls': True})[0] == 200
    add_user(secured, 'opsuser', 'ops')
    ops = client(secured, 'opsuser')
    editor, me = user_id(admin, 'editor'), user_id(admin, 'opsuser')
    assert ops('PATCH', f'/api/_controls/users/{editor}', {'password': 'y' * 30})[0] == 204
    assert admin('PATCH', f'/api/_controls/users/{editor}', {'password': 'x' * 30})[0] == 204
    assert ops('PATCH', f'/api/_controls/users/{me}', {'password': 'w' * 30})[0] == 204
    assert audit_rows(secured, 'actor', 'target', 'detail', where="detail LIKE 'Password set%'") == [
        ('opsuser', 'editor', 'Password set by opsuser (role ops), who is not an admin'),
        ('admin', 'editor', 'Password set'), ('opsuser', 'opsuser', 'Password set')]


def test_the_older_account_routes_use_controls_access_and_the_audit_log(secured):
    admin = client(secured)
    assert admin('POST', '/api/auth/users', {'username': 'fatima', 'password': PASSWORD, 'role': 'editor'})[0] == 201
    assert admin('PATCH', f"/api/auth/users/{user_id(admin, 'fatima')}", {'role': 'viewer'})[0] == 204
    assert [detail for (detail,) in audit_rows(secured, 'detail', where="target='fatima'")] == ['Added as editor', 'Role: editor → viewer']


def test_the_audit_log_is_append_only(secured):
    assert client(secured)('POST', '/api/_controls/roles', {'id': 'sales', 'base': 'editor'})[0] == 201
    with secured.database._connection() as db:
        row_id = db.execute('SELECT id FROM evlet_audit').fetchone()[0]
        for statement, values in (('UPDATE evlet_audit SET detail=? WHERE id=?', ('changed', row_id)),
                                  ('DELETE FROM evlet_audit WHERE id=? OR detail=?', (row_id, 'x')),
                                  ("INSERT OR REPLACE INTO evlet_audit(id,at,actor,area,target,detail) VALUES (?,0,'x','x','x',?)", (row_id, 'x'))):
            with pytest.raises(sqlite3.DatabaseError, match='append-only'):
                db.execute(statement, values)
        assert tuple(db.execute('SELECT actor, detail FROM evlet_audit').fetchone()) == ('admin', 'Created from editor')


def accounts(app, count):
    with app.database.transaction() as tx:
        return [tx.connection.run(qb.insert('evlet_users', username=f'person{index:03}', password=password_hash(),
                                            role='editor' if index % 2 else 'viewer', active=int(index != 149)).returning_id()).id
                for index in range(count)]


def test_users_filter_and_page_with_correct_counts(secured):
    ids = accounts(secured, 151)
    admin = client(secured)
    first = admin('GET', '/api/_controls/users')[1]
    assert len(first['items']) == 100 and first['total'] >= 151
    final = admin('GET', '/api/_controls/users?q=person&offset=150')[1]
    assert [row['username'] for row in final['items']] == ['person150'] and (final['total'], final['limit']) == (151, 100)
    match = admin('GET', '/api/_controls/users?q=PERSON14&role=editor&active=false')[1]
    assert [row['username'] for row in match['items']] == ['person149']
    assert match['total'] == 1 and match['counts'] == {'all': 5, 'active': 4, 'inactive': 1}
    assert admin('PATCH', f'/api/_controls/users/{ids[149]}', {'role': 'viewer', 'active': True})[0] == 204
    changed = admin('GET', '/api/_controls/users?q=person149&role=viewer&active=true')[1]
    assert changed['total'] == 1 and changed['items'][0]['active'] is True
    status, key, _ = admin('POST', '/api/_controls/keys', {'user': 'person150', 'name': 'Last account', 'scope': {'access': 'read', 'models': None}})
    assert status == 201 and key['key']['user_id'] == ids[150], key
    assert admin('GET', '/api/_controls/keys?user=person150')[1]['total'] == 1


def test_key_cursors_reach_and_revoke_the_oldest_live_key_during_insertions(secured):
    ids = accounts(secured, 11)
    admin = client(secured)
    read = {'access': 'read', 'models': None}
    status, oldest, _ = admin('POST', '/api/_controls/keys', {'user': 'person000', 'name': 'Oldest credential', 'scope': read})
    assert status == 201, oldest
    with secured.database.transaction() as tx:
        for index in range(1, 201):
            tx.connection.run(qb.insert('evlet_api_keys', user_id=ids[index // 20], name=f'Credential {index:03}',
                                        prefix=f'evk_{index:08}', hash='not-used', scope=json.dumps(read), created_at=index))
    first = admin('GET', '/api/_controls/keys')[1]
    assert len(first['items']) == 100 and first['total'] == 201
    assert oldest['key']['id'] not in {row['id'] for row in first['items']}
    status, new, _ = admin('POST', '/api/_controls/keys', {'user': 'person010', 'name': 'Concurrent new key', 'scope': read})
    assert status == 201, new
    found, page = list(first['items']), first
    while page['next_before'] is not None:
        status, page, _ = admin('GET', f"/api/_controls/keys?before={page['next_before']}")
        assert status == 200 and len(page['items']) <= 100
        found.extend(page['items'])
    assert len(found) == len({row['id'] for row in found}) == 201
    assert found[-1]['id'] == oldest['key']['id'] and new['key']['id'] not in {row['id'] for row in found}
    match = admin('GET', '/api/_controls/keys?q=OLDEST&user=PERSON000')[1]
    assert match['total'] == 1 and match['items'][0]['id'] == oldest['key']['id']
    bearer = {b'authorization': ('Bearer ' + oldest['token']).encode()}
    assert http(secured, 'GET', '/api/schema', headers=bearer)[0] == 200
    assert admin('DELETE', f"/api/_controls/keys/{oldest['key']['id']}")[0] == 200
    assert admin('GET', '/api/_controls/keys?q=oldest')[1]['total'] == 0
    assert admin('GET', '/api/_controls/keys')[1]['total'] == 201
    assert http(secured, 'GET', '/api/schema', headers=bearer)[0] == 401


QUERIES = (
    'users?limit=201', 'users?offset=-1', 'users?offset=bad', 'users?active=1', 'users?role=admin&role=viewer',
    'users?q=' + 'x' * 201, 'users?unknown=1', 'keys?limit=201', 'keys?before=-1', 'keys?before=0', 'keys?before=bad',
    'keys?user=bad%20name', 'keys?q=' + 'x' * 201, 'keys?user=admin&user=viewer', 'keys?unknown=1',
)


def test_pages_refuse_unbounded_or_malformed_queries(secured):
    admin, viewer = client(secured), client(secured, 'viewer')
    for query in QUERIES:
        assert admin('GET', '/api/_controls/' + query)[0] == 422, query
        assert viewer('GET', '/api/_controls/' + query)[0] == 404, query

