"""Field rules on real SQLite: initial= suggestions, applies_when, required_when and locked_when, over HTTP and in sessions."""

import pytest

from evlet import (Application, Boolean, Child, Currency, Database, Decimal, Duration, Integer, Link, LocalAuth, Model,
                   Percent, Registry, Rule, Select, Table, Tags, Text, Time, AnyLink, User, ValidationError, action)
from evlet.calc import CalcError, Document, F, when
from finite_fixtures import FiniteMeta
from support import client
from support_core import ALL, ORIGINS, patch, schema_of

ADMIN = User(1, 'admin', 'admin')
LOCKED = 'This field is locked and cannot be changed now'


def no_bad(value):
    if value == 'bad':
        raise ValueError('Not allowed')


class Client(Model):
    permissions = {**ALL, 'editor': Rule(('read',), read_fields=('title', 'rate', 'credit_days')),
                   'viewer': Rule(('read',), read_fields=('title',))}
    title = Text(required=True)
    rate = Currency(default=0)
    credit_days = Integer(default=30)
    secret_limit = Currency(default=0)


class Product(Model):
    permissions = ALL
    title = Text(default='')
    price = Currency(default=0)


class DealLine(Child):
    product = Link(Product)
    qty = Decimal(default=1)
    rate = Currency(initial=F('product.price'))
    amount = Currency(compute=F('qty') * F('rate'))


class Deal(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='Deal')
    client = Link(Client)
    stage = Select(('open', 'won', 'lost'), default='open')
    terms = Integer(initial=F('client.credit_days'))
    discount = Currency(initial=F('client.rate'), locked_when=F('stage') == 'won')
    reason = Text(applies_when=F('stage') == 'lost', required_when=F('stage') == 'lost', validator=no_bad)
    note = Text(required_when=F('client.credit_days') > 60)
    approved = Boolean(default=False, locked_when=F('client.secret_limit') > 100)
    lines = Table(DealLine)
    total = Currency(compute=lines.sum('amount'))

    @action
    def win(self):
        self.stage = 'won'

    @action
    def bump(self):
        self.discount = (self.discount or 0) + 1


class Offer(Model):
    Meta = FiniteMeta
    permissions = ALL
    price = Currency(default=0, locked_when=F('price') > 100)


class Lot(Child):
    sealed = Boolean(default=False)
    code = Text(default='', locked_when=F('sealed') == True)  # noqa: E712


class Shipment(Model):
    Meta = FiniteMeta
    permissions = ALL
    lots = Table(Lot)


class Form(Model):
    Meta = FiniteMeta
    permissions = ALL
    stage = Select(('open', 'won'), default='open')
    kind = Select(('a', 'b'), default='a')
    gated = Text(applies_when=F('kind') == 'a', locked_when=F('stage') == 'won')


class Vendor(Model):
    permissions = {**ALL, 'editor': Rule(('read',), read_fields=('title',))}
    title = Text(default='')
    cost = Currency(default=0)


class Order(Model):
    Meta = FiniteMeta
    permissions = ALL
    vendor = Link(Vendor)
    price = Currency(initial=F('vendor.cost') * 2)
    memo = Text(default='')


class Visit(Model):
    Meta = FiniteMeta
    permissions = ALL
    minutes = Integer(default=0)
    length = Duration(compute=F('minutes') * 60)
    share = Percent(default='12.5')
    portion = Currency(compute=F('length') * F('share') / 100)


class Hidden(Child):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    v = Integer(default=0)


class Item(Child):
    permissions = {**ALL, 'editor': Rule(('read', 'create', 'update', 'delete'), read_fields=('qty',))}
    qty = Decimal(default=1)
    cost = Decimal(default=0)


class Sheet(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='')
    items = Table(Item)
    secretrows = Table(Hidden)
    count = Integer(compute=items.count())


REGISTRY = Registry(Client, Product, Deal, Offer, Shipment, Form, Vendor, Order, Visit, Sheet)
PLAN = REGISTRY.plans[Deal]


@pytest.fixture
def deals(make_app):
    app = make_app(REGISTRY, users=('editor',))
    c = client(app)
    ids = {'one': c('POST', '/api/client', {'title': 'One', 'rate': '2.50', 'credit_days': 30})[1]['id'],
           'two': c('POST', '/api/client', {'title': 'Two', 'rate': '4.00', 'credit_days': 10})[1]['id'],
           'pen': c('POST', '/api/product', {'title': 'Pen', 'price': '1.20'})[1]['id'],
           'ink': c('POST', '/api/product', {'title': 'Ink', 'price': '7.00'})[1]['id']}
    return app, c, ids


# Declarations and the dependency graph

@pytest.mark.parametrize('options', [
    {'initial': F('a'), 'default': 1}, {'initial': F('a'), 'compute': F('a')}, {'initial': F('a'), 'fetch': 'a.b'},
    {'compute': F('a'), 'locked_when': F('b')}, {'applies_when': F('b'), 'required': True},
    {'required_when': F('b'), 'required_if': 'b'}, {'locked_when': F('b'), 'read_only_if': 'b'},
    {'initial': 'a * 2'}, {'applies_when': lambda record: True}])
def test_rule_options_that_cannot_combine_are_refused(options):
    with pytest.raises(ValueError):
        Integer(**options)


def test_rules_join_the_dependency_order_and_cycles_fail():
    order = [field['target'] for field in PLAN['fields']]
    assert order.index('lines[*].rate:initial') < order.index('lines[*].amount') < order.index('total')
    assert order.index('discount:locked_when') < order.index('discount:initial')
    assert {field['kind'] for field in PLAN['fields'] if field.get('kind')} == {'initial', 'applies_when', 'required_when', 'locked_when'}

    def build(**fields):
        return Registry(type('Cyclic', (Model,), {'Meta': FiniteMeta, **fields}))
    with pytest.raises(CalcError, match='MODEL_DEPENDENCY_CYCLE: a -> b:initial -> a'):
        build(b=Decimal(initial=F('a') + 1), a=Decimal(compute=F('b') * 2))
    for fields in ({'a': Decimal(initial=F('a') + 1)}, {'a': Text(applies_when=F('a') == 'x')}):
        with pytest.raises(CalcError, match='MODEL_DEPENDENCY_CYCLE'):
            build(**fields)
    for fields in ({'a': Decimal(), 'b': Text(required_when=F('a') + 1)}, {'a': Decimal(), 'b': Text(initial=F('a'))}):
        with pytest.raises(CalcError, match='COMPUTE_TYPE_ERROR'):
            build(**fields)
    for opaque in (Tags(), Time(), AnyLink()):
        with pytest.raises(CalcError, match='UNSUPPORTED_EXPRESSION'):
            build(a=opaque, b=Boolean(compute=F('a') == None))  # noqa: E711
    with pytest.raises(CalcError, match='UNSUPPORTED_EXPRESSION'):
        build(a=Tags(initial=F('b')), b=Text())
    shift = type('Shift', (Model,), {'starts': Time()})
    with pytest.raises(CalcError, match='UNSUPPORTED_EXPRESSION'):
        Registry(shift, type('Roster', (Model,), {'Meta': FiniteMeta, 'shift': Link(shift), 'flag': Boolean(compute=F('shift.starts') == None)}))  # noqa: E711


def test_the_formula_hash_ignores_suggestions_and_required_or_locked_rules():
    def build(**options):
        model = type('Hashed', (Model,), {'Meta': FiniteMeta, 'a': Decimal(), 'b': Text(**options), 'c': Decimal(compute=F('a') * 2)})
        registry = Registry(model)
        return registry.formula_hashes[model], registry.plans[model]['model_schema_hash']
    plain = build()
    for options in ({'initial': when(F('a') > 1, 'big', 'small')}, {'required_when': F('a') > 1}, {'locked_when': F('a') > 1}):
        hashed, fingerprint = build(**options)
        assert hashed == plain[0] and fingerprint != plain[1], options
    # applies_when clears values, so it changes what formulas read.
    assert build(applies_when=F('a') > 1)[0] != plain[0]


def test_legacy_child_tables_cannot_hold_finite_rules(tmp_path):
    from evlet.business import ChildTable

    class Parent(Model):
        permissions = ALL
        title = Text(default='')

    class Row(Model):
        permissions = ALL
        owner = Link(Parent, required=True)
        qty = Integer(default=0, locked_when=F('qty') > 5)
    db = Database(tmp_path / 'db.sqlite3', Registry(Parent, Row))
    with pytest.raises(ValueError, match=r'Table\(Child\)'):
        Application(db, auth=LocalAuth(db, origins=ORIGINS, secure_cookies=False),
                    children=(ChildTable(Parent, 'rows', Row, 'owner', 'Rows'),))


# Rule states in a document session

def test_sessions_report_rule_states():
    document = Document(PLAN, {'stage': 'open', 'reason': 'dropped'})
    root = document.root.handle
    assert document.snapshot()['reason'] is None  # A value that does not apply is cleared.
    assert document.rule_states(root)['reason'] == {'applies': False, 'required': False, 'locked': False, 'visible': False}
    # Undecided rules fail closed: no client means credit_days is unknown, so the note is required.
    assert document.rule_states(root)['note']['required'] is True
    document.set(root, 'stage', 'lost')
    assert document.rule_states(root)['reason'] == {'applies': True, 'required': True, 'locked': False, 'visible': True}
    document.set(root, 'stage', 'won')
    # A new document has no saved state, so its rules follow the current values and nothing is locked.
    assert document.rule_states(root)['discount']['locked'] is False
    document.set(root, 'stage', 'open')
    assert document.rule_states(root)['discount']['locked'] is False
    # A saved document keeps the lock it was loaded with.
    saved = Document(PLAN, {'id': 3, 'stage': 'won', 'discount': '2.50'})
    assert saved.rule_states(saved.root.handle)['discount']['locked'] is True
    saved.set(saved.root.handle, 'stage', 'open')
    assert saved.rule_states(saved.root.handle)['discount']['locked'] is True


# initial=

def test_initial_suggestions_follow_their_inputs_and_keep_user_edits(deals):
    app, c, ids = deals
    status, deal, _ = c('POST', '/api/deal', {'client': ids['one'], 'children': {'lines': [
        {'_key': 'a', 'product': ids['pen'], 'qty': '2'}, {'_key': 'b', 'product': ids['ink'], 'rate': '6.50'}]}})
    assert status == 201, deal
    url = f"/api/deal/{deal['id']}"
    assert (deal['terms'], deal['discount'], deal['total']) == (30, '2.50', '8.90')
    assert [line['rate'] for line in deal['children']['lines']] == ['1.20', '6.50']
    # A later edit is kept while the inputs stay the same.
    assert patch(c, url, {'discount': '7.00'})[1]['discount'] == '7.00'
    kept = patch(c, url, {'title': 'Renamed'})[1]
    assert (kept['discount'], kept['terms']) == ('7.00', 30)
    # A changed input suggests again; a value supplied in the same write wins.
    moved = patch(c, url, {'client': ids['two']})[1]
    assert (moved['discount'], moved['terms']) == ('4.00', 10)
    both = patch(c, url, {'client': ids['one'], 'discount': '9.00'})[1]
    assert (both['discount'], both['terms']) == ('9.00', 30)
    # An unchanged input does not suggest again, even when the linked record changed meanwhile.
    patch(c, f"/api/client/{ids['one']}", {'rate': '3.00'})
    assert patch(c, url, {'title': 'Again'})[1]['discount'] == '9.00'
    lines = both['children']['lines']
    swapped = patch(c, url, {'children': {'lines': [{'id': lines[0]['id'], 'product': ids['ink']}, {'id': lines[1]['id']},
                                                    {'_key': 'n', 'product': ids['pen']}]}})[1]
    assert [line['rate'] for line in swapped['children']['lines']] == ['7.00', '6.50', '1.20'] and swapped['total'] == '21.70'
    cleared = patch(c, url, {'client': None, 'note': 'Walk-in'})[1]
    assert (cleared['discount'], cleared['terms']) == (None, None)
    # The draft preview shows suggestions too.
    status, result, _ = c('POST', '/api/_draft/deal', {'values': {'client': ids['two'], 'children': {'lines': [{'_key': 'a', 'product': ids['ink']}]}}})
    assert status == 200 and (result['values']['discount'], result['values']['children']['lines'][0]['rate']) == ('4.00', '7.00')


def test_resending_an_unchanged_input_does_not_suggest_again(deals):
    app, c, ids = deals
    url = f"/api/deal/{c('POST', '/api/deal', {'client': ids['one']})[1]['id']}"
    assert patch(c, url, {'terms': 45})[1]['terms'] == 45
    assert patch(c, url, {'client': ids['one']})[1]['terms'] == 45
    with app.business.context(ADMIN) as context:
        assert context.update(Deal, url.rsplit('/', 1)[1], client=ids['one'])['terms'] == 45
    document = Document(PLAN, {'id': 1, 'client': 7, 'terms': 45})
    document.set_lookups('client', 7, {'credit_days': 30, 'rate': '1', 'secret_limit': '0'})
    document.set(document.root.handle, 'client', 7)
    assert document.snapshot()['terms'] == 45 and document.trace['evaluated'] == 0


def test_initial_over_unreadable_inputs_is_withheld_like_a_calculation(deals):
    app, c, _ = deals
    vendor = c('POST', '/api/vendor', {'cost': '4.00'})[1]['id']
    editor = client(app, 'editor')
    status, order, _ = editor('POST', '/api/order', {'vendor': vendor})
    assert status == 201 and 'price' not in order
    assert c('GET', f"/api/order/{order['id']}")[1]['price'] == '8.00'
    assert editor('POST', '/api/order', {'vendor': vendor, 'price': '1.00'})[0] == 403


# applies_when and required_when

def test_applies_when_clears_and_skips_validation_and_required_when_is_enforced(deals):
    app, c, ids = deals
    status, deal, _ = c('POST', '/api/deal', {'client': ids['one'], 'reason': 'bad'})
    assert status == 201 and deal['reason'] is None  # Not applying: cleared, and its validator does not run.
    url = f"/api/deal/{deal['id']}"
    status, result, _ = patch(c, url, {'stage': 'lost'})
    assert status == 422 and result['fields'] == {'reason': 'This field is required'}
    assert patch(c, url, {'stage': 'lost', 'reason': 'bad'})[1]['fields'] == {'reason': 'Not allowed'}
    assert patch(c, url, {'stage': 'lost', 'reason': 'Price'})[1]['reason'] == 'Price'
    assert patch(c, url, {'stage': 'open'})[1]['reason'] is None
    # An undecided rule counts as required: without a client the credit days are unknown.
    status, result, _ = c('POST', '/api/deal', {'title': 'No client'})
    assert status == 422 and result['fields'] == {'note': 'This field is required'}
    assert c('POST', '/api/deal', {'title': 'No client', 'note': 'Walk-in'})[0] == 201
    slow = c('POST', '/api/client', {'title': 'Slow', 'credit_days': 90})[1]['id']
    assert c('POST', '/api/deal', {'client': slow})[1]['fields'] == {'note': 'This field is required'}


# locked_when

def test_locked_fields_refuse_changes_over_http_actions_and_context(deals):
    app, c, ids = deals
    deal = c('POST', '/api/deal', {'client': ids['one']})[1]
    url = f"/api/deal/{deal['id']}"
    won = c('POST', url + '/actions/win', {}, headers={b'if-match': c('GET', url)[2][b'etag']})
    assert won[0] == 200 and won[1]['stage'] == 'won'
    status, result, _ = patch(c, url, {'discount': '1.00'})
    assert status == 422 and result['fields'] == {'discount': LOCKED}
    assert patch(c, url, {'discount': '2.50', 'title': 'Same value'})[0] == 200
    status, result, _ = c('POST', url + '/actions/bump', {}, headers={b'if-match': c('GET', url)[2][b'etag']})
    assert status == 422 and 'locked' in result['fields']['discount']
    with pytest.raises(ValidationError, match='locked'):
        with app.business.context(ADMIN) as context:
            context.update(Deal, deal['id'], discount='5.00')
    # The engine does not overwrite a locked field; other suggestions still follow their inputs.
    moved = patch(c, url, {'client': ids['two']})[1]
    assert (moved['discount'], moved['terms']) == ('2.50', 10)
    # Unlocking and changing in one write is still a change to a locked field: the lock is decided as loaded.
    status, result, _ = patch(c, url, {'stage': 'open', 'discount': '9.00'})
    assert status == 422 and 'locked' in result['fields']['discount']
    assert patch(c, url, {'stage': 'open'})[0] == 200
    assert patch(c, url, {'discount': '9.00'})[1]['discount'] == '9.00'


def test_no_field_is_locked_on_create(deals):
    app, c, ids = deals
    status, created, _ = c('POST', '/api/deal', {'stage': 'won', 'discount': '1.00', 'note': 'x'})
    assert status == 201 and created['discount'] == '1.00'
    # A field that locks once another is set may be entered after it, in the same create.
    status, result, _ = c('POST', '/api/deal', {'stage': 'won', 'client': ids['one'], 'discount': '0.01'})
    assert status == 201 and result['discount'] == '0.01', result
    created = c('POST', '/api/deal', {'stage': 'won', 'client': ids['one']})[1]
    assert created['discount'] == '2.50' and created['terms'] == 30
    with app.business.context(ADMIN) as context:
        assert context.create(Deal, stage='won', discount='3.00', note='x')['discount'] == '3.00'
    preview = c('POST', '/api/_draft/deal', {'values': {'stage': 'won', 'discount': '0.02', 'note': 'x'}})[1]
    assert 'discount' not in preview['errors'] and preview['states'].get('discount') != 'locked'
    # Once saved, the lock is decided on the saved record.
    status, refused, _ = patch(c, f"/api/deal/{result['id']}", {'discount': '0.02'})
    assert status == 422 and 'locked' in refused['fields']['discount']


def test_a_self_referencing_lock_uses_the_saved_value(deals):
    _, c, _ = deals
    high = c('POST', '/api/offer', {'price': '500'})[1]
    assert high['price'] == '500.00'
    assert 'locked' in patch(c, f"/api/offer/{high['id']}", {'price': '50'})[1]['fields']['price']
    url = f"/api/offer/{c('POST', '/api/offer', {'price': '50'})[1]['id']}"
    assert patch(c, url, {'price': '500'})[1]['price'] == '500.00'
    status, result, _ = patch(c, url, {'price': '50'})
    assert status == 422 and 'locked' in result['fields']['price']


def test_a_new_row_has_no_locks_but_a_saved_row_keeps_them(deals):
    _, c, _ = deals
    status, shipment, _ = c('POST', '/api/shipment', {'children': {'lots': [{'_key': 'a', 'sealed': True, 'code': 'A1'}]}})
    assert status == 201, shipment
    url, row = f"/api/shipment/{shipment['id']}", shipment['children']['lots'][0]['id']
    added = patch(c, url, {'children': {'lots': {'create': [{'_key': 'b', 'sealed': True, 'code': 'B1'}]}}})
    assert added[0] == 200 and [lot['code'] for lot in added[1]['children']['lots']] == ['A1', 'B1']
    status, result, _ = patch(c, url, {'children': {'lots': {'update': [{'id': row, 'code': 'A2'}]}}})
    assert status == 422 and 'locked' in str(result['fields'])


def test_a_locked_field_is_not_cleared_by_its_applies_when(deals):
    app, c, _ = deals
    url = f"/api/form/{c('POST', '/api/form', {'gated': 'keep'})[1]['id']}"
    assert patch(c, url, {'stage': 'won'})[0] == 200
    status, result, _ = patch(c, url, {'kind': 'b'})
    assert status == 422 and result['fields'] == {'gated': 'This field is locked, so a change that would clear it is not allowed'}
    assert c('GET', url)[1]['gated'] == 'keep'
    # The session keeps a saved locked value too, so a browser shows what the server keeps.
    document = Document(app.registry.plans[Form], {'id': 1, 'stage': 'won', 'kind': 'a', 'gated': 'keep'})
    document.set(document.root.handle, 'kind', 'b')
    assert document.snapshot()['gated'] == 'keep'
    assert patch(c, url, {'stage': 'open'})[0] == 200 and patch(c, url, {'kind': 'b'})[1]['gated'] is None


# What a role is shown

def test_rules_over_unreadable_inputs_stay_enforced_without_revealing_them(deals):
    app, c, ids = deals
    secret = c('POST', '/api/client', {'title': 'Guarded', 'secret_limit': '500'})[1]['id']
    url = f"/api/deal/{c('POST', '/api/deal', {'client': secret})[1]['id']}"
    editor = client(app, 'editor')
    status, result, _ = patch(editor, url, {'approved': True})
    assert status == 422 and result['fields'] == {'approved': LOCKED}
    # The editor's schema omits the rule that reads the hidden limit; the admin's shows it.
    entry = schema_of(editor, 'deal')
    fields = {field['name']: field for field in entry['fields']}
    assert fields['approved']['locked_when'] is None and fields['reason']['applies_when'] is not None
    assert fields['discount']['initial'] == {'$expr': 'hop', 'field': 'client', 'steps': [['client', 'rate', 'decimal']]}
    assert fields['total']['compute']['$expr'] == 'aggregate' and fields['total']['stored'] is True
    admin = schema_of(c, 'deal')
    assert next(field for field in admin['fields'] if field['name'] == 'approved')['locked_when']['$expr'] == 'gt'
    plan = entry['calculation']['plan']
    targets = [field['target'] for field in plan['fields']]
    assert 'approved:locked_when' not in targets and 'discount:initial' in targets
    # Shipped plans list only lookups the role may read.
    assert 'secret_limit' not in str(plan) and 'secret_limit' in str(admin['calculation'])
    # A pending lock is explained only to a role that can read what the rule reads.
    unknown = f"/api/deal/{c('POST', '/api/deal', {'note': 'x'})[1]['id']}"
    assert patch(c, unknown, {'approved': True})[1]['fields'] == {
        'approved': 'This field is locked until the values its lock rule reads are filled in'}
    assert patch(editor, unknown, {'approved': True})[1]['fields'] == {'approved': LOCKED}


def test_shipped_plans_and_order_leave_out_hidden_tables_and_fields(deals):
    app, _, _ = deals
    entry = schema_of(client(app, 'editor'), 'sheet')
    text = str(entry.get('calculation')) + str(entry.get('order'))
    assert 'secretrows' not in text and 'cost' not in text
    assert entry['calculation']['plan']['tables']['$root']['tables'] == ['items'] and 'items.qty' in entry['order']


def test_durations_and_percents_calculate_as_numbers(deals):
    _, c, _ = deals
    status, visit, _ = c('POST', '/api/visit', {'minutes': 90})
    assert status == 201, visit
    assert (visit['length'], visit['share'], visit['portion']) == ('PT1H30M', '12.50', '675.00')
