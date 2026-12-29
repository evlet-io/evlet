"""The Activity: engine and user entries, reading under permissions, append-only storage and hash chains."""

import shutil
import sqlite3

import pytest

from evlet import (Activity, Attachments, Boolean, Child, ConflictError, Currency, Database, Decimal, EventStore, Integer, Link, Model,
                   Registry, Rule, Sequence, State, Table, Text, action)
from evlet import activity as activity_module
from evlet.auth import User
from evlet.calc import F
from evlet.identity import RecordId
from evlet.permissions import Policy
from support import PASSWORD, client, http
from support_records import ADMIN, ALL, EDITOR, VIEWER, build, patch, post

class Account(Model):
    permissions = {**ALL, 'viewer': Rule(('read',), scope=lambda user: {'public': True})}
    title = Text(default='')
    public = Boolean(default=True)


class Remark(Child):
    text = Text(default='')


class Item(Child):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update', 'delete')),
                   'viewer': Rule(('read',), read_fields=('qty', 'rate', 'shared'), scope=lambda user: {'shared': True})}
    qty = Decimal(default=1)
    rate = Currency(default=0)
    amount = Currency(derived=True)
    secret = Text(default='')
    shared = Boolean(default=True)
    remarks = Table(Remark)


class Invoice(Model):
    class Meta:
        activity = Activity(tamper_evident=True)

    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')),
                   'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'owner': user.id}),
                   'viewer': Rule(('read',), read_fields=('title', 'owner', 'account'))}
    title = Text(default='')
    cost = Currency(default=0)
    owner = Integer(default=0)
    account = Link(Account)
    number = Sequence('INV-{n:03}', assign_on='issued')
    lines = Table(Item)
    total = Currency(derived=True)
    def derive(self):
        for line in self.lines:
            line.amount = line.qty * line.rate
        self.total = sum(line.amount for line in self.lines)

    docstate = State(
        State.Step('draft'),
        State.Step('issued', lock=True),
        State.Step('void', lock=True, final=True),
        rules=(
            State.Move('draft', 'issued', 'Issue', key='issued'),
            State.Move('issued', 'void', 'Void', key='void', by=('admin',), remark='required'),
        ))

    @action('Rename', inputs={'title': Text(required=True)})
    def rename(self, title):
        self.title = title


class Memo(Model):
    """No State: the activity is turned on by Meta.activity, which also makes the model a document."""
    class Meta:
        activity = Activity()
        attachments = Attachments(max_files=3, max_size=1000)
    permissions = ALL
    title = Text(default='')


class Ticket(Model):
    """A Rule names 'activity' for the viewer, which adds it to admin and the editor (read and update)."""
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
                   'viewer': Rule(('read', 'activity'))}
    title = Text(default='')
    docstate = State(
        State.Step('open'),
        State.Step('closed'),
        rules=(
            State.Move('open', 'closed', 'Close', key='closed'),
        ))


class Notice(Model):
    """The editor only reads, so only admin may post; naming 'activity' for the viewer never removes admin."""
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read',)),
                   'viewer': Rule(('read', 'activity'))}
    title = Text(default='')
    docstate = State(
        State.Step('open'),
        State.Step('closed'),
        rules=(
            State.Move('open', 'closed', 'Close', key='closed'),
        ))


class Plain(Model):
    permissions = ALL
    title = Text(default='')


class Silent(Model):
    """A State with the activity turned off."""
    class Meta:
        activity = None
    permissions = ALL
    title = Text(default='')
    docstate = State(
        State.Step('open'),
        State.Step('closed'),
        rules=(
            State.Move('open', 'closed', 'Close', key='closed'),
        ))


MODELS = (Account, Invoice, Memo, Ticket, Notice, Plain, Silent)


@pytest.fixture
def app(serve):
    """Users admin (1), editor (2) and viewer (3); a public and a private account."""
    app = serve(*MODELS)
    call = client(app)
    app.accounts = {}
    for name, public in (('Public', True), ('Private', False)):
        status, account, _ = call('POST', '/api/account', {'title': name, 'public': public})
        assert status == 201, account
        app.accounts[name] = account['id']
    return app


def history(call, url, query=''):
    status, page, _ = call('GET', f'{url}/activity{query}')
    assert status == 200, page
    return page


def new_invoice(app, call, **values):
    body = {'title': 'First', 'cost': '5', 'owner': 2, 'account': app.accounts['Private'], 'children': {'lines': [
        {'_key': 'a', 'qty': '2', 'rate': '5', 'secret': 's1', 'children': {'remarks': [{'_key': 'r1', 'text': 'x'}]}},
        {'_key': 'b', 'qty': '1', 'rate': '3', 'shared': False}]}, **values}
    status, record, _ = call('POST', '/api/invoice', body)
    assert status == 201, record
    return record, f"/api/invoice/{record['id']}"


def stored(app):
    with app.database.transaction() as tx:
        return [dict(zip(('id', 'model', 'record_id', 'kind', 'actor', 'prev_hash', 'hash'), row)) for row in tx.connection.execute(
            'SELECT id, model, record_id, kind, actor, prev_hash, hash FROM evlet_activity ORDER BY id').fetchall()]


# Declarations

def test_activity_declarations_and_who_may_add_to_it():
    with pytest.raises(ValueError, match='True or False'):
        Activity(tamper_evident='yes')
    registry = Registry(*MODELS)
    assert set(registry.activities) == {Invoice, Memo, Ticket, Notice}
    assert registry.activities[Invoice].tamper_evident and not registry.activities[Memo].tamper_evident
    assert Memo.__declaration_mode__
    with pytest.raises(ValueError, match='Activity'):
        Registry(type('Wrong', (Model,), {'Meta': type('Meta', (), {'activity': True}), 'title': Text()}))
    row = type('Row', (Child,), {'Meta': type('Meta', (), {'activity': Activity()}), 'text': Text()})
    with pytest.raises(ValueError, match='Table rows'):
        Registry(type('Holder', (Model,), {'rows': Table(row)}))
    with pytest.raises(ValueError, match='no activity'):
        Policy(Registry(Plain), rules={('editor', Plain): Rule(('read', 'activity'))})
    policy = Policy(registry)

    def roles(model):
        return {role for role in ('admin', 'editor', 'viewer') if policy.allows(User(1, role, role), model, 'activity')}
    assert roles(Invoice) == roles(Memo) == {'admin', 'editor'}
    assert roles(Ticket) == {'admin', 'editor', 'viewer'} and roles(Notice) == {'admin', 'viewer'}
    assert roles(Plain) == roles(Silent) == set()


def test_custom_roles_and_overrides_decide_who_may_add_activity():
    """A role based on the editor adds to Activity like the editor; Controls overrides can take 'activity' away."""
    registry = Registry(*MODELS)
    roles = {'admin': 'admin', 'editor': 'editor', 'viewer': 'viewer', 'portal': 'portal', 'sales': 'editor', 'clerk': 'viewer'}

    def writers(policy, model):
        return {role for role in roles if policy.allows(User(1, role, role), model, 'activity')}
    policy = Policy(registry, roles=roles)
    assert writers(policy, Memo) == {'admin', 'editor', 'sales'}
    assert writers(policy, Ticket) == {'admin', 'editor', 'viewer', 'sales', 'clerk'}
    stricter = Policy(registry, roles=roles, overrides={('viewer', Ticket): Rule(('read',)), ('sales', Memo): Rule(('read',))})
    assert writers(stricter, Ticket) == {'admin', 'editor', 'sales', 'clerk'}
    assert writers(stricter, Memo) == {'admin', 'editor'}


# Engine entries

def test_creating_and_changing_a_record_writes_field_and_row_entries(app):
    call = client(app)
    record, url = new_invoice(app, call)
    rows = {row['qty']: row['id'] for row in record['children']['lines']}
    created = history(call, url)['items'][0]
    assert (created['kind'], created['actor']) == ('created', 1)
    fields = created['data']['fields']
    assert fields['title'] == {'old': None, 'new': 'First'} and fields['total'] == {'old': None, 'new': '13.00'}
    assert fields['docstate'] == {'old': None, 'new': 'draft'} and fields['account'] == {'old': None, 'new': app.accounts['Private']}
    # Numbers have their own entries; row links and positions are not values.
    assert 'number' not in fields
    added = created['data']['rows']['lines']['added']
    assert [item['fields']['qty']['new'] for item in added] == ['2.0000', '1.0000']
    assert set(added[0]['fields']) == {'qty', 'rate', 'amount', 'secret', 'shared'}
    assert added[0]['rows']['remarks']['added'][0]['fields'] == {'text': {'old': None, 'new': 'x'}}
    # A reorder alone is recorded as such.
    patch(call, url, {'children': {'lines': {'order': [rows['1.0000'], rows['2.0000']]}}})
    assert history(call, url)['items'][0]['data'] == {'rows': {'lines': {'reordered': True}}}
    # Field and row changes in one write: an update, a removal with its old values, and an addition.
    status, saved, _ = patch(call, url, {'title': 'Second', 'children': {'lines': {
        'update': [{'id': rows['2.0000'], 'qty': '3', 'children': {'remarks': {'create': [{'_key': 'r2', 'text': 'y'}]}}}],
        'delete': [rows['1.0000']], 'create': [{'_key': 'c', 'qty': '1', 'rate': '1'}]}}})
    assert status == 200, saved
    changed = history(call, url)['items'][0]
    assert changed['kind'] == 'changed' and changed['data']['fields'] == {
        'title': {'old': 'First', 'new': 'Second'}, 'total': {'old': '13.00', 'new': '16.00'}}
    lines = changed['data']['rows']['lines']
    assert lines['added'][0]['id'] == saved['_row_ids']['c']
    assert lines['updated'] == [{'id': rows['2.0000'], 'fields': {'qty': {'old': '2.0000', 'new': '3.0000'}, 'amount': {'old': '10.00', 'new': '15.00'}},
                                 'rows': {'remarks': {'added': [{'id': saved['_row_ids']['r2'], 'fields': {'text': {'old': None, 'new': 'y'}}}]}}}]
    assert lines['removed'][0]['id'] == rows['1.0000'] and lines['removed'][0]['fields']['rate'] == {'old': '3.00', 'new': None}
    assert 'reordered' not in lines
    # A write that changes nothing adds nothing.
    count = history(call, url)['total']
    patch(call, url, {'title': 'Second'})
    assert history(call, url)['total'] == count


def test_actions_moves_and_numbers_write_their_own_entries(app):
    call = client(app)
    _, url = new_invoice(app, call)
    assert post(call, url, 'actions/rename', {'title': 'Third'})[0] == 200
    assert history(call, url)['items'][0]['data'] == {'fields': {'title': {'old': 'First', 'new': 'Third'}}, 'action': 'rename'}
    assert post(call, url, 'moves/issued')[0] == 200
    number, moved = history(call, url)['items'][:2]
    assert moved['kind'] == 'moved' and moved['data'] == {'from': 'draft', 'to': 'issued', 'move': 'Issue'} and moved['rule'] == 'issued'
    assert number['kind'] == 'number' and number['data'] == {'field': 'number', 'number': 'INV-001'}
    # A void is a move with its remark, kept in the entry's own column.
    assert post(call, url, 'moves/void', {'remark': 'Wrong customer'})[0] == 200
    voided = history(call, url)['items'][0]
    assert (voided['data'], voided['rule'], voided['remark']) == ({'from': 'issued', 'to': 'void', 'move': 'Void'}, 'void', 'Wrong customer')


def test_attachments_and_deletes_are_recorded_and_models_without_activity_have_none(app):
    call = client(app)
    memo = call('POST', '/api/memo', {'title': 'Memo'})[1]
    memo_url = f"/api/memo/{memo['id']}"
    status, attached, _ = call('POST', memo_url + '/attachments', {'name': 'a.txt', 'content': 'aGVsbG8='})
    assert status == 201, attached
    assert call('DELETE', f"{memo_url}/attachments/{attached['id']}")[0] == 204
    removed, added_file, created_memo = history(call, memo_url)['items']
    assert created_memo['kind'] == 'created' and created_memo['data'] == {'fields': {'title': {'old': None, 'new': 'Memo'}}}
    assert added_file['data'] == {'action': 'added', 'id': attached['id'], 'name': 'a.txt', 'size': 5}
    assert removed['data'] == {'action': 'removed', 'id': attached['id'], 'name': 'a.txt'}
    # A deleted record's history stays in storage, but is not served.
    assert call('DELETE', memo_url, headers={b'if-match': call('GET', memo_url)[2][b'etag']})[0] == 204
    assert call('GET', memo_url + '/activity')[0] == 404
    assert [row['kind'] for row in stored(app) if row['model'] == 'memo'] == ['created', 'file', 'file', 'deleted']
    plain = call('POST', '/api/plain', {'title': 'Plain'})[1]
    assert call('GET', f"/api/plain/{plain['id']}/activity")[0] == 404
    silent = call('POST', '/api/silent', {'title': 'Silent'})[1]
    assert post(call, f"/api/silent/{silent['id']}", 'moves/closed')[0] == 200
    assert call('GET', f"/api/silent/{silent['id']}/activity")[0] == 404
    assert {row['model'] for row in stored(app)} == {'memo'}
    models = {model['name']: model for model in call('GET', '/api/schema')[1]['models']}
    assert 'activity' not in models['plain'] and 'activity' not in models['silent']
    assert models['memo']['activity'] == {'tamper_evident': False, 'kinds': ['note', 'message', 'call', 'follow_up', 'follow_up_done']}


# Reading with permissions

def test_reading_removes_values_rows_and_states_the_caller_cannot_read(app):
    admin, editor, viewer = client(app), client(app, 'editor'), client(app, 'viewer')
    record, url = new_invoice(app, admin)
    rows = {row['qty']: row['id'] for row in record['children']['lines']}
    post(admin, url, 'moves/issued')
    seen = history(viewer, url)
    number, moved, created = seen['items']
    # The viewer reads title, owner and account; the private account's id is hidden; so is the State.
    assert created['partial'] and created['data']['fields'] == {
        'title': {'old': None, 'new': 'First'}, 'owner': {'old': None, 'new': 2}, 'account': {'old': None, 'new': None}}
    # Rows outside the viewer's row scope are left out; row fields it cannot read are removed.
    added = created['data']['rows']['lines']['added']
    assert [item['id'] for item in added] == [rows['2.0000']]
    assert added[0]['fields'] == {'qty': {'old': None, 'new': '2.0000'}, 'rate': {'old': None, 'new': '5.00'}, 'shared': {'old': None, 'new': True}}
    assert added[0]['rows']['remarks']['added'][0]['fields'] == {'text': {'old': None, 'new': 'x'}}
    # Entries about a State or a number the caller cannot read show as changes with nothing in them.
    assert moved == {**moved, 'kind': 'changed', 'data': {}, 'partial': True}
    assert number['kind'] == 'changed' and number['data'] == {} and number['partial']
    assert seen['total'] == 3 and seen['users'] == {'1': 'admin'}
    # The editor reads everything of its own invoices, and nothing of others.
    mine = history(editor, url)['items']
    assert mine[1]['data'] == {'from': 'draft', 'to': 'issued', 'move': 'Issue'} and 'partial' not in mine[2]
    _, theirs = new_invoice(app, admin, owner=1)
    assert editor('GET', theirs + '/activity')[0] == 404
    assert editor('POST', theirs + '/activity', {'kind': 'note', 'text': 'Hi'})[0] == 404
    # An action's name is left out for roles that cannot read the State.
    _, renamed = new_invoice(app, admin)
    assert post(admin, renamed, 'actions/rename', {'title': 'Renamed'})[0] == 200
    assert history(viewer, renamed)['items'][0]['data'] == {'fields': {'title': {'old': 'First', 'new': 'Renamed'}}}
    assert history(admin, renamed)['items'][0]['data']['action'] == 'rename'
    # Removed rows are hidden under a row scope, since they can no longer be checked against it.
    draft, draft_url = new_invoice(app, admin)
    lines = {row['qty']: row['id'] for row in draft['children']['lines']}
    patch(admin, draft_url, {'children': {'lines': {'delete': [lines['2.0000']]}}})
    change = history(viewer, draft_url)['items'][0]
    assert change['partial'] and 'rows' not in change['data']
    assert history(admin, draft_url)['items'][0]['data']['rows']['lines']['removed'][0]['id'] == lines['2.0000']
    # Paging, newest first.
    page = history(admin, url, '?limit=2&offset=1')
    assert [item['kind'] for item in page['items']] == ['moved', 'created'] and (page['limit'], page['offset'], page['total']) == (2, 1, 3)
    for query in ('?limit=0', '?limit=101', '?offset=-1', '?page=1', '?limit=1&limit=2'):
        assert admin('GET', f'{url}/activity{query}')[0] == 422, query
    assert admin('GET', '/api/invoice/999/activity')[0] == 404


# User entries

@pytest.fixture
def invoice(app):
    """An invoice the editor owns, and the three signed-in callers."""
    admin, editor, viewer = client(app), client(app, 'editor'), client(app, 'viewer')
    _, url = new_invoice(app, admin)
    return url, admin, editor, viewer


def test_user_entries_of_each_kind(invoice):
    url, admin, editor, viewer = invoice
    assert editor('GET', url)[1]['_activity'] == {'count': 1, 'open_follow_ups': 0}

    def write(body, who=editor):
        return who('POST', url + '/activity', body)
    status, note, _ = write({'kind': 'note', 'text': '  Called back  '})
    assert status == 201 and (note['kind'], note['actor'], note['data']) == ('note', 2, {'text': 'Called back'})
    assert write({'kind': 'message', 'text': 'Sent prices', 'subject': 'Prices', 'party': 'Acme'})[1]['data'] == {
        'text': 'Sent prices', 'subject': 'Prices', 'party': 'Acme', 'direction': 'out'}
    assert write({'kind': 'call', 'text': 'Asked for terms', 'direction': 'in', 'minutes': 12})[1]['data'] == {
        'text': 'Asked for terms', 'party': None, 'direction': 'in', 'minutes': 12}
    status, follow_up, _ = write({'kind': 'follow_up', 'text': 'Send the contract', 'due': '2026-11-10', 'assignee': 3})
    assert status == 201 and follow_up['data'] == {'text': 'Send the contract', 'due': '2026-11-10', 'assignee': 3}
    assert follow_up['done'] is None
    assert editor('GET', url)[1]['_activity'] == {'count': 5, 'open_follow_ups': 1}
    # A follow up is completed once, by a role that may write the activity.
    assert write({'kind': 'follow_up_done', 'follow_up': follow_up['id']}, viewer)[0] == 403
    status, done, _ = write({'kind': 'follow_up_done', 'follow_up': follow_up['id'], 'text': 'Signed'})
    assert status == 201 and done['data'] == {'follow_up': follow_up['id'], 'text': 'Signed'}
    assert write({'kind': 'follow_up_done', 'follow_up': follow_up['id']})[0] == 409
    status, error, _ = write({'kind': 'follow_up_done', 'follow_up': note['id']})
    assert status == 422 and 'follow_up' in error['fields']
    page = history(viewer, url)
    assert [item['kind'] for item in page['items']] == ['follow_up_done', 'follow_up', 'call', 'message', 'note', 'created']
    assert page['items'][1]['done'] == done['id'] and page['users'] == {'1': 'admin', '2': 'editor', '3': 'viewer'}
    assert viewer('GET', url)[1]['_activity'] == {'count': 6, 'open_follow_ups': 0}


@pytest.mark.parametrize('body, key', [
    ({'kind': 'note'}, 'text'), ({'kind': 'note', 'text': '   '}, 'text'), ({'kind': 'note', 'text': 'x' * 10001}, 'text'),
    ({'kind': 'note', 'text': 'Hi', 'due': '2026-01-01'}, '_form'), ({'kind': 'created', 'text': 'Hi'}, 'kind'),
    ({'text': 'Hi'}, 'kind'), ({'kind': 'message', 'text': 'Hi', 'direction': 'sideways'}, 'direction'),
    ({'kind': 'message', 'text': 'Hi', 'subject': 's' * 201}, 'subject'),
    ({'kind': 'call', 'text': 'Hi', 'minutes': -1}, 'minutes'), ({'kind': 'call', 'text': 'Hi', 'minutes': True}, 'minutes'),
    ({'kind': 'follow_up', 'text': 'Hi', 'due': '10-11-2026'}, 'due'), ({'kind': 'follow_up', 'text': 'Hi', 'due': '2026-02-30'}, 'due'),
    ({'kind': 'follow_up', 'text': 'Hi', 'assignee': 999}, 'assignee'), ({'kind': 'follow_up', 'text': 'Hi', 'assignee': '2'}, 'assignee'),
    ({'kind': 'follow_up_done', 'follow_up': 999}, 'follow_up'),
    ({'kind': 'note', 'text': 'a\ud800b'}, 'text'), ({'kind': 'message', 'text': 'x', 'party': '\udfff'}, 'party'),
])
def test_invalid_user_entries_are_refused(invoice, body, key):
    url, admin, editor, viewer = invoice
    status, error, _ = editor('POST', url + '/activity', body)
    assert status == 422 and key in error['fields'], error
    if 'udfff' in ascii(body) or 'ud800' in ascii(body):
        assert list(error['fields'].values()) == ['Expected valid Unicode text']


def test_user_entries_are_append_only_and_follow_the_rules(app, invoice):
    url, admin, editor, viewer = invoice
    # The assignee must be able to read the record.
    _, theirs = new_invoice(app, admin, owner=1)
    assert admin('POST', theirs + '/activity', {'kind': 'follow_up', 'text': 'Hi', 'assignee': 2})[1]['fields'] == {
        'assignee': 'This user cannot read this record'}
    # Viewers cannot post; entries can be added on a locked or void record; nothing edits or deletes them.
    status, note, _ = editor('POST', url + '/activity', {'kind': 'note', 'text': 'Hi'})
    assert viewer('POST', url + '/activity', {'kind': 'note', 'text': 'Hi'})[0] == 403
    post(admin, url, 'moves/issued')
    post(admin, url, 'moves/void', {'remark': 'Duplicate'})
    assert editor('POST', url + '/activity', {'kind': 'note', 'text': 'Kept for the audit'})[0] == 201
    for method in ('PATCH', 'DELETE', 'PUT'):
        assert admin(method, url + '/activity', {'kind': 'note', 'text': 'x'})[0] == 405, method
    assert admin('DELETE', f"{url}/activity/{note['id']}")[0] in (404, 405)
    assert admin('POST', '/api/plain/1/activity', {'kind': 'note', 'text': 'x'})[0] == 404
    schema = {role: next(model for model in who('GET', '/api/schema')[1]['models'] if model['name'] == 'invoice')['activity']
              for role, who in (('editor', editor), ('viewer', viewer))}
    assert schema['editor']['kinds'] == ['note', 'message', 'call', 'follow_up', 'follow_up_done'] and schema['viewer']['kinds'] == []
    assert schema['viewer']['tamper_evident'] is True
    # A Rule naming 'activity' adds roles; an editor that only reads may not post.
    ticket = f"/api/ticket/{admin('POST', '/api/ticket', {'title': 'T'})[1]['id']}"
    assert viewer('POST', ticket + '/activity', {'kind': 'note', 'text': 'Seen'})[0] == 201
    assert editor('POST', ticket + '/activity', {'kind': 'note', 'text': 'Seen'})[0] == 201
    notice = f"/api/notice/{admin('POST', '/api/notice', {'title': 'N'})[1]['id']}"
    assert editor('POST', notice + '/activity', {'kind': 'note', 'text': 'Seen'})[0] == 403
    assert admin('POST', notice + '/activity', {'kind': 'note', 'text': 'Seen'})[0] == 201
    assert viewer('POST', notice + '/activity', {'kind': 'note', 'text': 'Seen'})[0] == 201


def test_python_posts_and_reads_with_the_same_checks(app, invoice):
    url, admin, editor, viewer = invoice
    record_id = RecordId(url.rsplit('/', 1)[1])
    with app.business.context(VIEWER) as context:
        with pytest.raises(Exception, match='cannot write'):
            activity_module.post(context, Invoice, record_id, 'note', text='Hi')
        assert activity_module.entries(context, 'invoice', record_id)['total'] == 1
    with app.business.context(EDITOR) as context:
        entry = activity_module.post(context, Invoice, record_id, 'note', text='From code')
    assert history(admin, url)['items'][0]['id'] == entry['id']


def test_activity_entries_are_published_as_events(tmp_path):
    database = Database(tmp_path / 'events.sqlite3', Registry(*MODELS))
    app = build(database, events=EventStore(database))
    http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})
    call = client(app)
    memo = call('POST', '/api/memo', {'title': 'Memo'})[1]
    cursor = call('GET', '/api/_events')[1]['cursor']
    assert call('POST', f"/api/memo/{memo['id']}/activity", {'kind': 'note', 'text': 'Hi'})[0] == 201
    assert call('GET', f'/api/_events?cursor={cursor}')[1]['items'] == [{'model': 'memo', 'id': memo['id'], 'deleted': False, 'activity': True}]
    database.close()


# Storage

def test_entries_are_append_only_and_tampering_is_detected(app):
    call = client(app)
    _, url = new_invoice(app, call)
    post(call, url, 'moves/issued')
    for text in ('One', 'Two', 'Three'):
        call('POST', url + '/activity', {'kind': 'note', 'text': text})
    call('POST', '/api/memo', {'title': 'Memo'})
    entries = stored(app)
    invoice = [row for row in entries if row['model'] == 'invoice']
    # Memo entries are not hashed; invoice entries form one chain per record.
    assert all(row['hash'] is None for row in entries if row['model'] == 'memo')
    assert invoice[0]['prev_hash'] is None and all(row['prev_hash'] == before['hash'] for before, row in zip(invoice, invoice[1:]))
    assert activity_module.verify(app.database) == (len(invoice), [])
    for sql, values in (('UPDATE evlet_activity SET data=? WHERE id=?', ('{}', invoice[1]['id'])),
                        ('DELETE FROM evlet_activity WHERE id=?', (invoice[1]['id'],)),
                        ("INSERT OR REPLACE INTO evlet_activity (id, model, record_id, kind, actor, at, data) "
                         "VALUES (?, 'invoice', 1, 'note', '1', 'x', '{}')", (invoice[0]['id'],))):
        # The append-only triggers refuse the change.
        with pytest.raises((ConflictError, sqlite3.OperationalError)):
            with app.database.transaction() as tx:
                tx.connection.execute(sql, values)
    assert stored(app) == entries
    # Someone with direct database access removes the guard and edits or deletes entries.
    with app.database.transaction() as tx:
        tx.connection.execute('DROP TRIGGER evlet_activity_no_update')
        tx.connection.execute('DROP TRIGGER evlet_activity_no_delete')
        # Entries: created, moved, number and three notes.
        tx.connection.execute('DELETE FROM evlet_activity WHERE id=?', (invoice[1]['id'],))
        tx.connection.execute("UPDATE evlet_activity SET data='{\"text\":\"Changed\"}' WHERE id=?", (invoice[3]['id'],))
        tx.connection.execute('UPDATE evlet_activity SET hash=NULL, prev_hash=NULL WHERE id=?', (invoice[5]['id'],))
    checked, breaks = activity_module.verify(app.database)
    assert checked == len(invoice) - 2
    assert [(entry, message) for entry, _, _, message in breaks] == [
        (invoice[2]['id'], 'the previous hash does not match the entry before it'),
        (invoice[3]['id'], 'the hash does not match the entry'),
        (invoice[5]['id'], 'this entry has no hash, but its model is tamper evident')]
    assert {(model, record_id) for _, model, record_id, _ in breaks} == {('invoice', invoice[0]['record_id'])}
    # Stripping every hash of a record of a tamper-evident model is reported too.
    _, other = new_invoice(app, call)
    other_id = RecordId(other.rsplit('/', 1)[1])
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_activity SET hash=NULL, prev_hash=NULL WHERE model=? AND record_id=?', ('invoice', other_id))
    stripped = [entry for entry in activity_module.verify(app.database)[1] if entry[2] == other_id]
    assert [message for *_, message in stripped] == ['this entry has no hash, but its model is tamper evident']


def test_a_database_without_the_replace_guard_gets_it_on_start(app):
    with app.database.transaction() as tx:
        tx.connection.execute('DROP TRIGGER evlet_activity_no_replace')
    app.initialize()
    with app.database.transaction() as tx:
        assert tx.connection.execute("SELECT 1 FROM sqlite_master WHERE name='evlet_activity_no_replace'").fetchone()


def test_post_runs_in_its_own_savepoint_with_the_recursion_guard(app, monkeypatch):
    call = client(app)
    record, url = new_invoice(app, call)
    real = activity_module.shown

    def fail(*args):
        raise RuntimeError('reading the entry back failed')
    with app.business.context(EDITOR) as context:
        monkeypatch.setattr(activity_module, 'shown', fail)
        with pytest.raises(RuntimeError):
            activity_module.post(context, Invoice, record['id'], 'note', text='Lost')
        monkeypatch.setattr(activity_module, 'shown', real)
        activity_module.post(context, Invoice, record['id'], 'note', text='Kept')
        # Posting to the record an operation is changing is refused, like any recursive change.
        context._active.append((Invoice, RecordId(record['id'])))
        with pytest.raises(Exception, match='Recursive'):
            activity_module.post(context, Invoice, record['id'], 'note', text='Inner')
        context._active.pop()
    assert [item['data'].get('text') for item in history(call, url)['items']] == ['Kept', None]


def test_a_failed_operation_leaves_no_activity_entry(app, monkeypatch):
    call = client(app)
    record, url = new_invoice(app, call)

    def fail(*args):
        raise RuntimeError('number entry failed')
    with app.business.context(ADMIN) as context:
        monkeypatch.setattr(activity_module, 'number', fail)
        with pytest.raises(RuntimeError):
            context.move(Invoice, record['id'], 'issued')
        monkeypatch.undo()
        context.update(Invoice, record['id'], title='After')
    saved = call('GET', url)[1]
    assert saved['docstate'] == 'draft' and saved['number'] is None and saved['title'] == 'After'
    assert [item['kind'] for item in history(call, url)['items']] == ['changed', 'created']
    assert activity_module.verify(app.database)[1] == []
    assert post(call, url, 'moves/issued')[1]['number'] == 'INV-001'


def test_the_verify_command_reports_breaks(app, tmp_path, capsys):
    from evlet.cli.main import main
    call = client(app)
    record, url = new_invoice(app, call)
    post(call, url, 'moves/issued')
    root = tmp_path / 'project'
    (root / 'apps').mkdir(parents=True)
    instance = root / 'instances' / 'acme'
    (instance / 'data').mkdir(parents=True)
    (instance / 'config.py').write_text("from evlet import Instance\n\ninstance = Instance(name='acme', domain=None)\n")
    app.database.close()  # The last connection to close folds the write-ahead log into the file it copies.
    shutil.copy(app.database.path, instance / 'data' / 'database.sqlite3')
    main(['activity', 'verify', 'acme', '--project', str(root)])
    assert capsys.readouterr().out == 'Activity verified: 3 hashed entries, no breaks\n'
    with sqlite3.connect(instance / 'data' / 'database.sqlite3') as connection:
        connection.execute('DROP TRIGGER evlet_activity_no_update')
        connection.execute("UPDATE evlet_activity SET actor='3' WHERE kind='moved'")
        entry = connection.execute("SELECT id FROM evlet_activity WHERE kind='moved'").fetchone()[0]
    with pytest.raises(SystemExit) as exit:
        main(['activity', 'verify', 'acme', '--project', str(root)])
    assert exit.value.code == 1
    output = capsys.readouterr()
    assert output.out == f"Entry {entry} (invoice {record['id']}): the hash does not match the entry\n"
    assert output.err == '1 break in 3 hashed entries\n'
    with pytest.raises(SystemExit):
        main(['activity', 'verify', 'other', '--project', str(root)])
