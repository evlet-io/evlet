"""Postings from release hooks, released records keeping their totals, and moves within the released set."""

from datetime import date

import pytest

from evlet import (AnyLink, Boolean, Child, Currency, Database, Date, Decimal, Link, Model, Registry, Rule, State, Table, Text,
                   ValidationError, action, release, state, validate)
from evlet.calc import F
from evlet.identity import RecordId
from finite_fixtures import FiniteMeta
from support_states import ADMIN, ALL, FILE, build, etag, move, patch, record_id, signed, template

Step, Move = State.Step, State.Move
CALLS = []


class Account(Model):
    permissions = ALL
    title = Text(default='')


class LedgerEntry(Model):
    """An ordinary model: people read it, the invoice's hooks write it."""
    class Meta:
        api = 'read'
    permissions = {'admin': Rule(('read',)), 'editor': Rule(('read',)), 'viewer': Rule(())}
    account = Link(Account, required=True)
    debit = Currency(default=0)
    credit = Currency(default=0)
    memo = Text(default='')
    source = AnyLink(index=True)
    reversal = Boolean(default=False)


class StockMove(Model):
    """A plain model with its own checks, which a session write runs too."""
    item = Text(required=True)
    qty = Decimal()
    source = AnyLink(index=True)
    reversal = Boolean(default=False)

    @validate
    def movable(self):
        if self.item == 'forbidden':
            raise ValidationError({'item': 'This item cannot move'})


class InvoiceLine(Child):
    item = Text(default='')
    qty = Decimal(default=1)
    rate = Currency(default=0)
    amount = Currency(compute=F('qty') * F('rate'))


class Invoice(Model):
    Meta = FiniteMeta
    permissions = ALL
    title = Text(default='')
    account = Link(Account)
    lines = Table(InvoiceLine)
    total = Currency(compute=lines.sum('amount'))
    note = Text(default='', versioned=False)
    docstate = State(
        Step('draft'), Step('issued', release=True), Step('overdue', release=True), Step('paid', final=True), Step('void', final=True),
        rules=(
            Move('draft', 'issued', 'Issue', key='issued'),
            Move('issued', 'overdue', 'Overdue', key='overdue', ask=('note',)),
            Move(('issued', 'overdue'), 'paid', 'Mark paid', key='paid'),
            Move(('issued', 'overdue'), 'draft', 'Reopen', key='reopen', by=('admin',), remark='required'),
            Move(('issued', 'overdue'), 'void', 'Void', key='void', by=('admin', 'editor'), remark='required'),
        ))

    def ledger_rows(self):
        rows = [{'account': self.account, 'debit': line.amount, 'memo': line.item} for line in self.lines]
        return [{**row, 'source': ('invoice', self.id)} for row in [*rows, {'account': self.account, 'credit': self.total, 'memo': 'revenue'}]]

    @release
    def post(self):
        tx = self.context.session
        for row in self.ledger_rows():
            tx.create(LedgerEntry, **row)
        for line in self.lines:
            tx.create(StockMove, item=line.item, qty=-line.qty, source=('invoice', self.id))

    @release.exit
    def unpost(self):
        tx = self.context.session
        for row in self.ledger_rows():
            tx.create(LedgerEntry, **{**row, 'debit': row.get('credit', 0), 'credit': row.get('debit', 0), 'reversal': True})
        for line in self.lines:
            tx.create(StockMove, item=line.item, qty=line.qty, source=('invoice', self.id), reversal=True)


class Receivable(Model):
    """Process steps inside the released set: unpaid, overdue, paid."""
    class Meta:
        calculation_language = 'finite-v1'
        numeric_profile = 'finite40-hu18-v1'
        period = 'billed_on'

    permissions = ALL
    billed_on = Date(default=date(2026, 1, 15))
    qty = Decimal(default=1)
    double = Decimal(compute=F('qty') * 2)
    paid_note = Text(default='', versioned=False)
    docstate = State(
        Step('draft'), Step('unpaid', release=True, lock=True, color='amber'), Step('overdue', release=True, lock=True, color='rose'),
        Step('paid', release=True, lock=True, color='green'), Step('cancelled', lock=True, final=True),
        rules=(
            Move('draft', 'unpaid', 'Post', key='post'),
            Move('unpaid', 'overdue', 'Overdue', key='overdue'),
            Move(('unpaid', 'overdue'), 'paid', 'Paid', key='pay', ask=('paid_note',)),
            Move('overdue', 'unpaid', 'Adjust', key='adjust', ask=('qty',)),
            Move(('unpaid', 'overdue', 'paid'), 'draft', 'Reopen', key='reopen'),
            Move(('draft', 'unpaid', 'overdue'), 'cancelled', 'Cancel', key='cancel'),
        ))

    @state('unpaid', 'overdue', 'paid', 'draft', 'cancelled')
    def entered(self):
        CALLS.append(('enter', self.docstate))

    @state.exit('unpaid', 'overdue', 'paid')
    def left(self):
        CALLS.append(('exit', self.before.docstate))

    @release
    def released(self):
        CALLS.append(('release', self.release.number))

    @release.exit
    def left_release(self):
        # After the snapshot and @state.exit, before the state changes.
        CALLS.append(('release_exit', self.docstate))


class Due(Model):
    permissions = ALL
    total = Decimal(scale=2, default=0)
    paid = Decimal(scale=2, default=0)


class Payment(Model):
    """Its check reads what the invoice still owes; posting it settles that amount."""
    permissions = ALL
    due = Link(Due, required=True)
    amount = Decimal(scale=2, required=True)
    reference = Text(required=True)
    docstate = State(Step('draft'), Step('posted', release=True, lock=True), rules=(Move('draft', 'posted', 'Post', key='post'),))

    @validate
    def within_outstanding(self):
        CALLS.append(('validate', self.docstate))
        due = self.context.get(Due, self.due)
        if self.amount > due.total - due.paid:
            raise ValidationError({'amount': 'The amount is more than the outstanding'})

    @release
    def settle(self):
        due = self.context.get(Due, self.due)
        due.paid = due.paid + self.amount
        due.save()
        if self.reference == 'clear me':
            self.reference = None


def posting_models(factor):
    """A customer whose fee feeds a bill's total, and a bill that posts its total when issued."""
    class Customer(Model):
        permissions = ALL
        fee = Currency(default=0)

    class Posting(Model):
        permissions = {'admin': Rule(('read',))}
        amount = Currency(default=0)
        source = AnyLink(index=True)
        reversal = Boolean(default=False)

    class BillLine(Child):
        qty = Decimal(default=1, label='Quantity')
        rate = Currency(default=0)
        amount = Currency(compute=F('qty') * F('rate') * factor)
        note = Text(default='', versioned=False)

    class Bill(Model):
        Meta = FiniteMeta
        permissions = {'admin': Rule(('read', 'create', 'update'))}
        customer = Link(Customer)
        lines = Table(BillLine)
        fee = Currency(compute=F('customer.fee'))
        total = Currency(compute=lines.sum('amount') + F('fee'))
        memo = Text(default='', versioned=False, index=True)
        charge = Currency(applies_when=F('docstate') == 'paid')
        charged = Currency(compute=F('charge'))
        docstate = State(
            Step('draft'), Step('approved', lock=True), Step('issued', release=True), Step('paid', final=True), Step('void', final=True),
            rules=(
                Move('draft', 'approved', 'Approve', key='approved'),
                Move(('draft', 'approved'), 'issued', 'Issue', key='issued'),
                Move('issued', 'paid', 'Pay', key='paid'),
                Move('issued', 'void', 'Void', key='void', by=('admin',), remark='required'),
            ))

        @release
        def post(self):
            self.context.session.create(Posting, amount=self.total, source=('bill', self.id))

        @release.exit
        def unpost(self):
            self.context.session.create(Posting, amount=-self.total, source=('bill', self.id), reversal=True)

        @action('Note', inputs={'memo': Text(required=True)})
        def note(self, memo):
            self.memo = memo

        @action('Bump')
        def bump(self):
            self.lines[0].qty = self.lines[0].qty + 10

        @action('Label line')
        def label_line(self):
            self.lines[0].note = 'checked'

    return Customer, Posting, Bill


MODELS = (Account, LedgerEntry, StockMove, Invoice, Receivable, Due, Payment)


def seed(app):
    return signed(app)('POST', '/api/account', {'title': 'Sales'})[1]['id']


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, *MODELS, *posting_models(1), seed=seed)


@pytest.fixture
def app(built, tmp_path):
    CALLS.clear()
    with built.open(tmp_path) as app:
        app.account = built.data
        yield app


def table(app, name):
    with app.database.transaction() as tx:
        return [dict(row) for row in tx.connection.execute(f'SELECT * FROM {name} ORDER BY id').fetchall()]


def ledger(app):
    """(debit, credit, reversal) per ledger row, in hundredths."""
    return [(row['debit'] // 10000, row['credit'] // 10000, row['reversal']) for row in table(app, 'ledgerentry')]


def invoice(c, account, lines=(('a', '1', '0.10'), ('b', '2', '0.10'))):
    body = {'title': 'Invoice', 'account': account, 'children': {'lines': [{'item': i, 'qty': q, 'rate': r} for i, q, r in lines]}}
    status, record, _ = c('POST', '/api/invoice', body)
    assert status == 201, record
    return f"/api/invoice/{record['id']}"


def test_entering_the_released_set_posts_in_the_move_transaction(app):
    c = signed(app)
    url = invoice(c, app.account)
    status, body, _ = move(c, url, 'issued')
    assert status == 200 and body['docstate'] == 'issued', body
    assert ledger(app) == [(10, 0, 0), (20, 0, 0), (0, 30, 0)]
    assert [(row['item'], row['qty'] // 10000) for row in table(app, 'stockmove')] == [('a', -1), ('b', -2)]
    # The activity has the move only; the postings are ordinary rows that Meta.api = "read" keeps callers out of.
    assert c('GET', url + '/activity')[1]['items'][0]['kind'] == 'moved'
    assert c('PATCH', f"/api/ledgerentry/{table(app, 'ledgerentry')[0]['id']}", {'memo': 'x'})[0] in (403, 405)
    assert c('GET', '/api/ledgerentry?filters=' + '{"source":["invoice","%s"]}' % record_id(url))[0] == 200


def test_a_failing_posting_rolls_the_whole_move_back(app):
    c = signed(app)
    url = invoice(c, app.account, lines=(('forbidden', '1', '1.00'),))
    status, body, _ = move(c, url, 'issued')
    assert status == 422 and c('GET', url)[1]['docstate'] == 'draft', body
    assert table(app, 'ledgerentry') == [] and table(app, 'stockmove') == []


def test_exits_reverse_and_an_unchanged_reentry_posts_again(app):
    c = signed(app)
    url = invoice(c, app.account)
    move(c, url, 'issued')
    # A move within the released set posts nothing and may change only versioned=False fields.
    assert move(c, url, 'overdue', {'note': 'Reminded'})[0] == 200 and len(ledger(app)) == 3
    assert move(c, url, 'reopen', {'remark': 'Check'})[0] == 200
    assert ledger(app)[3:] == [(0, 10, 1), (0, 20, 1), (30, 0, 1)]
    # Nothing changed, but entering the set again posts again, so the books match the record.
    status, body, _ = move(c, url, 'issued')
    assert status == 200 and body['_version']['number'] == 0 and len(ledger(app)) == 9
    assert move(c, url, 'void', {'remark': 'Wrong'})[0] == 200
    assert sum(row['debit'] - row['credit'] for row in table(app, 'ledgerentry')) == 0
    assert sum(row['qty'] for row in table(app, 'stockmove')) == 0
    assert c('DELETE', url, headers=etag(c, url))[0] == 409


# Released records keep their totals

def new_bill(c, customer):
    status, record, _ = c('POST', '/api/bill', {'customer': customer, 'children': {'lines': [{'qty': '2', 'rate': '1.50'}]}})
    assert status == 201, record
    return f"/api/bill/{record['id']}"


def posted(app):
    return [row['amount'] // 10000 for row in table(app, 'posting')]


def test_released_records_keep_their_totals_on_moves_and_actions(app, tmp_path):
    c = signed(app)
    customer = c('POST', '/api/customer', {'fee': '1'})[1]['id']
    url = new_bill(c, customer)
    assert move(c, url, 'issued')[1]['total'] == '4.00' and posted(app) == [400]
    assert patch(c, f'/api/customer/{customer}', {'fee': '10'})[0] == 200
    status, body, _ = c('POST', url + '/actions/note', {'memo': 'called'}, headers=etag(c, url))
    assert status == 200 and (body['memo'], body['total'], body['fee']) == ('called', '4.00', '1.00'), body
    # A deploy that changes a formula: actions still work and keep the saved values; recalculating is refused.
    app.database.close()
    app = build(Database(tmp_path / FILE, Registry(*MODELS, *posting_models(2))))
    c = signed(app)
    plan = app.business.registry.plan_for(app.business.registry.models['bill'])
    recalculate = {'_calculation': {'model_schema_hash': plan['model_schema_hash'], 'recalculate': True}}
    for status, body, _ in (c('POST', url + '/actions/note', {'memo': 'again', **recalculate}, headers=etag(c, url)),
                            patch(c, url, {'memo': 'again', **recalculate})):
        assert status == 409 and body['error'].startswith('This record is released, so it keeps its saved results'), body
    # Actions inside the released set change only versioned=False fields.
    assert c('POST', url + '/actions/bump', {}, headers=etag(c, url))[1] == {'error': 'lines is part of the issued document; reopen it to change it'}
    status, body, _ = c('POST', url + '/actions/label_line', {}, headers=etag(c, url))
    assert status == 200 and body['children']['lines'][0]['note'] == 'checked', body
    # Leaving the set keeps the totals too: the exit may not change what they read, and reverses the same amount.
    status, body, _ = move(c, url, 'paid', {'charge': '5'})
    assert (status, body['error']) == (409, 'Charge feeds released totals. To change it, move the record out of the released set first.')
    status, body, _ = move(c, url, 'paid')
    assert status == 200 and (body['docstate'], body['total']) == ('paid', '4.00') and posted(app) == [400, -400], body
    app.database.close()


def test_a_preview_of_a_locked_or_released_record_shows_the_kept_results(app):
    c = signed(app)
    customer = c('POST', '/api/customer', {'fee': '1'})[1]['id']
    approved, issued, draft = new_bill(c, customer), new_bill(c, customer), new_bill(c, customer)
    assert move(c, approved, 'approved')[0] == 200 and move(c, issued, 'issued')[0] == 200
    assert patch(c, f'/api/customer/{customer}', {'fee': '10'})[0] == 200
    previews = {}
    for url in (approved, issued, draft):
        status, body, _ = c('POST', '/api/_draft/bill', {'id': record_id(url), 'values': {'memo': 'x'}})
        assert status == 200, body
        previews[url] = (body['values']['fee'], body['values']['total'])
    assert previews == {approved: ('1.00', '4.00'), issued: ('1.00', '4.00'), draft: ('10.00', '13.00')}


# Moves within the released set

@pytest.fixture
def posted_receivable(app):
    c = signed(app)
    url = f"/api/receivable/{c('POST', '/api/receivable', {'qty': '3'})[1]['id']}"
    assert move(c, url, 'post')[0] == 200
    CALLS.clear()
    return c, url


def releases(app, url):
    with app.database.transaction() as tx:
        return [tuple(row) for row in tx.connection.execute(
            "SELECT number, snapshot FROM evlet_releases WHERE model='receivable' AND record_id=? ORDER BY number, snapshot",
            (int(RecordId(record_id(url))),))]


def store_double(app, url, value):
    # Outside the engine, so a recalculation would show: a move that keeps saved results leaves it.
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE receivable SET double = ? WHERE id = ?', (value, int(RecordId(record_id(url)))))


def test_moves_within_the_release_make_no_release_snapshot_or_recalculation(app, posted_receivable):
    c, url = posted_receivable
    assert releases(app, url) == [(0, 0)]
    store_double(app, url, 990000)
    for key, body, to in (('overdue', None, 'overdue'), ('pay', {'paid_note': 'bank transfer'}, 'paid')):
        status, detail, _ = move(c, url, key, body)
        assert status == 200 and detail['docstate'] == to and detail['double'] == '99.0000', detail
    assert detail['paid_note'] == 'bank transfer' and detail['_version']['number'] == 0
    assert releases(app, url) == [(0, 0)]
    assert CALLS == [('exit', 'unpaid'), ('enter', 'overdue'), ('exit', 'overdue'), ('enter', 'paid')]


def test_moves_within_the_release_pass_a_closed_period_but_edits_there_are_refused(app, posted_receivable):
    from evlet.periods import save_lock
    c, url = posted_receivable
    with app.database.transaction() as tx:
        save_lock(tx.connection, '', date(2026, 1, 31), ADMIN)
    assert move(c, url, 'overdue')[0] == 200
    assert move(c, url, 'pay', {'paid_note': 'cash'})[0] == 200
    status, body, _ = patch(c, url, {'paid_note': 'changed'})
    assert status == 422 and 'closed period' in body['fields']['billed_on']
    # Leaving the released set changes what the period protects: refused like any other write there.
    status, body, _ = move(c, url, 'reopen')
    assert status == 422 and 'closed period' in body['fields']['billed_on']


def test_moves_within_the_release_survive_a_formula_change_without_recalculating(app, posted_receivable):
    c, url = posted_receivable
    version = "SELECT plan_hash FROM evlet_calculation_versions WHERE resource = 'receivable'"
    with app.database.transaction() as tx:
        tx.connection.execute("UPDATE evlet_calculation_versions SET plan_hash = 'older' WHERE resource = 'receivable'")
    store_double(app, url, 990000)
    status, detail, _ = move(c, url, 'overdue')
    assert status == 200 and detail['double'] == '99.0000', detail
    with app.database.transaction() as tx:
        assert tx.connection.execute(version).fetchone()[0] == 'older'
    # Asking it to recalculate is refused: it keeps its saved results.
    plan = app.business.registry.plan_for(Receivable)
    status, body, _ = move(c, url, 'pay', {'paid_note': 'x', '_calculation': {'model_schema_hash': plan['model_schema_hash'], 'recalculate': True}})
    assert status == 409 and 'keeps its saved results' in body['error']


def test_a_move_within_the_release_may_not_change_versioned_content(app, posted_receivable):
    c, url = posted_receivable
    assert move(c, url, 'overdue')[0] == 200
    # Posted entries keep matching the document: reopen it to change what it says.
    assert move(c, url, 'adjust', {'qty': '5'})[:2] == (409, {'error': 'qty is part of the overdue document; reopen it to change it'})
    assert releases(app, url) == [(0, 0)] and c('GET', url)[1]['docstate'] == 'overdue'
    # A Restore there is refused too: the step is locked.
    status, body, _ = c('POST', url + '/restore', {'version': 0, 'remark': 'x'}, headers=etag(c, url))
    assert status == 409 and 'editable state' in body['error']


@pytest.mark.parametrize('key, to', [('reopen', 'draft'), ('cancel', 'cancelled')])
def test_leaving_the_release_snapshots_once_and_runs_release_exit(app, posted_receivable, key, to):
    c, url = posted_receivable
    assert move(c, url, 'overdue')[0] == 200
    CALLS.clear()
    status, detail, _ = move(c, url, key)
    assert status == 200 and detail['docstate'] == to, detail
    assert releases(app, url) == [(0, 0), (0, 1)]
    assert CALLS == [('exit', 'overdue'), ('release_exit', 'overdue'), ('enter', to)]
    if key == 'reopen':
        # Then the usual rules: edit, post again, a new release.
        assert patch(c, url, {'qty': '4'})[0] == 200
        status, detail, _ = move(c, url, 'post')
        assert status == 200 and detail['_version']['number'] == 1 and detail['double'] == '8.0000'
        assert releases(app, url) == [(0, 0), (0, 1), (1, 0)]


def test_recompute_keeps_released_records_without_any_effect(tmp_path):
    from evlet import AddIndex, Migration, Recompute
    path, base = tmp_path / 'r.sqlite3', Migration('0000_base', AddIndex('receivable', 'paid_note'))
    app = build(Database(path, Registry(Receivable), migrations=[base]))
    with app.business.context(ADMIN) as context:
        released, draft = (context.create(Receivable, qty='2').id for _ in range(2))
        context.move(Receivable, released, 'post')
    for target in (released, draft):
        store_double(app, f'/api/receivable/{target}', 990000)
    app.database.close()
    db = Database(path, Registry(Receivable), migrations=[base, Migration('0001_recompute', Recompute('receivable', ('double',)))])
    applied = db.migrate(db.migrations)
    # The released record keeps its saved result, without any effect; the draft one is recalculated.
    assert applied == ['0001_recompute'] and applied.skipped == 1
    with db._connection() as connection:
        assert [row[0] for row in connection.execute('SELECT double FROM receivable ORDER BY id')] == [990000, 40000]
    db.close()


# @validate runs once per save, before @release

def pay(app, due, amount, reference='bank'):
    with app.business.context(ADMIN) as context:
        payment = context.create(Payment, due=due, amount=amount, reference=reference)
        CALLS.clear()
        payment.move('post')
        return context.get(Due, due).paid


@pytest.fixture
def due(app):
    with app.business.context(ADMIN) as context:
        return context.create(Due, total='100.00').id


def test_validate_runs_once_before_release(app, due):
    assert pay(app, due, '100.00') == Decimal().validate('100.00')
    assert CALLS == [('validate', 'posted')]
    # A second payment over what is left is refused by the same check.
    with pytest.raises(ValidationError) as error:
        pay(app, due, '1.00')
    assert error.value.errors == {'amount': 'The amount is more than the outstanding'}


def test_field_checks_still_run_after_release(app, due):
    with pytest.raises(ValidationError) as error:
        pay(app, due, '40.00', reference='clear me')
    assert error.value.errors == {'reference': 'This field is required'}
    with app.business.context(ADMIN, readonly=True) as context:
        assert context.get(Due, due).paid == Decimal().validate('0')
