"""Account and API key inventories: filters apply before paging, cursors are stable, and bounds are checked."""

import json

import pytest

from evlet import Database, LocalAuth, Registry, ValidationError, qb
from support import client
from support_access import create_key


@pytest.fixture(scope='module')
def auth(tmp_path_factory):
    """205 accounts, every other one inactive, each with one live key. Tests only read it."""
    database = Database(tmp_path_factory.mktemp('accounts') / 'accounts.sqlite3', Registry())
    database.initialize()
    auth = LocalAuth(database, origins=('http://localhost:8000',), secure_cookies=False)
    auth.initialize()
    with database.transaction() as tx:
        for index in range(205):
            user = tx.connection.run(qb.insert('evlet_users', username=f'person{index:03}', password='', role='viewer',
                                               active=int(index % 2 == 0)).returning_id()).id
            tx.connection.run(qb.insert('evlet_api_keys', user_id=user, name=f'Key {index:03}', prefix=f'prefix{index:03}', hash='unused',
                                        scope=json.dumps({'access': 'read', 'models': None}), created_at=index))
    yield auth
    database.close()


def test_user_filters_find_accounts_beyond_the_first_page(auth):
    found = auth.user_page(q='PERSON20', active=False, role='viewer')
    assert [row['username'] for row in found['items']] == ['person201', 'person203']
    assert found['total'] == 2 and found['counts'] == {'all': 5, 'active': 3, 'inactive': 2}
    assert auth.user_page(q='person', offset=200)['total'] == 205
    assert len(auth.user_page(q='person', offset=200)['items']) == 5
    assert len(auth.users()) == 100
    # Wildcards are literal text.
    assert auth.user_page(q='%')['items'] == []


def test_key_cursor_visits_every_key_newest_first(auth):
    first = auth.key_page()
    assert len(first['items']) == 100 and first['total'] == 205
    second = auth.key_page(before=first['next_before'])
    third = auth.key_page(before=second['next_before'])
    ids = [row['id'] for page in (first, second, third) for row in page['items']]
    assert len(set(ids)) == 205 and ids == sorted(ids, reverse=True) and third['next_before'] is None
    assert auth.key_page(q='KEY 000')['items'][0]['username'] == 'person000'
    assert auth.key_page(q='PERSON000')['total'] == 1 and auth.key_page(user='PERSON000')['total'] == 1
    assert auth.key_page(q='%')['items'] == []


def test_revoked_keys_leave_the_inventory(tmp_path):
    database = Database(tmp_path / 'keys.sqlite3', Registry())
    database.initialize()
    auth = LocalAuth(database, origins=('http://localhost:8000',), secure_cookies=False)
    auth.initialize()
    with database.transaction() as tx:
        user = tx.connection.run(qb.insert('evlet_users', username='person', password='', role='viewer').returning_id()).id
        key = tx.connection.run(qb.insert('evlet_api_keys', user_id=user, name='Key', prefix='prefix00', hash='unused',
                                          scope=json.dumps({'access': 'read', 'models': None}), created_at=1).returning_id()).id
    assert auth.key_page(user='person')['total'] == 1
    with database.transaction() as tx:
        tx.connection.run(qb.update('evlet_api_keys', revoked_at=1).where(id=key))
    assert auth.key_page(user='person')['total'] == 0
    database.close()


@pytest.mark.parametrize('arguments', [{'limit': 0}, {'limit': True}, {'q': None}, {'q': 'x' * 201}, {'active': 1}, {'offset': -1}])
def test_user_page_refuses_invalid_bounds(auth, arguments):
    with pytest.raises(ValidationError):
        auth.user_page(**arguments)


@pytest.mark.parametrize('arguments', [{'before': 0}, {'before': True}, {'owner': -1}, {'limit': 201}])
def test_key_page_refuses_invalid_bounds(auth, arguments):
    with pytest.raises(ValidationError):
        auth.key_page(**arguments)


def test_controls_inventories_page_and_search_past_the_first_page(secured):
    admin = client(secured)
    for name in ('Alpha feed', 'Beta feed', 'Gamma sync'):
        assert create_key(admin, name, user='editor')[0] == 201
    assert create_key(admin, 'Viewer feed', user='viewer')[0] == 201
    first = admin('GET', '/api/_controls/keys?limit=2')[1]
    assert first['total'] == 4 and [row['name'] for row in first['items']] == ['Viewer feed', 'Gamma sync']
    # A key created meanwhile does not shift the cursor.
    assert create_key(admin, 'Late', user='editor')[0] == 201
    rest = admin('GET', f"/api/_controls/keys?limit=2&before={first['next_before']}")[1]
    assert [row['name'] for row in rest['items']] == ['Beta feed', 'Alpha feed'] and rest['next_before'] is None
    assert [row['name'] for row in admin('GET', '/api/_controls/keys?q=FEED&user=editor')[1]['items']] == ['Beta feed', 'Alpha feed']
    for query in ('limit=0', 'limit=201', 'before=x', 'user=Bad%20Name', 'other=1', 'limit=1&limit=2'):
        assert admin('GET', '/api/_controls/keys?' + query)[0] == 422, query
    users = admin('GET', '/api/_controls/users?limit=1')[1]
    assert len(users['items']) == 1 and users['total'] == users['counts']['all'] >= 3
    assert [row['username'] for row in admin('GET', '/api/_controls/users?q=EDIT')[1]['items']] == ['editor']
    assert {row['role'] for row in admin('GET', '/api/_controls/users?role=viewer')[1]['items']} == {'viewer'}
    assert admin('GET', '/api/_controls/users?active=false')[1]['items'] == []
    for query in ('active=yes', 'limit=500', 'offset=-1', 'role=Nope!'):
        assert admin('GET', '/api/_controls/users?' + query)[0] == 422, query
    # The inventories stay Controls-only.
    assert client(secured, 'editor')('GET', '/api/_controls/keys?limit=2')[0] == 404
