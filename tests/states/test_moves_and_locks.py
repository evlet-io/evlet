"""Moves between states, state locks and model actions with inputs and availability, through HTTP and Context."""

import pytest

from evlet import (Boolean, Child, Currency, Date, Decimal, Integer, Link, Model, Prompt, Registry, Rule, State, Table, Text,
                   ValidationError, action, state, validate)
from evlet.auth import AccessError, User
from evlet.calc import F
from finite_fixtures import FiniteMeta
from support_states import ADMIN, ALL, Counting, counted, etag, move, patch, schema_model, signed, start, template

Step, Move = State.Step, State.Move
HIDDEN = {**ALL, 'editor': Rule(('read', 'create', 'update'), read_fields=('customer', 'title', 'remarks', 'approved', 'total',
                                                                           'reference', 'docstate')),
          'viewer': Rule(('read',), read_fields=('title', 'docstate', 'total'))}
LOCKED = 'This record is issued, so it is locked'


class Customer(Model):
    permissions = ALL
    title = Text(default='')
    limit = Currency(default=0)


class Part(Child):
    code = Text(default='')


class InvoiceLine(Child):
    qty = Decimal(default=1)
    rate = Currency(default=0)
    amount = Currency(compute=F('qty') * F('rate'))
    note = Text(default='', versioned=False)
    parts = Table(Part)


class Invoice(Model):
    Meta = FiniteMeta
    permissions = HIDDEN
    customer = Link(Customer)
    title = Text(default='')
    remarks = Text(default='', versioned=False)
    approved = Boolean(default=False)
    secret = Currency(default=0)
    lines = Table(InvoiceLine)
    total = Currency(compute=lines.sum('amount'))
    reference = Text(default='', locked_when=F('docstate') != 'draft')
    docstate = State(
        Step('draft'), Step('issued', lock=True), Step('paid', lock=True, final=True), Step('void', lock=True, final=True),
        rules=(
            Move('draft', 'issued', 'Issue', key='issued', when=(F('total') > 0) & (F('customer.limit') >= 0) & (F('secret') < 1000)),
            Move('issued', 'paid', 'Mark paid', key='paid', by=('admin',), when=F('approved')),
            Move(('draft', 'issued'), 'void', 'Void', key='void', by=('admin',)),
        ))

    @state('issued')
    def on_issue(self):
        if self.title == 'fail':
            raise ValidationError({'title': 'Run failed'})
        self.reference = 'INV-' + str(self.id)
        self.remarks = 'issued'

    @state('paid')
    def on_paid(self):
        # Runs on a locked record: it may change `title`, but `reference` keeps its locked_when.
        self.title = 'Paid'
        if self.remarks == 'rewrite':
            self.reference = 'CHANGED'

    @action('Record payment', inputs={'amount': Currency(required=True, minimum='0.01'), 'paid_on': Date(required=True), 'memo': Text()},
            available_when=F('docstate') == 'issued')
    def record_payment(self, amount, paid_on, memo=None):
        self.title = f'paid {amount} on {paid_on.isoformat()}' + (f' ({memo})' if memo else '')
        return {'amount': str(amount)}

    @action('Change reference', inputs={'value': Text(required=True)})
    def change_reference(self, value):
        self.reference = value

    @action('Hidden check', available_when=F('secret') < 10)
    def hidden_check(self):
        self.remarks = 'checked'

    @action('Rename')
    def rename(self):
        return Rename


class Rename(Prompt):
    new_name = Text(required=True)

    def submit(self):
        self.source.title = self.new_name
        self.source.save()
        return {'renamed': True}


class Ticket(Model):
    """A root without calculations or permissions."""
    title = Text(default='')
    docstate = State(Step('open'), Step('closed', lock=True), rules=(
        Move('open', 'closed', 'Close', key='closed'), Move('closed', 'open', 'Reopen', key='open', when=F('title') != '')))

    @action
    def force(self):
        self.title = self.title + ' (forced)'

    @action
    def close(self):
        # A session may not change the State outside maintenance(): this fails as an internal error.
        self.context.session.update(Ticket, self.id, docstate='closed')


class Product(Model):
    permissions = ALL
    price = Currency(default=0)


class PricedLine(Child):
    product = Link(Product)
    price = Currency(compute=F('product.price'))
    note = Text(default='', versioned=False)


class Priced(Model):
    Meta = FiniteMeta
    permissions = ALL
    product = Link(Product)
    price = Currency(compute=F('product.price'))
    remarks = Text(default='', versioned=False)
    lines = Table(PricedLine)
    docstate = State(Step('draft'), Step('issued', lock=True), Step('paid', lock=True),
                     rules=(Move('draft', 'issued', 'Issue', key='issued'), Move('issued', 'paid', 'Pay', key='paid')))


class Plain(Model):
    title = Text(default='')


class Folder(Model):
    title = Text(default='')
    docstate = State(Step('open'), Step('closed', lock=True),
                     rules=(Move('open', 'closed', 'Close', key='closed'), Move('closed', 'open', 'Open', key='open')))


TITLE_ONLY = {**ALL, 'editor': Rule(('read', 'create', 'update', 'delete'), read_fields=('title',), write_fields=('title',))}


class Blind(Model):
    """The editor cannot read the State."""
    permissions = TITLE_ONLY
    title = Text(default='')
    docstate = State(Step('a'), Step('b', lock=True), Step('c', lock=True, final=True),
                     rules=(Move('a', 'b', 'B', key='b', when=F('title') != 'stop'), Move('b', 'c', 'C', key='c', by=('admin',))))

    @action('Touch')
    def touch(self):
        self.title = 'touched'


class Sheet(Model):
    """Guards on a root with legacy string calculations."""
    title = Text(default='')
    qty = Integer(default=1)
    double = Integer(compute='qty * 2')
    docstate = State(Step('open'), Step('closed', lock=True), rules=(Move('open', 'closed', 'Close', key='closed', when=F('double') > 2),))

    @action('Bump', available_when=F('docstate') == 'open')
    def bump(self):
        self.qty = (self.qty or 0) + 1


class Crashing(Model):
    title = Text(default='')
    docstate = State(Step('a'), Step('b'), rules=(Move('a', 'b', 'Go', key='b'),))

    @state('b')
    def explode(self):
        self.title = 'half done'
        raise RuntimeError('secret internal detail')


class Account(Model):
    permissions = ALL
    title = Text(default='')
    limit = Currency(default=0)


class KeptLine(Child):
    qty = Decimal(default=1)
    note = Text(default='', versioned=False)


class Kept(Model):
    Meta = FiniteMeta
    permissions = ALL
    account = Link(Account)
    limit = Currency(compute=F('account.limit'))
    remarks = Text(default='', versioned=False, required_when=F('limit') > 50)
    memo = Text(default='', versioned=False, applies_when=F('limit') <= 50)
    lines = Table(KeptLine)
    docstate = State(Step('draft'), Step('issued', lock=True), rules=(Move('draft', 'issued', 'Issue', key='issued'),))


class KeptLegacy(Model):
    permissions = ALL
    account = Link(Account)
    account_name = Text(fetch='account.title', read_only=True)
    remarks = Text(default='', versioned=False, required_if='account_name == "Big"')
    note = Text(default='', versioned=False)
    docstate = State(Step('draft'), Step('issued', lock=True), rules=(Move('draft', 'issued', 'Issue', key='issued'),))


class Request(Model):
    permissions = ALL
    protected = Text(default='unchanged', read_only=True)
    note = Text(default='')

    @action(inputs={'value': Text(default='server-only', read_only=True), 'enabled': Boolean(default=False, read_only=True),
                    'note': Text(required=True)})
    def apply(self, value, enabled, note):
        self.protected = value
        self.note = note
        return {'enabled': enabled}


MODELS = (Customer, Invoice, Ticket, Product, Priced, Plain, Folder, Blind, Sheet, Crashing, Account, Kept, KeptLegacy, Request)


def seed(app):
    return signed(app)('POST', '/api/customer', {'title': 'Acme', 'limit': '50'})[1]['id']


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, *MODELS, users=('editor', 'viewer'), seed=seed, attachments=(Plain, Folder, Invoice))


@pytest.fixture
def app(built, tmp_path):
    with built.open(tmp_path) as app:
        app.customer = built.data
        yield app


def new_invoice(c, customer=None, **values):
    body = {'title': 'Invoice', 'customer': customer, 'children': {'lines': [
        {'_key': 'a', 'qty': '2', 'rate': '5', 'children': {'parts': [{'_key': 'p', 'code': 'X'}]}}]}, **values}
    status, record, _ = c('POST', '/api/invoice', body)
    assert status == 201, record
    return record, f"/api/invoice/{record['id']}"


def new(c, name, body=None):
    status, record, _ = c('POST', f'/api/{name}', body or {})
    assert status == 201, record
    return f"/api/{name}/{record['id']}"


def rename(c, url, new_name):
    """Open Rename on the invoice and submit it through its ticket."""
    status, body, _ = c('POST', f'{url}/actions/rename', {}, headers=etag(c, url))
    assert status == 200, body
    return c('POST', f"/api/_prompts/{body['_outcome']['prompt']['ticket']}/submit", {'values': {'new_name': new_name}})


def test_ordinary_writes_cannot_set_the_state(app):
    c = signed(app)
    record, url = new_invoice(c, app.customer)
    assert record['docstate'] == 'draft' and new_invoice(c, app.customer, docstate='draft')[0]['docstate'] == 'draft'
    status, body, _ = c('POST', '/api/invoice', {'docstate': 'issued'})
    assert status == 422 and body['fields'] == {'docstate': 'A new record starts as draft; use its rules to change it'}
    status, body, _ = patch(c, url, {'docstate': 'issued'})
    assert status == 422 and body['fields'] == {'docstate': 'This changes only through its rules'}
    # Sending the saved value back is not a change.
    assert patch(c, url, {'docstate': 'draft', 'title': 'Renamed'})[1]['title'] == 'Renamed'
    with app.business.context(ADMIN) as context, pytest.raises(ValidationError):
        context.update(Invoice, record['id'], docstate='void')


def test_sessions_change_a_state_only_inside_maintenance(app):
    with app.database.transaction() as tx:
        ticket = tx.create(Ticket, title='t')
        assert tx.create(Ticket, title='u', docstate='open').docstate == 'open'
        with pytest.raises(ValueError, match='changes only through its moves'):
            tx.create(Ticket, docstate='closed')
        with pytest.raises(ValueError, match='changes only through its moves'):
            tx.update(Ticket, ticket.id, docstate='closed')
        assert tx.update(Ticket, ticket.id, title='v', docstate='open').title == 'v'
        with tx.maintenance():
            assert tx.update(Ticket, ticket.id, docstate='closed').docstate == 'closed'
    # The same refusal inside an action is an internal error, and nothing changes.
    c = signed(app)
    url = new(c, 'ticket')
    assert c('POST', url + '/actions/close', {}, headers=etag(c, url))[:2] == (500, {'error': 'Internal server error'})
    assert c('GET', url)[1]['docstate'] == 'open'


def test_moves_check_the_state_role_guard_and_revision(app):
    c = signed(app)
    viewer, editor = signed(app, 'viewer'), signed(app, 'editor')
    record, url = new_invoice(c, app.customer)
    assert c('POST', url + '/moves/issued', {})[0] == 428
    assert c('POST', url + '/moves/issued', {}, headers={b'if-match': b'"stale"'})[0] == 409
    assert move(c, url, 'unknown')[0] == 404
    assert move(c, url, 'paid')[1] == {'error': 'This record cannot move from draft to paid'}
    assert move(c, url, 'issued', {'docstate': 'issued'})[0] == 422
    # Guard pending (no customer), false (no total), then a role that the move does not list.
    _, pending = new_invoice(c)
    status, body, _ = move(c, pending, 'issued')
    assert status == 409 and body['error'] == 'Issue is not available: the condition for this move needs values that are not filled in yet'
    _, empty = new_invoice(c, app.customer, children={'lines': []})
    assert move(c, empty, 'issued')[1]['error'] == 'Issue is not available: the condition for this move is not met'
    assert move(viewer, url, 'issued')[0] == 403
    assert move(editor, url, 'void')[1] == {'error': 'Your role cannot use Void'}
    # The editor issues: the hook sets fields in the same transaction and the ETag changes.
    before = etag(c, url)[b'if-match']
    status, issued, headers = move(editor, url, 'issued')
    assert status == 200, issued
    assert (issued['docstate'], issued['reference'], issued['remarks']) == ('issued', f"INV-{record['id']}", 'issued')
    assert headers[b'etag'] != before and headers[b'etag'] == editor('GET', url)[2][b'etag']
    refused = 'Your role cannot use this move'
    assert issued['_moves'] == [{'key': 'paid', 'to': 'paid', 'label': 'Mark paid', 'allowed': False, 'reason': refused},
                                {'key': 'void', 'to': 'void', 'label': 'Void', 'allowed': False, 'reason': refused}]
    assert issued['_locked'] is True
    assert move(c, url, 'paid')[1]['error'] == 'Mark paid is not available: the condition for this move is not met'
    # The enter hook of paid tries to rewrite the locked_when reference: the move is refused.
    with app.business.context(ADMIN) as context:
        context.update(Invoice, record['id'], remarks='rewrite')
    with app.database.transaction() as tx, tx.maintenance():
        tx.update(Invoice, record['id'], approved=True)
    status, body, _ = move(c, url, 'paid')
    assert status == 422 and body['fields'] == {'reference': 'This field is locked and cannot be changed now'}
    assert c('GET', url)[1]['docstate'] == 'issued'
    with app.business.context(ADMIN) as context:
        context.update(Invoice, record['id'], remarks='approved')
    paid = move(c, url, 'paid')[1]
    assert (paid['docstate'], paid['title'], paid['reference']) == ('paid', 'Paid', f"INV-{record['id']}")
    assert move(c, url, 'void')[1] == {'error': 'This record is paid, which is final; it has no moves'}
    assert c('GET', url)[1]['_moves'] == []


def test_a_failing_or_crashing_hook_rolls_the_move_back(app):
    c = signed(app)
    _, url = new_invoice(c, app.customer, title='fail')
    status, body, _ = move(c, url, 'issued')
    assert status == 422 and body['fields'] == {'title': 'Run failed'}
    after = c('GET', url)[1]
    assert (after['docstate'], after['reference'], after['remarks']) == ('draft', '', '')
    # An exception is an internal error that does not leak its message.
    url = new(c, 'crashing')
    assert move(c, url, 'b')[:2] == (500, {'error': 'Internal server error'})
    assert (c('GET', url)[1]['docstate'], c('GET', url)[1]['title']) == ('a', '')


def test_python_moves_use_the_same_checks(app):
    record, _ = new_invoice(signed(app), app.customer)
    with app.business.context(User(0, 'viewer', 'viewer')) as context, pytest.raises(AccessError):
        context.move(Invoice, record['id'], 'issued')
    with pytest.raises(AccessError, match='cannot move from draft to paid'):
        with app.business.context(ADMIN) as context:
            context.move(Invoice, record['id'], 'paid')
    with app.business.context(ADMIN) as context:
        assert context.move(Invoice, record['id'], 'issued')['docstate'] == 'issued'
        assert context.get(Invoice, record['id']).docstate == 'issued'


def test_validate_sees_before_and_is_new_on_a_move(tmp_path):
    changes = []

    class Watched(Model):
        docstate = State(Step('open'), Step('done'), rules=(Move('open', 'done', 'Finish', key='done'),))

        @validate
        def seen(self):
            changes.append((self.is_new, self.before.docstate if self.before else None, self.docstate))
    app = start(tmp_path / 'watched.sqlite3', Watched)
    with app.business.context(ADMIN) as context:
        context.move(Watched, context.create(Watched)['id'], 'done')
    assert changes == [(True, None, 'open'), (False, 'open', 'done')]
    app.database.close()


def test_locked_records_refuse_ordinary_writes_at_every_depth(app):
    c = signed(app)
    record, url = new_invoice(c, app.customer)
    line = record['children']['lines'][0]
    part = line['children']['parts'][0]['id']
    line = line['id']
    move(c, url, 'issued')
    cases = [
        ({'title': 'Changed'}, {'title': LOCKED}),
        ({'children': {'lines': {'create': [{'qty': '1'}]}}}, {'lines': LOCKED}),
        ({'children': {'lines': {'delete': [line]}}}, {'lines': LOCKED}),
        ({'children': {'lines': {'update': [{'id': line, 'qty': '9'}]}}}, {f'lines.{line}.qty': LOCKED}),
        ({'children': {'lines': {'update': [{'id': line, 'children': {'parts': {'update': [{'id': part, 'code': 'Y'}]}}}]}}},
         {f'lines.{line}.parts.{part}.code': LOCKED}),
        ({'children': {'lines': {'update': [{'id': line, 'children': {'parts': {'create': [{'code': 'Z'}]}}}]}}}, {f'lines.{line}.parts': LOCKED}),
    ]
    for body, fields in cases:
        assert patch(c, url, body)[1]['fields'] == fields
    # Unversioned fields still change, on the record and on its rows.
    status, saved, _ = patch(c, url, {'remarks': 'Paid by transfer', 'children': {'lines': {'update': [{'id': line, 'note': 'ok'}]}}})
    assert status == 200 and saved['remarks'] == 'Paid by transfer' and saved['children']['lines'][0]['note'] == 'ok'
    assert c('DELETE', url, headers=etag(c, url))[1] == {'error': 'This record is issued, so it is locked and cannot be deleted'}
    with app.business.context(ADMIN) as context:
        with pytest.raises(ValidationError):
            context.update(Invoice, record['id'], title='Python')
        with pytest.raises(AccessError):
            context.delete(Invoice, record['id'])
    status, body, _ = rename(c, url, 'Prompt')
    assert status == 422 and body['fields'] == {'title': LOCKED}
    assert c('GET', url)[1]['title'] == 'Invoice'


def test_draft_records_stay_editable_and_deletable(app):
    c = signed(app)
    _, url = new_invoice(c, app.customer)
    assert rename(c, url, 'Prompt')[0] == 200 and c('GET', url)[1]['title'] == 'Prompt'
    assert c('DELETE', url, headers=etag(c, url))[0] == 204


def test_actions_validate_inputs_and_availability(app):
    c = signed(app)
    record, url = new_invoice(c, app.customer)
    action_url = url + '/actions/record_payment'
    pay = {'amount': '12.50', 'paid_on': '2026-11-01'}

    def run(body, path=action_url):
        return c('POST', path, body, headers=etag(c, url))
    assert run(pay)[1] == {'error': 'Record payment is not available: the condition for this action is not met'}
    move(c, url, 'issued')
    assert run({'paid_on': '2026-11-01'})[1]['fields'] == {'amount': 'This field is required'}
    status, body, _ = run({'amount': 'twelve', 'paid_on': '1 Nov'})
    assert status == 422 and set(body['fields']) == {'amount', 'paid_on'}
    assert run({**pay, 'amount': '0'})[0] == 422
    assert run({**pay, 'extra': 1})[1]['fields'] == {'extra': 'Unknown input'}
    # An action changes a locked record; locked_when still applies to what it writes.
    status, paid, _ = run({**pay, 'memo': 'bank'})
    assert status == 200 and paid['title'] == 'paid 12.50 on 2026-11-01 (bank)' and paid['_outcome'] == {'amount': '12.50'}
    status, body, _ = run({'value': 'NEW'}, url + '/actions/change_reference')
    assert status == 422 and body['fields'] == {'reference': 'This field is locked and cannot be changed now'}
    with app.business.context(ADMIN) as context:
        assert context.action(Invoice, record['id'], 'record_payment', amount='3', paid_on='2026-11-02')['title'] == 'paid 3.00 on 2026-11-02'
        with pytest.raises(ValidationError):
            context.action(Invoice, record['id'], 'record_payment', amount='3')
    _, draft = new_invoice(c, app.customer)
    assert c('POST', draft + '/actions/change_reference', {'value': 'NEW'}, headers=etag(c, draft))[1]['reference'] == 'NEW'


@pytest.mark.parametrize('role', ['admin', 'editor'])
def test_read_only_action_inputs_are_server_owned(app, role):
    c = signed(app, role)
    url = new(c, 'request')
    for name, value in [('value', 'tampered'), ('value', 'server-only'), ('value', None), ('enabled', False)]:
        status, error, _ = c('POST', url + '/actions/apply', {name: value, 'note': 'must not commit'}, headers=etag(c, url))
        assert status == 422 and name in error['fields']
        detail = c('GET', url)[1]
        assert detail['protected'] == 'unchanged' and detail['note'] == ''
    status, detail, _ = c('POST', url + '/actions/apply', {'note': 'saved'}, headers=etag(c, url))
    assert status == 200 and (detail['protected'], detail['note'], detail['_outcome']) == ('server-only', 'saved', {'enabled': False})
    # Trusted application code supplies server-owned inputs and changes protected fields.
    with app.business.context(ADMIN) as context:
        saved = context.action(Request, url.rsplit('/', 1)[1], 'apply', value='backend', enabled=True, note='trusted')
        assert saved['protected'] == 'backend' and saved['_outcome'] == {'enabled': True}


def test_details_show_moves_and_actions_per_role_without_leaks(app):
    c, editor, viewer = signed(app), signed(app, 'editor'), signed(app, 'viewer')
    record, url = new_invoice(c)
    admin_view = c('GET', url)[1]
    assert admin_view['_locked'] is False
    assert admin_view['_moves'] == [
        {'key': 'issued', 'to': 'issued', 'label': 'Issue', 'allowed': False,
         'reason': 'The condition for this move needs values that are not filled in yet'},
        {'key': 'void', 'to': 'void', 'label': 'Void', 'allowed': True}]
    actions = {item['name']: item for item in admin_view['_actions']}
    assert actions['record_payment'] == {'name': 'record_payment', 'label': 'Record payment', 'allowed': False,
                                         'reason': 'The condition for this action is not met'}
    assert {name: item['allowed'] for name, item in actions.items()} == {
        'record_payment': False, 'change_reference': True, 'hidden_check': True, 'rename': True}
    # The editor cannot read `secret`, which the Issue guard and Hidden check read: the reasons are generic.
    editor_view = editor('GET', url)[1]
    assert 'secret' not in editor_view
    assert editor_view['_moves'] == [
        {'key': 'issued', 'to': 'issued', 'label': 'Issue', 'allowed': False, 'reason': 'This move is not available now'},
        {'key': 'void', 'to': 'void', 'label': 'Void', 'allowed': False, 'reason': 'Your role cannot use this move'}]
    assert {item['name']: item for item in editor_view['_actions']}['hidden_check'] == {
        'name': 'hidden_check', 'label': 'Hidden check', 'allowed': True}
    with app.database.transaction() as tx, tx.maintenance():
        tx.update(Invoice, record['id'], secret=50)
    hidden = {item['name']: item for item in editor('GET', url)[1]['_actions']}['hidden_check']
    assert hidden['reason'] == 'This action is not available now'
    assert editor('POST', url + '/actions/hidden_check', {}, headers=etag(editor, url))[1] == {
        'error': 'Hidden check is not available: this action is not available now'}
    viewer_view = viewer('GET', url)[1]
    assert [item['reason'] for item in viewer_view['_moves']] == ['Your role cannot use this move'] * 2
    assert viewer_view['_actions'] == []
    # The ETag does not depend on the availability keys.
    assert c('GET', url)[2][b'etag'] == c('GET', url)[2][b'etag']


def test_schema_describes_states_and_actions_per_role(app):
    admin = schema_model(signed(app), 'invoice')
    state_schema = admin['state']
    assert (state_schema['field'], state_schema['default'], state_schema['show']) == ('docstate', 'draft', 'badge')
    assert state_schema['steps'] == [
        {'key': key, 'label': key.title(), 'color': None, 'lock': key != 'draft', 'release': False, 'final': key in ('paid', 'void')}
        for key in ('draft', 'issued', 'paid', 'void')]
    issue = state_schema['rules'][0]
    assert (issue['key'], issue['from'], issue['to'], issue['label'], issue['by'], issue['guarded']) == (
        'issued', ['draft'], 'issued', 'Issue', ['admin', 'editor'], True)
    assert issue['when']['$expr'] == 'and' and state_schema['rules'][2]['when'] is None and state_schema['rules'][2]['guarded'] is False
    fields = {field['name']: field for field in admin['fields']}
    assert fields['docstate']['read_only'] and fields['docstate']['state'] and fields['docstate']['choices'] == ['draft', 'issued', 'paid', 'void']
    assert fields['remarks']['versioned'] is False
    actions = {item['name']: item for item in admin['actions']}
    payment = actions['record_payment']
    assert [field['name'] for field in payment['inputs']] == ['amount', 'paid_on', 'memo']
    assert payment['inputs'][0]['type'] == 'currency' and payment['inputs'][0]['required'] is True
    assert payment['arguments'] == [{'name': 'amount', 'type': 'str', 'required': True}, {'name': 'paid_on', 'type': 'str', 'required': True},
                                    {'name': 'memo', 'type': 'str', 'required': False}]
    assert payment['available_when'] == {'$expr': 'eq', 'args': [{'$expr': 'ref', 'scope': 'self', 'field': 'docstate'},
                                                                 {'$expr': 'literal', 'type': 'text', 'value': 'issued'}]}
    assert payment['roles'] == ['admin', 'editor'] and actions['hidden_check']['available_when'] is not None
    # Conditions over fields a role cannot read are left out.
    restricted = schema_model(signed(app, 'editor'), 'invoice')
    assert restricted['state']['rules'][0]['when'] is None and restricted['state']['rules'][0]['guarded'] is True
    assert {item['name']: item for item in restricted['actions']}['hidden_check']['available_when'] is None
    viewer = schema_model(signed(app, 'viewer'), 'invoice')
    assert viewer['actions'] == [] and viewer['state']['rules'][1]['when'] is None


def test_states_and_actions_work_on_roots_without_calculations(app):
    assert Ticket not in app.registry.plans and Ticket in app.registry.guard_plans
    c = signed(app)
    url = new(c, 'ticket', {'title': ''})
    assert move(c, url, 'closed')[1]['docstate'] == 'closed'
    assert patch(c, url, {'title': 'x'})[0] == 422
    assert move(c, url, 'open')[0] == 409
    # An action is declared, checked code: it may change a locked record.
    status, forced, _ = c('POST', url + '/actions/force', {}, headers=etag(c, url))
    assert status == 200 and forced['title'] == ' (forced)'
    assert move(c, url, 'open')[1]['docstate'] == 'open'
    schema = schema_model(c, 'ticket')
    assert [(item['name'], item['label']) for item in schema['actions']] == [('close', 'Close'), ('force', 'Force')]
    assert schema['state']['rules'][1]['guarded'] is True


def test_guards_work_on_roots_with_legacy_string_calculations(app):
    assert Sheet not in app.registry.plans and Sheet in app.registry.guard_plans
    c = signed(app)
    url = new(c, 'sheet')
    assert move(c, url, 'closed')[1]['error'] == 'Close is not available: the condition for this move is not met'
    assert c('POST', url + '/actions/bump', {}, headers=etag(c, url))[1]['double'] == 4
    closed = move(c, url, 'closed')[1]
    assert closed['docstate'] == 'closed' and closed['_actions'][0]['allowed'] is False
    assert patch(c, url, {'qty': 5})[0] == 422


def test_locked_records_keep_saved_results_on_ordinary_writes(app):
    c = signed(app)
    product = c('POST', '/api/product', {'price': '10'})[1]['id']
    record = c('POST', '/api/priced', {'product': product, 'children': {'lines': [{'_key': 'a', 'product': product}]}})[1]
    url, line = f"/api/priced/{record['id']}", record['children']['lines'][0]['id']
    assert move(c, url, 'issued')[0] == 200
    patch(c, f'/api/product/{product}', {'price': '99'})
    # Editing the remarks and a line note keeps the prices the record was issued with, at every depth.
    saved = patch(c, url, {'remarks': 'Called', 'children': {'lines': {'update': [{'id': line, 'note': 'ok'}]}}})[1]
    assert (saved['remarks'], saved['price'], saved['children']['lines'][0]['price']) == ('Called', '10.00', '10.00')
    assert saved['children']['lines'][0]['note'] == 'ok' and c('GET', url)[1]['price'] == '10.00'
    plan = app.business.registry.plan_for(Priced)
    status, body, _ = patch(c, url, {'remarks': 'Again', '_calculation': {'model_schema_hash': plan['model_schema_hash'], 'recalculate': True}})
    assert status == 409 and 'cannot be recalculated' in body['error']
    # A move settles normally, so it takes the current price.
    paid = move(c, url, 'paid')[1]
    assert (paid['docstate'], paid['price'], paid['children']['lines'][0]['price']) == ('paid', '99.00', '99.00')


def test_rules_on_locked_records_read_the_saved_results(app):
    c = signed(app)
    account = c('POST', '/api/account', {'title': 'Small', 'limit': '10'})[1]['id']
    record = c('POST', '/api/kept', {'account': account, 'memo': 'm', 'children': {'lines': [{'_key': 'a'}]}})[1]
    url, line = f"/api/kept/{record['id']}", record['children']['lines'][0]['id']
    legacy = new(c, 'keptlegacy', {'account': account})
    for path in (url, legacy):
        assert move(c, path, 'issued')[0] == 200
    patch(c, f'/api/account/{account}', {'title': 'Big', 'limit': '99'})
    # The record keeps limit 10.00, so remarks is not required and memo still applies and keeps its value.
    status, body, _ = patch(c, url, {'children': {'lines': {'update': [{'id': line, 'note': 'n'}]}}})
    assert status == 200 and (body['limit'], body['memo'], body['children']['lines'][0]['note']) == ('10.00', 'm', 'n'), body
    status, body, _ = patch(c, legacy, {'note': 'n'})
    assert status == 200 and (body['account_name'], body['note']) == ('Small', 'n'), body


def test_attachments_on_document_models_and_locked_records(app):
    c = signed(app)
    upload = {'name': 'a.txt', 'content': 'YQ=='}
    for name in ('plain', 'folder', 'invoice'):
        url = new(c, name)
        status, added, _ = c('POST', f'{url}/attachments', upload)
        assert status == 201, (name, added)
        assert c('GET', f'{url}/attachments')[1]['items'][0]['name'] == 'a.txt'
    url = new(c, 'folder')
    first = c('POST', url + '/attachments', upload)[1]['id']
    assert move(c, url, 'closed')[0] == 200
    locked = {'error': 'This record is closed, so it is locked, so its attachments cannot change'}
    assert c('POST', url + '/attachments', upload)[1] == locked and c('DELETE', url + f'/attachments/{first}')[1] == locked
    assert c('GET', url + f'/attachments/{first}')[0] == 200
    assert move(c, url, 'open')[0] == 200
    assert c('DELETE', url + f'/attachments/{first}')[0] == 204
    # A viewer still cannot upload, as on plain models.
    assert signed(app, 'viewer')('POST', url + '/attachments', upload)[0] == 403


def test_roles_that_cannot_read_the_state_get_one_answer_for_every_refused_move(app):
    c, editor = signed(app), signed(app, 'editor')
    url = new(c, 'blind', {'title': 'stop'})
    generic = (409, {'error': 'This record has no such move now'})
    view = editor('GET', url)[1]
    assert 'docstate' not in view and '_moves' not in view and '_locked' not in view
    assert view['_actions'] == [{'name': 'touch', 'label': 'Touch', 'allowed': True}]
    # An unknown state, no such move from here and a guard that is not met all look the same.
    for key in ('zzz', 'c', 'b'):
        assert move(editor, url, key)[:2] == generic
    assert move(c, url, 'c')[1] == {'error': 'This record cannot move from a to c'}
    patch(editor, url, {'title': 'go'})
    assert move(editor, url, 'b')[0] == 200
    # A move this role may not use looks the same as one that does not exist.
    for key in ('c', 'zzz', 'a'):
        assert move(editor, url, key)[:2] == generic
    # Lock messages leave the state out for them too.
    assert patch(editor, url, {'title': 'x'})[1]['fields'] == {'title': 'This record is locked'}
    assert editor('DELETE', url, headers=etag(editor, url))[1] == {'error': 'This record is locked and cannot be deleted'}
    assert patch(c, url, {'title': 'x'})[1]['fields'] == {'title': 'This record is b, so it is locked'}
    # Roles that can read the State keep the detailed messages.
    assert move(c, url, 'zzz')[:2] == (404, {'error': 'Move not found'})
    assert move(c, url, 'b')[:2] == (409, {'error': 'This record cannot move from b to b'})
    assert move(c, url, 'c')[0] == 200 and move(c, url, 'a')[:2] == (404, {'error': 'Move not found'})


# Reading a stated document

class BigLine(Child):
    qty = Decimal(default=1)
    rate = Currency(default=0)
    amount = Currency(compute=F('qty') * F('rate'))


class BigPlain(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='')
    lines = Table(BigLine, max_rows=1000)
    total = Currency(compute=lines.sum('amount'))


class BigStated(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='')
    lines = Table(BigLine, max_rows=1000)
    total = Currency(compute=lines.sum('amount'))
    docstate = State(Step('draft'), Step('issued', lock=True), rules=(Move('draft', 'issued', 'Issue', key='issued', when=F('total') > 0),))

    @action('Note', available_when=F('total') > 0)
    def note(self):
        self.title = 'noted'


class BigRowGuard(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='')
    lines = Table(BigLine, max_rows=1000)
    total = Currency(compute=lines.sum('amount'))
    shown = Currency(compute=lines.sum('amount'), stored=False)
    docstate = State(Step('draft'), Step('issued', lock=True), rules=(Move('draft', 'issued', 'Issue', key='issued', when=F('shown') > 0),))

    @action('Note', available_when=F('shown') > 0)
    def note(self):
        self.title = 'noted'


def test_reading_a_stated_document_costs_a_bounded_number_of_statements(tmp_path):
    app = start(tmp_path / 'big.sqlite3', BigPlain, BigStated, BigRowGuard, database=Counting)
    c = signed(app)
    rows = [{'_key': f'l{index}', 'qty': '1', 'rate': '2.50'} for index in range(200)]
    counts = {}
    for name in ('bigplain', 'bigstated', 'bigrowguard'):
        record = c('POST', f'/api/{name}', {'children': {'lines': rows}})[1]
        (status, body, _), counts[name] = counted(c, 'GET', f"/api/{name}/{record['id']}")
        assert status == 200
        if name != 'bigplain':
            assert body['_moves'] == [{'key': 'issued', 'to': 'issued', 'label': 'Issue', 'allowed': True}]
            assert body['_actions'][0]['allowed'] is True and body['_activity'] == {'count': 1, 'open_follow_ups': 0}
    # One statement for the guards over saved values (reusing the rows the detail loaded), one for the
    # activity summary, which a model with a State keeps by default.
    assert counts['bigstated'] <= counts['bigplain'] + 2 and counts['bigrowguard'] <= counts['bigplain'] + 2, counts
    app.database.close()


# A formula changed by a deploy

def versioned_model(factor):
    class Versioned(Model):
        Meta = FiniteMeta
        permissions = ALL
        qty = Decimal(default=1)
        double = Decimal(compute=F('qty') * factor)
        remarks = Text(default='', versioned=False)
        docstate = State(Step('draft'), Step('issued', lock=True),
                         rules=(Move('draft', 'issued', 'Issue', key='issued'), Move('issued', 'draft', 'Reopen', key='draft')))
    return Versioned


def test_locked_records_saved_under_an_older_formula_stay_editable(tmp_path):
    from evlet import Database

    from support_states import build
    path = tmp_path / 'versions.sqlite3'
    app = start(path, versioned_model(2))
    c = signed(app)
    url = new(c, 'versioned', {'qty': '2'})
    assert move(c, url, 'issued')[0] == 200
    app.database.close()
    newer = versioned_model(3)
    app = build(Database(path, Registry(newer)))
    c = signed(app)
    version = "SELECT plan_hash FROM evlet_calculation_versions WHERE resource='versioned'"
    with app.database.transaction() as tx:
        recorded = tx.connection.execute(version).fetchone()[0]
    status, body, _ = patch(c, url, {'remarks': 'still editable'})
    assert status == 200 and (body['remarks'], body['double']) == ('still editable', '4.0000'), body
    with app.database.transaction() as tx:
        assert tx.connection.execute(version).fetchone()[0] == recorded
    # A move recalculates, so it needs the active formula version.
    status, body, _ = move(c, url, 'draft')
    assert status == 409 and 'SCHEMA_VERSION_MISMATCH' in body['error']
    plan = app.business.registry.plan_for(newer)
    status, body, _ = move(c, url, 'draft', {'_calculation': {'model_schema_hash': plan['model_schema_hash'], 'recalculate': True}})
    assert status == 200 and (body['docstate'], body['double']) == ('draft', '6.0000'), body
    app.database.close()
