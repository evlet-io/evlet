"""Releases: numbered versions made by moves into release steps, lazy snapshots, versions and diffs, and Restore."""

import pytest

from evlet import Child, Decimal, Integer, Link, Model, Rule, State, Table, Text, ValidationError, action, release
from evlet.identity import RecordId
from support_states import ADMIN, etag, move, patch, record_id, signed, start, template

Step, Move = State.Step, State.Move
CALLS = []


class BillLine(Child):
    item = Text(default='')
    qty = Integer(default=1)


class Bill(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')),
                   'viewer': Rule(('read',), read_fields=('title', 'docstate'))}
    title = Text(default='')
    secret = Text(default='')
    note = Text(versioned=False)
    lines = Table(BillLine)
    docstate = State(
        Step('draft'), Step('issued', lock=True, release=True), Step('void', lock=True, final=True),
        rules=(Move('draft', 'issued', 'Issue', key='issue'), Move('issued', 'draft', 'Reopen', key='reopen', remark='required'),
               Move('issued', 'void', 'Void', key='void', remark='required')))

    @release
    def stamp(self):
        CALLS.append((self.release.number, self.release.previous))
        self.note = f'released v{self.release.number}'

    @release.exit
    def unstamp(self):
        CALLS.append(('exit', self.docstate))


class Order(Model):
    """Several release steps: moves within them run neither release hook."""
    title = Text(default='')
    note = Text(versioned=False)
    docstate = State(
        Step('draft'), Step('quote'), Step('issued', release=True), Step('overdue', release=True),
        Step('paid', release=True, final=True), Step('void', final=True),
        rules=(Move(('draft', 'quote'), 'issued', 'Issue', key='issue'), Move('draft', 'quote', 'Quote', key='quote'),
               Move('issued', 'overdue', 'Overdue', key='overdue', ask=('note', 'title')),
               Move(('issued', 'overdue'), 'paid', 'Pay', key='pay'),
               Move(('issued', 'overdue'), 'draft', 'Reopen', key='reopen'), Move('draft', 'void', 'Void', key='void')))

    @release
    def post(self):
        CALLS.append(('release', self.release.number))

    @release.exit
    def unpost(self):
        CALLS.append(('exit', self.docstate))


class Clause(Child):
    text = Text(default='')


class Contract(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete', 'restore')), 'editor': Rule(('read', 'create', 'update'))}
    code = Text(unique=True)
    title = Text(default='')
    note = Text(versioned=False)
    days = Integer(default=30)
    clauses = Table(Clause)
    docstate = State(Step('draft'), Step('signed', lock=True, release=True),
                     rules=(Move('draft', 'signed', 'Sign', key='sign'), Move('signed', 'draft', 'Reopen', key='reopen')))


class Delivery(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    contract = Link(Contract)


class OfferLine(Child):
    text = Text(default='')
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'clerk': Rule(('read', 'update')),
                   'scribe': Rule(('read', 'create', 'update'), read_fields=('text',), write_fields=())}


class Offer(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete', 'restore')),
                   'clerk': Rule(('read', 'update', 'restore')), 'scribe': Rule(('read', 'update', 'restore'))}
    title = Text(default='')
    lines = Table(OfferLine)
    docstate = State(Step('draft'), Step('sent', lock=True, release=True),
                     rules=(Move('draft', 'sent', 'Send', key='send'), Move('sent', 'draft', 'Reopen', key='reopen')))


class Line(Child):
    qty = Decimal(scale=2)


class Arrival(Child):
    qty = Decimal(scale=2)
    note = Text(default='')


class Transfer(Model):
    """Its arrivals log takes rows from trusted code while the transfer is released."""
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    title = Text(default='Transfer')
    lines = Table(Line)
    arrivals = Table(Arrival, append_when_released=True)
    docstate = State(Step('draft'), Step('sent', release=True), Step('void', final=True),
                     rules=(Move('draft', 'sent', 'Send', key='send'), Move('sent', 'void', 'Void', key='void')))

    @release
    def posted(self):
        pass

    @release.exit
    def unposted(self):
        pass

    @action
    def receive(self):
        self.arrivals = [*({'id': row.id, 'qty': row.qty, 'note': row.note} for row in self.arrivals), {'qty': '2', 'note': 'dock 3'}]


MODELS = (Bill, Order, Contract, Delivery, Offer, Transfer)


def seed(app):
    c = signed(app)
    bill = c('POST', '/api/bill', {'title': 'Desk', 'secret': 's1', 'children': {'lines': [{'item': 'a'}]}})[1]['id']
    status, contract, _ = c('POST', '/api/contract', {'code': 'C-1', 'title': 'First', 'note': 'n0',
                                                      'children': {'clauses': [{'text': 'a'}, {'text': 'b'}]}})
    assert status == 201, contract
    url = f"/api/contract/{contract['id']}"
    move(c, url, 'sign')
    move(c, url, 'reopen')
    return {'bill': f'/api/bill/{bill}', 'contract': url}


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, *MODELS, roles=('clerk', 'scribe'), users=('editor', 'viewer', 'clerk', 'scribe'), seed=seed)


@pytest.fixture
def app(built, tmp_path):
    CALLS.clear()
    with built.open(tmp_path) as app:
        app.urls = built.data
        yield app


def releases(app, url, snapshot=None):
    """(number, snapshot, drifted, data) of each release row of a record."""
    model = url.split('/')[2]
    query = 'SELECT number, snapshot, drifted, data FROM evlet_releases WHERE model=? AND record_id=?'
    if snapshot is not None:
        query += f' AND snapshot={int(snapshot)}'
    with app.database.transaction() as tx:
        return [tuple(row) for row in tx.connection.execute(query + ' ORDER BY number, snapshot', (model, int(RecordId(record_id(url)))))]


def test_entering_a_release_step_releases_and_snapshots_only_on_leaving(app):
    c, url = signed(app), app.urls['bill']
    body = move(c, url, 'issue')[1]
    # v0: the @release hook ran with no previous version and set an unversioned field.
    assert CALLS == [(0, None)] and body['note'] == 'released v0'
    assert body['_version'] == {'number': 0, 'released': True, 'state': 'issued'}
    assert [row[:2] for row in releases(app, url)] == [(0, 0)]
    issued = c('GET', url + '/activity')[1]['items'][0]
    assert issued['data']['release'] == 0 and 'base' not in issued
    # Leaving the release snapshots it, once; the content is unchanged, so it still reads as v0.
    body = move(c, url, 'reopen', {'remark': 'Price'})[1]
    assert [row[:2] for row in releases(app, url)] == [(0, 0), (0, 1)] and body['_version']['released'] is True
    assert [item['kind'] for item in c('GET', url + '/activity')[1]['items'][:2]] == ['moved', 'snapshot']
    assert CALLS == [(0, None), ('exit', 'issued')]
    # Issued again unchanged: no new version, but @release runs again with the same number.
    assert move(c, url, 'issue')[1]['_version'] == {'number': 0, 'released': True, 'state': 'issued'}
    assert CALLS[-1] == (0, None) and 'release' not in c('GET', url + '/activity')[1]['items'][0]['data']
    move(c, url, 'reopen', {'remark': 'Again'})
    assert len(releases(app, url, snapshot=1)) == 1
    # An unversioned change does not make the document modified; a versioned one does.
    assert patch(c, url, {'note': 'checked'})[1]['_version']['released'] is True
    assert patch(c, url, {'title': 'Desk 2'})[1]['_version'] == {'number': 0, 'released': False, 'state': 'issued'}
    body = move(c, url, 'issue')[1]
    assert body['_version'] == {'number': 1, 'released': True, 'state': 'issued'}
    number, previous = CALLS[-1]
    assert number == 1 and previous['title'] == 'Desk' and 'note' not in previous and 'docstate' not in previous
    # A document with a release cannot be deleted.
    move(c, url, 'reopen', {'remark': 'x'})
    assert c('DELETE', url, headers=etag(c, url))[0] == 409


def test_versions_come_only_from_moves(app):
    from evlet.documents import Context
    from evlet.permissions import CORRECTIONS
    c, url = signed(app), app.urls['bill']
    # The manual Release is gone: no route, no Context.release(), no release permission.
    assert c('POST', url + '/release', {}, headers=etag(c, url))[:2] == (405, {'error': 'Method not allowed'})
    assert not hasattr(Context, 'release') and CORRECTIONS == ('restore',)
    assert releases(app, url) == []


def test_release_hooks_run_on_every_entry_and_exit_only(app):
    c = signed(app)
    for start_moves in ((), ('quote',)):
        url = '/api/order/' + c('POST', '/api/order', {'title': 'Desk'})[1]['id']
        CALLS.clear()
        for key in (*start_moves, 'issue'):
            move(c, url, key)
        # Entry from draft and from quote runs @release once.
        assert CALLS == [('release', 0)]
    # Moves within the released set run neither hook; they may change versioned=False fields only.
    assert move(c, url, 'overdue', {'note': 'late'})[0] == 200 and CALLS == [('release', 0)]
    move(c, url, 'reopen')
    move(c, url, 'issue')
    assert CALLS == [('release', 0), ('exit', 'overdue'), ('release', 0)]
    assert move(c, url, 'overdue', {'title': 'Chair'})[:2] == (409, {'error': 'title is part of the issued document; reopen it to change it'})
    move(c, url, 'pay')
    assert CALLS[-1] == ('release', 0) and len(CALLS) == 3


def test_drift_is_marked_and_logged(app, caplog):
    c, url = signed(app), app.urls['bill']
    move(c, url, 'issue')
    with app.database.transaction() as tx, tx.maintenance():
        tx.update(Bill, record_id(url), title='Changed outside')
    with caplog.at_level('WARNING', logger='evlet.statemanager'):
        move(c, url, 'reopen', {'remark': 'Fix'})
    assert releases(app, url, snapshot=1)[0][2] == 1 and 'changed outside the engine' in caplog.text
    entry = next(item for item in c('GET', url + '/activity')[1]['items'] if item['kind'] == 'snapshot')
    assert entry['data'] == {'number': 0, 'drifted': True}


def test_versions_list_one_version_and_diff_with_field_permissions(app):
    c, viewer, url = signed(app), signed(app, 'viewer'), app.urls['bill']
    move(c, url, 'issue')
    move(c, url, 'reopen', {'remark': 'x'})
    patch(c, url, {'title': 'Desk 2', 'secret': 's2', 'children': {'lines': [{'item': 'b'}]}})
    move(c, url, 'issue')
    assert [(item['number'], item['state']) for item in c('GET', url + '/versions')[1]['items']] == [(1, 'issued'), (0, 'issued')]
    first = c('GET', url + '/versions/0')[1]['document']
    assert (first['title'], first['secret'], [line['item'] for line in first['children']['lines']]) == ('Desk', 's1', ['a'])
    # Field permissions apply to old versions too: the viewer reads the title only.
    assert set(viewer('GET', url + '/versions/0')[1]['document']) == {'id', 'title', 'children'}
    changes = c('GET', url + '/versions/0/diff/1')[1]['changes']
    assert changes['fields'] == {'secret': {'old': 's1', 'new': 's2'}, 'title': {'old': 'Desk', 'new': 'Desk 2'}}
    assert [row['item'] for row in changes['rows']['lines']['added']] == ['b'] and len(changes['rows']['lines']['removed']) == 1
    assert c('GET', url + '/versions/1/diff/current')[1]['changes'] == {}
    assert c('GET', url + '/versions/7')[0] == 404 and c('GET', url + '/versions/x')[0] == 422


# Restore

def restore(c, url, body):
    return c('POST', url + '/restore', body, headers=etag(c, url))


def test_restore_moves_forward_with_the_release_content(app):
    c, url = signed(app), app.urls['contract']
    first = c('GET', url)[1]['children']['clauses']
    patch(c, url, {'title': 'Second', 'note': 'n1', 'days': 60, 'children': {'clauses': [{'id': first[1]['id']}, {'text': 'c'}]}})
    status, body, _ = restore(c, url, {'version': 0, 'remark': 'Back to the signed terms'})
    assert status == 200, body
    assert (body['title'], body['days'], body['note']) == ('First', 30, 'n1')
    # The clause deleted since comes back under its own id; the one added since is gone.
    assert [(row['id'], row['text']) for row in body['children']['clauses']] == [(first[0]['id'], 'a'), (first[1]['id'], 'b')]
    # A restore is a change after the latest release (v0 here), so the record reads as modified, with v0's content.
    assert body['_restore'] == {'version': 0, 'dropped': [], 'kept': []}
    assert body['_version'] == {'number': 0, 'released': False, 'state': 'signed'}
    entry = c('GET', url + '/activity')[1]['items'][0]
    assert (entry['kind'], entry['remark'], entry['data']['number']) == ('restored', 'Back to the signed terms', 0)
    # Numbers only increase: changed and signed, it is v1.
    patch(c, url, {'title': 'Third'})
    assert move(c, url, 'sign')[1]['_version']['number'] == 1


def test_restore_refusals(app):
    c, url = signed(app), app.urls['contract']
    assert restore(signed(app, 'editor'), url, {'version': 0, 'remark': 'x'})[0] == 403
    assert restore(c, url, {'version': 0})[1]['fields'] == {'remark': 'Restore needs a remark'}
    assert restore(c, url, {'version': 4, 'remark': 'x'})[0] == 404
    assert restore(c, url, {'version': 'v0', 'remark': 'x'})[0] == 422
    move(c, url, 'sign')
    assert restore(c, url, {'version': 0, 'remark': 'x'})[:2] == (409, {'error': 'Move back to an editable state first'})
    move(c, url, 'reopen')
    c('POST', '/api/delivery', {'contract': record_id(url)})
    status, body, _ = restore(c, url, {'version': 0, 'remark': 'x'})
    assert status == 409 and body['error'].startswith('Restore is blocked while other records depend on this one: Delivery')


def test_restore_keeps_a_unique_value_taken_since_and_reports_fields(app):
    from evlet.statemanager import restorable
    c, url = signed(app), app.urls['contract']
    patch(c, url, {'code': 'C-2'})
    c('POST', '/api/contract', {'code': 'C-1'})
    body = restore(c, url, {'version': 0, 'remark': 'x'})[1]
    assert body['code'] == 'C-2' and body['_restore']['kept'] == ['code']
    # A field the release held that the model lost is dropped and listed; one added since takes its default.
    with app.business.context(ADMIN) as context:
        current = context._tx.get(Contract, record_id(url))
        current._rows = {}
        values, dropped = restorable(Contract, {'id': 'x', 'gone': 1, 'title': 'T', 'children': {}}, current, app.database.registry)
    assert dropped == ['gone'] and values['title'] == 'T' and values['days'] == 30 and 'note' not in values


@pytest.mark.parametrize('role, message', [('clerk', 'You do not have permission'), ('scribe', 'Your role cannot write text')])
def test_restore_re_creates_rows_only_with_create_and_write_permission(app, role, message):
    admin = signed(app)
    url = f"/api/offer/{admin('POST', '/api/offer', {'children': {'lines': [{'text': 'a'}, {'text': 'b'}]}})[1]['id']}"
    move(admin, url, 'send')
    move(admin, url, 'reopen')
    kept = admin('GET', url)[1]['children']['lines'][1]['id']
    patch(admin, url, {'children': {'lines': [{'id': kept}]}})
    status, body, _ = restore(signed(app, role), url, {'version': 0, 'remark': 'Back'})
    assert status == 403 and body['error'].startswith(message), body
    assert len(admin('GET', url)[1]['children']['lines']) == 1
    assert restore(admin, url, {'version': 0, 'remark': 'Back'})[0] == 200


# append_when_released: trusted code appends rows to one Table of a released record

@pytest.fixture
def sent(app):
    with app.business.context(ADMIN) as context:
        record = context.create(Transfer, children={'lines': [{'qty': '5'}], 'arrivals': [{'qty': '1'}]})
        context.move(Transfer, record.id, 'send')
    return record.id


def arrivals(app, transfer):
    with app.business.context(ADMIN) as context:
        record = context.get(Transfer, transfer)
        return [(str(row.qty), row.note) for row in record.arrivals], record


def test_code_appends_rows_to_the_opted_in_table_of_a_released_record(app, sent):
    first = arrivals(app, sent)[1].arrivals[0].id
    with app.business.context(ADMIN) as context:
        context.update(Transfer, sent, children={'arrivals': [{'id': first}, {'qty': '3', 'note': 'late'}]})
    with app.business.context(ADMIN) as context:
        context.action(Transfer, sent, 'receive')
    found, record = arrivals(app, sent)
    assert found == [('1.00', ''), ('3.00', 'late'), ('2.00', 'dock 3')] and record.docstate == 'sent'


def test_saved_rows_and_other_tables_stay_locked_even_for_code(app, sent):
    _, record = arrivals(app, sent)
    first, line = record.arrivals[0].id, record.lines[0].id
    for children in ({'arrivals': [{'id': first, 'qty': '9'}]},              # a saved row changed
                     {'arrivals': [{'qty': '4'}, {'id': first}]},             # a new row before a saved one
                     {'arrivals': []},                                        # a saved row removed
                     {'lines': [{'id': line}, {'qty': '1'}]}):                # a table without the option
        with pytest.raises(ValidationError, match='so it is locked'):
            with app.business.context(ADMIN) as context:
                context.update(Transfer, sent, children=children)
    assert arrivals(app, sent)[0] == [('1.00', '')]


def test_a_request_cannot_append_to_a_released_record(app, sent):
    status, body, _ = patch(signed(app), f'/api/transfer/{sent}', {'children': {'arrivals': {'create': [{'qty': '3'}]}}})
    assert status == 422 and 'arrivals' in body['fields'], body
    assert arrivals(app, sent)[0] == [('1.00', '')]


def test_restore_and_unsaved_routes_keep_their_404_and_405(tmp_path):
    c = signed(start(tmp_path / 'routes.sqlite3', Contract, Delivery))
    status, body, _ = c('POST', '/api/contract', {'code': 'C-9'})
    assert status == 201, body
    url = f"/api/contract/{body['id']}"
    move(c, url, 'sign')
    for method, path in (('GET', url + '/restore'), ('POST', url + '/restore/extra')):
        status, body, _ = c(method, path, {} if method == 'POST' else None)
        assert (status, body.get('error')) == (405, 'Method not allowed'), (method, path, body)
    assert c('GET', '/api/contract/0/versions')[0] == 404
    assert c('GET', '/api/_unsaved/contract/not-an-id')[:2] == (404, {'error': 'Route not found'})
