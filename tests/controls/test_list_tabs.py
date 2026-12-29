"""The list page's tabs: a model with a State gets one per state, with counts."""

import json
from urllib.parse import quote

import pytest

from evlet import Model, Registry, Rule, State, Text
from support import client
from support_controls import add_user, start

ALL = Rule(('read', 'create', 'update', 'delete'))


class Team(Model):
    permissions = {'admin': ALL}
    title = Text(default='')


class Ticket(Model):
    permissions = {'admin': ALL,
                   # The viewer reads its own tickets (row scope) and not their owner field.
                   'viewer': Rule(('read',), read_fields=('title', 'docstate'), scope=lambda user: {'owner': 'mine'}),
                   'editor': Rule(('read',), read_fields=('title',))}
    title = Text(default='')
    owner = Text(default='')
    docstate = State(State.Step('open'), State.Step('closed', lock=True),
                     rules=(State.Move('open', 'closed', 'Close', key='closed'),))


@pytest.fixture
def app(tmp_path):
    app = start(tmp_path, Team, Ticket)
    for role in ('viewer', 'editor'):
        add_user(app, role, role)
    yield app
    app.database.close()


def tabs_url(name, filters=None, q=None):
    params = [*(['filters=' + quote(json.dumps(filters))] if filters is not None else []), *(['q=' + quote(q)] if q else [])]
    return f'/api/{name}/list_tabs' + ('?' + '&'.join(params) if params else '')


def test_the_state_gives_the_tabs_for_roles_that_read_it(app):
    def tabs(role):
        return next(item for item in client(app, role)('GET', '/api/schema')[1]['models'] if item['name'] == 'ticket').get('list_tabs')
    assert tabs('admin') == tabs('viewer') == {'field': 'docstate'} and tabs('editor') is None
    assert client(app, 'editor')('GET', tabs_url('ticket'))[0] == 403
    assert client(app)('GET', tabs_url('team'))[0] == 403


def test_counts_follow_filters_search_and_row_scope(app):
    admin, viewer = client(app), client(app, 'viewer')
    ids = [admin('POST', '/api/ticket', {'title': title, 'owner': owner})[1]['id']
           for title, owner in (('alpha', 'mine'), ('beta', 'other'), ('gamma', 'mine'))]
    assert admin('POST', f'/api/ticket/{ids[0]}/moves/closed', {}, headers={b'if-match': admin('GET', f'/api/ticket/{ids[0]}')[2][b'etag']})[0] == 200
    assert admin('GET', tabs_url('ticket'))[1] == {
        'field': 'docstate', 'total': 3, 'items': [{'value': 'open', 'count': 2}, {'value': 'closed', 'count': 1}]}
    assert viewer('GET', tabs_url('ticket'))[1]['total'] == 2
    assert admin('GET', tabs_url('ticket', q='gamma'))[1]['items'] == [{'value': 'open', 'count': 1}]
    assert admin('GET', tabs_url('ticket', {'title': 'alpha'}))[1]['items'] == [{'value': 'closed', 'count': 1}]
    # The viewer can't read the owner, so it can't filter the counts by it either.
    assert viewer('GET', tabs_url('ticket', {'owner': 'mine'}))[0] == 403
    assert admin('GET', '/api/ticket/list_tabs?x=1')[0] == 422


@pytest.mark.parametrize('option', ['list_tabs', 'list_tab'])
def test_choosing_tabs_was_removed(option):
    with pytest.raises(ValueError, match=f'Probe.Meta.{option} was removed'):
        Registry(type('Probe', (Model,), {'title': Text(), 'Meta': type('Meta', (), {option: 'title'})}))
