"""Values a move carries for the fields its target state needs, and remarks on application-only moves."""

import pytest

from evlet import Decimal, Model, Rule, State, Text, ValidationError
from evlet.activity import entries
from evlet.calc import F
from support_states import ADMIN, ALL, move, schema_model, signed, template

Step, Move = State.Step, State.Move
NOT_TAKEN = 'This move does not take this value'


class Ticket(Model):
    permissions = {**ALL, 'editor': Rule(('read', 'create', 'update'), write_fields=('title', 'note'))}
    title = Text(default='')
    reason = Text(applies_when=F('docstate') == 'closed', required_when=F('docstate') == 'closed', versioned=False)
    note = Text(applies_when=F('docstate') == 'closed')
    docstate = State(Step('open'), Step('closed', lock=True),
                     rules=(Move('open', 'closed', 'Close', key='closed'), Move('closed', 'open', 'Reopen', key='open')))


class Case(Model):
    permissions = {**ALL, 'viewer': Rule(('read', 'update'), read_fields=('title', 'note'), write_fields=('title', 'note')),
                   'editor': Rule(('read', 'update'), read_fields=('title', 'docstate', 'note'), write_fields=('title', 'note'))}
    title = Text(default='')
    note = Text(applies_when=F('docstate') == 'closed')
    secret = Text(applies_when=F('docstate') == 'closed')
    docstate = State(Step('open'), Step('closed'), Step('gone'),
                     rules=(Move('open', 'closed', 'Close', key='closed', by=('admin', 'editor', 'viewer')),))


class Fee(Model):
    permissions = ALL
    amount = Decimal(default=1)
    double = Decimal(applies_when=F('docstate') == 'done', locked_when=F('amount') == 1)
    docstate = State(Step('new'), Step('done'), rules=(Move('new', 'done', 'Done', key='done'),))


class Delivery(Model):
    permissions = ALL
    title = Text(default='Delivery')
    docstate = State(Step('dispatched'), Step('posted'), Step('back'), rules=(
        Move('dispatched', 'posted', key='to_all', by=()),
        Move('posted', 'dispatched', key='undo', by=(), remark='required'),
        Move('posted', 'back', key='turn_back', by=(), remark='optional')))


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, Ticket, Case, Fee, Delivery, users=('editor', 'viewer'))


@pytest.fixture
def app(built, tmp_path):
    with built.open(tmp_path) as app:
        yield app


def new(c, name, body=None):
    return f"/api/{name}/{c('POST', f'/api/{name}', body or {})[1]['id']}"


def test_a_move_asks_for_the_fields_its_target_state_needs(app):
    c = signed(app)
    url = new(c, 'ticket', {'title': 'Printer'})
    # Only moves that ask for something list `asks`.
    assert {rule['to']: rule.get('asks') for rule in schema_model(c, 'ticket')['state']['rules']} == {'closed': ['reason', 'note'], 'open': None}
    assert c('GET', url)[1]['_moves'] == [{'key': 'closed', 'to': 'closed', 'label': 'Close', 'allowed': True, 'asks': ['reason', 'note']}]
    # The required value is checked with the move, and a failed move changes nothing.
    status, body, _ = move(c, url, 'closed')
    assert status == 422 and body['fields'] == {'reason': 'This field is required'}
    assert c('GET', url)[1]['docstate'] == 'open'
    # Values the move does not ask for are refused.
    status, body, _ = move(c, url, 'closed', {'reason': 'Fixed', 'title': 'Renamed'})
    assert status == 422 and body['fields'] == {'title': NOT_TAKEN}
    status, closed, _ = move(c, url, 'closed', {'reason': 'Fixed', 'note': 'New toner'})
    assert status == 200 and (closed['docstate'], closed['reason'], closed['note'], closed['title']) == ('closed', 'Fixed', 'New toner', 'Printer')
    # Reopening asks for nothing, so a value is refused; the reason stops applying and is cleared.
    assert move(c, url, 'open', {'reason': 'x'})[1]['fields'] == {'reason': NOT_TAKEN}
    reopened = move(c, url, 'open')[1]
    assert (reopened['docstate'], reopened['reason'], reopened['_moves'][0]['asks']) == ('open', None, ['reason', 'note'])


def test_a_move_asks_only_for_fields_the_role_may_write(app):
    editor = signed(app, 'editor')
    url = new(signed(app), 'ticket', {'title': 'Desk'})
    assert editor('GET', url)[1]['_moves'][0]['asks'] == ['note']
    # An asked field the role can read but not write is refused by name; an unknown key gets a form error.
    for key, error in (('reason', 'reason'), ('bogus', '_form')):
        assert move(editor, url, 'closed', {key: 'x'})[:2] == (422, {'error': 'Validation failed', 'fields': {error: NOT_TAKEN}})


def test_context_move_takes_values(app):
    record = signed(app)('POST', '/api/ticket', {'title': 'Chair'})[1]['id']
    with app.business.context(ADMIN) as context:
        with pytest.raises(ValidationError):
            context.move(Ticket, record, 'closed')
        assert context.move(Ticket, record, 'closed', reason='Replaced')['reason'] == 'Replaced'


def test_move_checks_come_before_the_values_so_values_reveal_no_moves(app):
    c, viewer, editor = signed(app), signed(app, 'viewer'), signed(app, 'editor')
    url = new(c, 'case', {'title': 'A'})
    # Unknown targets and missing moves answer as they do without values.
    for target in ('nowhere', 'gone'):
        assert move(c, url, target, {'note': 'x'})[:2] == (404, {'error': 'Move not found'})
        # A role that cannot read the State gets one answer for every refused move, values or not.
        assert move(viewer, url, target, {'note': 'x'})[:2] == (409, {'error': 'This record has no such move now'})
    # A hidden asked field is refused like an unknown key, so its name is not confirmed.
    assert editor('GET', url)[1]['_moves'][0]['asks'] == ['note']
    for key in ('secret', 'bogus'):
        assert move(editor, url, 'closed', {key: 'x'})[:2] == (422, {'error': 'Validation failed', 'fields': {'_form': NOT_TAKEN}})
    assert c('GET', url)[1]['docstate'] == 'open'
    status, body, _ = move(viewer, url, 'closed', {'note': 'Done'})
    assert status == 200 and body['note'] == 'Done'


def test_a_move_does_not_ask_for_a_field_locked_on_the_record(app):
    c = signed(app)
    locked, open_ = new(c, 'fee'), new(c, 'fee', {'amount': 2})
    assert c('GET', locked)[1]['_moves'] == [{'key': 'done', 'to': 'done', 'label': 'Done', 'allowed': True}]
    assert c('GET', open_)[1]['_moves'][0]['asks'] == ['double']
    assert move(c, locked, 'done')[0] == 200
    status, body, _ = move(c, open_, 'done', {'double': 4})
    assert status == 200 and float(body['double']) == 4


def test_code_gives_an_application_move_a_remark_and_the_activity_keeps_it(app):
    with app.business.context(ADMIN) as context:
        record = context.create(Delivery)
        context.move(Delivery, record.id, 'to_all', remark='All 5 arrived')
    with pytest.raises(ValidationError, match='needs a remark'):
        with app.business.context(ADMIN) as context:
            context.move(Delivery, record.id, 'undo')
    with app.business.context(ADMIN) as context:
        context.move(Delivery, record.id, 'undo', remark='Receipt entered twice')
        context.move(Delivery, record.id, 'to_all')
        context.move(Delivery, record.id, 'turn_back', remark='Refused at the door')
    with app.business.context(ADMIN) as context:
        moved = [(entry['rule'], entry.get('remark')) for entry in entries(context, Delivery, record.id)['items'] if entry['kind'] == 'moved']
    assert moved[::-1] == [('to_all', 'All 5 arrived'), ('undo', 'Receipt entered twice'), ('to_all', None),
                           ('turn_back', 'Refused at the door')]
