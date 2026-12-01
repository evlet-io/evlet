"""self.context.session: move hooks and @action handlers write through their own transaction; every other context refuses it."""

import pytest

from evlet import (Column, Integer, Link, Model, Report, Rule, Sequence, State, Sum, Text, ValidationError, action, api, state,
                   validate)
from evlet.auth import AccessError, KeyAccess, User
from evlet.connector import ConnectorError
from evlet.services import Endpoint
from evlet.tools import ApprovalNeeded
from support_states import ADMIN, signed, template

FULL = {'admin': Rule(('read', 'create', 'update', 'delete'))}
# Contexts a handler gave away (kept by app code past its return); each must be closed afterwards.
KEPT = []


class Transfer(Model):
    """Moves a quantity of an item from one place to another. Sending posts two movement rows."""
    permissions = FULL
    item = Text(max_length=40, required=True)
    origin = Text(max_length=40, default='store')
    destination = Text(max_length=40, default='site')
    quantity = Integer(default=1)
    note = Text(default='', versioned=False)
    number = Sequence('TR{n:04}', assign_on='sent')
    docstate = State(State.Step('draft'), State.Step('sent', lock=True, final=True),
                     rules=(State.Move('draft', 'sent', 'Send', key='sent'),), default='draft')

    @state('sent')
    def post_movements(self):
        tx = self.context.session
        KEPT.append(self.context)
        tx.lock(('place', self.item, self.origin), ('place', self.item, self.destination))
        held = on_hand(tx, self.item, self.origin)
        tx.insert_many(Movement, [
            {'transfer': self.id, 'item': self.item, 'place': self.origin, 'quantity': -self.quantity},
            {'transfer': self.id, 'item': self.item, 'place': self.destination, 'quantity': self.quantity},
        ])
        # The rows just written are visible to the same transaction.
        if on_hand(tx, self.item, self.origin) != held - self.quantity:
            raise AssertionError('tx.aggregate did not see this transaction')
        if held < self.quantity:
            raise ValidationError({'quantity': f'Only {held} on hand'})
        self.note = f'Posted; {held - self.quantity} left at {self.origin}'

    @action('Count', inputs={'quantity': Integer(required=True)})
    def count(self, quantity):
        """Record a counted quantity at the origin as one adjustment row."""
        tx = self.context.session
        KEPT.append(self.context)
        tx.lock(('place', self.item, self.origin))
        held = on_hand(tx, self.item, self.origin)
        first, = tx.reserve_ids(Movement, 1)
        tx.insert_many(Movement, [{'id': first, 'transfer': self.id, 'item': self.item, 'place': self.origin, 'quantity': quantity - held}])
        if quantity < 0:
            raise ValidationError({'quantity': 'A count is never negative'})
        self.note = f'Counted {quantity}'
        return {'adjustment': quantity - held, 'row': first}

    @action('Probe')
    def probe(self):
        return {'rows': self.context.session.count(Movement)}

    @validate
    def refuse(self):
        # Runs after the @state hook wrote its rows and before the number is assigned.
        if self.docstate == 'sent' and self.before is not None and self.before.note == 'fail after the hook':
            raise ValidationError({'note': 'Refused after the hook wrote its rows'})


class Movement(Model):
    transfer = Link(Transfer)
    item = Text(max_length=40, required=True)
    place = Text(max_length=40, required=True)
    quantity = Integer(required=True)

    class Meta:
        ledger = True
        append_only = True
        indexes = [('item', 'place')]


def on_hand(tx, item, place):
    rows = tx.aggregate(Movement, measures={'quantity': Sum('quantity')}, filters={'item': item, 'place': place})
    return (rows[0]['quantity'] if rows else None) or 0


def refused(context):
    try:
        context.session
    except AccessError as exc:
        return exc.status
    return 'open'


@api(method='POST', permission=(Transfer, 'read'), tool=True)
def session_probe(context):
    """Report whether this service's context opens the transaction session."""
    return {'session': refused(context)}


class SessionReport(Report):
    title = 'Session probe'
    permissions = ('admin',)
    columns = (Column('session'),)

    def run(self):
        return {'rows': [{'session': str(refused(self.context))}], 'total': 1}


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, Transfer, Movement, reports=(SessionReport,),
                    apis=(Endpoint('test.session_probe', session_probe, 'POST', (Transfer, 'read'), tool=True),))


@pytest.fixture
def app(built, tmp_path):
    KEPT.clear()
    with built.open(tmp_path) as app:
        yield app


def stock(app, quantity=10):
    with app.database.transaction() as tx:
        tx.insert_many(Movement, [{'item': 'bolt', 'place': 'store', 'quantity': quantity}])


def transfer(app, **values):
    status, body, _ = signed(app)('POST', '/api/transfer', {'item': 'bolt', **values})
    assert status == 201, body
    return body['id']


def post(app, record_id, what, body=None):
    """A move (moves/<to>) or an action (actions/<name>) on a saved transfer, at its current revision."""
    admin, url = signed(app), f'/api/transfer/{record_id}'
    return admin('POST', f'{url}/{what}', body or {}, headers={b'if-match': admin('GET', url)[2][b'etag']})


def saved(app, record_id):
    with app.database.transaction() as tx:
        row = tx.get(Transfer, record_id)
        rows = tx.list(Movement, filters={'transfer': row.id}, order_by=('id',), limit=100)
        return row, [(item.place, item.quantity) for item in rows]


def test_a_move_posts_ledger_rows_and_takes_its_number_in_one_transaction(app):
    stock(app)
    record_id = transfer(app, quantity=4)
    status, body, _ = post(app, record_id, 'moves/sent')
    assert status == 200, body
    assert (body['docstate'], body['number'], body['note']) == ('sent', 'TR0001', 'Posted; 6 left at store')
    row, rows = saved(app, record_id)
    assert row.docstate == 'sent' and rows == [('store', -4), ('site', 4)]
    with app.database.transaction() as tx:
        assert on_hand(tx, 'bolt', 'store') == 6 and on_hand(tx, 'bolt', 'site') == 4


@pytest.mark.parametrize('values, fields', [
    ({'quantity': 5}, {'quantity': 'Only 3 on hand'}),
    ({'quantity': 1, 'note': 'fail after the hook'}, {'note': 'Refused after the hook wrote its rows'}),
])
def test_a_failure_in_or_after_the_hook_rolls_back_the_state_the_number_and_the_rows(app, values, fields):
    stock(app, quantity=3)
    record_id = transfer(app, **values)
    status, body, _ = post(app, record_id, 'moves/sent')
    assert status == 422 and body['fields'] == fields
    row, rows = saved(app, record_id)
    assert row.docstate == 'draft' and row.number is None and rows == [] and row.note == values.get('note', '')
    with app.database.transaction() as tx:
        assert tx.count(Movement) == 1 and tx.connection.execute('SELECT count(*) FROM evlet_sequence').fetchone()[0] == 0
    # No number was used up: the next successful move takes the first one.
    assert post(app, transfer(app, quantity=2), 'moves/sent')[1]['number'] == 'TR0001'


def test_python_moves_get_the_session_too_and_a_caught_failure_still_rolls_back(app):
    stock(app, quantity=1)
    first, second = transfer(app, quantity=1), transfer(app, quantity=5)
    with app.business.context(ADMIN) as context:
        assert context.move(Transfer, first, 'sent')['number'] == 'TR0001'
        with pytest.raises(ValidationError):
            context.move(Transfer, second, 'sent')
        # The caller's own context never opens the session, before, during or after a move.
        assert refused(context) == 403
    assert saved(app, first)[1] == [('store', -1), ('site', 1)]
    row, rows = saved(app, second)
    assert row.docstate == 'draft' and row.number is None and rows == []


def test_an_action_writes_ledger_rows_with_its_changes_in_one_transaction(app):
    stock(app, quantity=7)
    record_id = transfer(app)
    status, body, _ = post(app, record_id, 'actions/count', {'quantity': 9})
    assert status == 200 and body['note'] == 'Counted 9' and body['_outcome']['adjustment'] == 2, body
    assert saved(app, record_id)[1] == [('store', 2)]
    with app.database.transaction() as tx:
        assert on_hand(tx, 'bolt', 'store') == 9 and tx.get(Movement, body['_outcome']['row']).quantity == 2


def test_a_failure_in_an_action_rolls_back_its_changes_and_rows(app):
    stock(app, quantity=7)
    record_id = transfer(app)
    status, body, _ = post(app, record_id, 'actions/count', {'quantity': -1})
    assert status == 422 and body['fields'] == {'quantity': 'A count is never negative'}
    row, rows = saved(app, record_id)
    assert row.note == '' and rows == []
    with app.database.transaction() as tx:
        assert on_hand(tx, 'bolt', 'store') == 7


def test_the_backend_still_decides_whether_the_move_or_action_may_run(app):
    stock(app)
    record_id = transfer(app)
    with app.business.context(User(2, 'clerk', 'viewer')) as context:
        with pytest.raises(AccessError):
            context.action(Transfer, record_id, 'count', quantity=1)
        with pytest.raises(AccessError):
            context.move(Transfer, record_id, 'sent')
    assert saved(app, record_id)[1] == []


def test_the_handler_context_closes_when_the_handler_returns(app):
    stock(app)
    record_id = transfer(app)
    post(app, record_id, 'actions/count', {'quantity': 3})
    post(app, record_id, 'moves/sent')
    assert [refused(kept) for kept in KEPT] == [403, 403]


def test_ordinary_contexts_services_and_reports_refuse_the_session(app):
    with app.business.context(ADMIN) as context:
        assert refused(context) == 403 and refused(context.read_context()) == 403
    with app.business.context(ADMIN, readonly=True) as context:
        assert refused(context) == 403
    admin = signed(app)
    assert admin('POST', '/api/_services/test.session_probe', {})[1] == {'session': 403}
    status, body, _ = admin('POST', '/api/_reports/SessionReport', {})
    assert status == 200 and body['rows'] == [{'session': '403'}], body


ORIGINS = {'eva': KeyAccess(True, None, None, None, 'eva'), 'schedule': KeyAccess(True, None, None, None, 'schedule'),
           'mcp': KeyAccess(True, None, None, 7), 'connector': KeyAccess(True, None, None, 0), 'api': KeyAccess(True, None, 1)}


def run_tool(app, origin, name, values):
    """One tool call through the Tool Engine, approved by the person when the origin asks for approval."""
    tools, user = app.business.tools, User(1, 'admin', 'admin', access=ORIGINS[origin])
    try:
        return tools.execute(user, name, values)
    except ApprovalNeeded as exc:
        tools.decide(ADMIN, exc.approval['id'], True)
        return tools.execute(user, name, values)


@pytest.mark.parametrize('origin', ['eva', 'mcp', 'connector', 'api'])
def test_eva_tools_mcp_and_the_connector_never_reach_the_session(app, origin):
    admin = signed(app)
    assert admin('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': 'mcp.allow_writes', 'value': True}]})[0] == 200
    assert run_tool(app, origin, 'call_service', {'service': 'test.session_probe', 'arguments': {}}) == {'session': 403}
    assert run_tool(app, origin, 'run_report', {'report': 'SessionReport'})['rows'] == [{'session': '403'}]
    # An action they may run still runs the app's own handler, which alone gets its transaction session.
    stock(app)
    result = run_tool(app, origin, 'run_action', {'model': 'transfer', 'id': transfer(app), 'action': 'probe'})
    assert result['_outcome'] == {'rows': 1}


def test_a_scheduled_eva_task_cannot_even_ask(app):
    with pytest.raises(ConnectorError, match='needs approval'):
        app.business.tools.execute(User(1, 'admin', 'admin', access=ORIGINS['schedule']), 'call_service',
                                   {'service': 'test.session_probe', 'arguments': {}})
    assert run_tool(app, 'schedule', 'run_report', {'report': 'SessionReport'})['rows'] == [{'session': '403'}]
