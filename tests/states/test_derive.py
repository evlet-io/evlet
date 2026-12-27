"""derive(): stored values formulas cannot express, set between the formulas on every save and preview; and hooks refusing a final move."""

from decimal import Decimal as D

import pytest

from evlet import Boolean, Child, Decimal, Integer, Link, Model, Rule, State, Table, Text, ValidationError, state
from evlet.auth import KeyAccess, User
from evlet.calc import coalesce, parent
from evlet.connector import ConnectorError
from evlet.tools import ApprovalNeeded
from support_states import ADMIN, move, patch, schema_model, signed, template

FULL = {'admin': Rule(('read', 'create', 'update', 'delete'))}
DERIVED_WRITE = 'DERIVED_FIELD_WRITE: this value is set by the record'
SEEN, MISBEHAVE = [], set()


class Plan(Model):
    """A linked record derive() reads through the read-only session: how many parts to split into."""
    permissions = FULL
    label = Text(max_length=40, default='plan')
    parts = Integer(default=2)


class Trip(Model):
    permissions = FULL

    class Meta:
        calculation_language = 'finite-v1'

    class Stop(Child):
        place = Text(max_length=40, required=True)
        minutes = Integer(default=0)

    class PlaceTotal(Child):
        place = Text(max_length=40)
        stops = Integer(default=0)
        minutes = Decimal(scale=2)
        note = Text(max_length=40, default='derived')

    class Share(Child):
        amount = Decimal(scale=2)
        remainder = Boolean(default=False)

    title_text = Text(max_length=40, default='trip')
    remarks = Text(max_length=40, default='', versioned=False)
    plan = Link(Plan)
    amount = Decimal(scale=2, default=0)
    stops = Table(Stop)
    places = Table(PlaceTotal, derived=True)
    place_count = Integer(derived=True)
    longest = Decimal(scale=2, derived=True)
    shares = Table(Share, derived=True)
    # A calculation over rows derive() built: it runs after derive().
    total_minutes = Decimal(scale=2, compute=places.sum('minutes'))
    docstate = State(
        State.Step('open'), State.Step('closed', lock=True), State.Step('cancelled', lock=True, final=True),
        State.Step('void', lock=True, final=True),
        rules=(
            State.Move('open', 'closed', 'Close', key='closed'),
            State.Move(('open', 'closed'), 'cancelled', 'Cancel', key='cancelled'),
            State.Move('closed', 'void', 'Void', key='void', by=('admin',), remark='required'),
        ), default='open')

    def derive(self):
        session = self.context.session
        SEEN.append({'create': hasattr(session, 'create'), 'connection': hasattr(session, 'connection'), 'readonly': self.context.readonly})
        if 'field' in MISBEHAVE:
            self.amount = 1
        if 'refuse' in MISBEHAVE:
            raise ValidationError({'amount': 'Refused by derive'})
        totals = {}
        for stop in self.stops:
            count, minutes = totals.get(stop.place, (0, 0))
            totals[stop.place] = (count + 1, minutes + (stop.minutes or 0))
        # Strings on purpose: what derive() sets is cleaned like caller input.
        self.places = [{'place': place, 'stops': count, 'minutes': f'{minutes}.00'} for place, (count, minutes) in sorted(totals.items())]
        self.place_count = len(totals)
        self.longest = f'{max((stop.minutes or 0 for stop in self.stops), default=0)}.5'
        if 'precise' in MISBEHAVE:
            # More decimal places than the fields allow, and a fraction for an Integer: refused like caller input.
            self.longest = D(1) / D(3)
            self.place_count = D('2.5')
            self.places = [{'place': place, 'stops': count, 'minutes': D('1.005')} for place, (count, _) in sorted(totals.items())]
        shares = []
        if self.plan is not None:
            plan = session.get(Plan, self.plan)
            part = (self.amount / plan.parts).quantize(D('0.01'), rounding='ROUND_DOWN')
            shares = [{'amount': part} for _ in range(plan.parts - 1)]
            shares.append({'amount': self.amount - part * (plan.parts - 1), 'remainder': True})
        self.shares = shares

    @state('cancelled', 'void')
    def check_dependents(self):
        SEEN.append({'close': self.docstate})
        legs = self.context.session.list(Leg, filters={'trip': self.id, 'docstate__in': ['open']}, order_by=('id',))
        if legs:
            raise ValidationError({'_form': 'Cancel the later documents first: ' + ', '.join(leg.label for leg in legs)})


class Leg(Model):
    """A record that depends on a trip while it is open."""
    permissions = FULL
    label = Text(max_length=40, required=True)
    trip = Link(Trip)
    docstate = State(State.Step('open'), State.Step('cancelled', final=True),
                     rules=(State.Move('open', 'cancelled', 'Cancel', key='cancelled'),), default='open')


class Factor(Model):
    permissions = FULL
    origin = Text(max_length=10, required=True)
    target = Text(max_length=10, required=True)
    factor = Decimal(scale=4, required=True)


class Sheet(Model):
    """People edit the lines; derive() sets each line's net and converted values."""
    permissions = FULL

    class Meta:
        calculation_language = 'finite-v1'

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        price = Decimal(scale=2, default=0)
        discount = Decimal(scale=4, default=0)
        unit = Text(max_length=10, default='a')
        net = Decimal(scale=4, derived=True)
        converted = Decimal(scale=4, derived=True)

    decimals = Integer(default=2, minimum=0, maximum=4)
    target = Text(max_length=10, default='b')
    lines = Table(Line)
    # Reads the derived row field, so derive() ran first.
    total = Decimal(scale=4, compute=lines.sum('net'))

    def derive(self):
        if 'rows' in MISBEHAVE:
            self.lines = []
        if 'append' in MISBEHAVE:
            self.lines.append(self.lines[0])
        step = D(10) ** -self.decimals
        for line in self.lines:
            net = ((line.qty or 0) * (line.price or 0) * (1 - (line.discount or 0))).quantize(step)
            line.net = str(net)
            found = self.context.session.list(Factor, filters={'origin': line.unit, 'target': self.target}, limit=1)
            line.converted = net * found[0].factor if found else None


def vat_summary(document):
    """One tax line per VAT rate from the formula amounts of the lines; a discount above 100."""
    SEEN.append(document.subtotal)
    bases = {}
    for line in document.lines:
        bases[line.vat] = bases.get(line.vat, D(0)) + line.amount
    document.tax_lines = [{'vat': vat, 'base': base, 'tax': (base * vat).quantize(D('0.01'))} for vat, base in sorted(bases.items())]
    document.line_count = len(document.lines)
    document.discount = D(10) if document.subtotal > 100 else D(0)
    if 'circle' in MISBEHAVE:
        document.discount = document.total


class Invoice(Model):
    permissions = FULL

    class Meta:
        calculation_language = 'finite-v1'

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Decimal(scale=2, default=0)
        vat = Decimal(scale=2, default='0.05')
        amount = Decimal(scale=2, compute=qty * rate)

    class TaxLine(Child):
        vat = Decimal(scale=2)
        base = Decimal(scale=2)
        tax = Decimal(scale=2)

    lines = Table(Line)
    tax_lines = Table(TaxLine, derived=True)
    line_count = Integer(derived=True)
    discount = Decimal(scale=2, derived=True)
    subtotal = Decimal(scale=2, compute=lines.sum('amount'))
    tax_total = Decimal(scale=2, compute=tax_lines.sum('tax'))
    total = Decimal(scale=2, compute=subtotal + tax_total - discount)

    derive = vat_summary


class Bill(Model):
    """The same document with legacy string formulas."""
    permissions = FULL

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Decimal(scale=2, default=0)
        vat = Decimal(scale=2, default='0.05')
        amount = Decimal(scale=2, compute='qty * rate')

    class TaxLine(Child):
        vat = Decimal(scale=2)
        base = Decimal(scale=2)
        tax = Decimal(scale=2)

    lines = Table(Line)
    tax_lines = Table(TaxLine, derived=True)
    line_count = Integer(derived=True)
    discount = Decimal(scale=2, derived=True)
    subtotal = Decimal(scale=2, compute='sum(lines.amount)')
    tax_total = Decimal(scale=2, compute='sum(tax_lines.tax)')
    total = Decimal(scale=2, compute='subtotal + tax_total - discount')

    derive = vat_summary


class Exchange(Model):
    """derive() fills a rate on each line people edit; a formula multiplies by it, and derive() reads the amount."""
    permissions = FULL

    class Meta:
        calculation_language = 'finite-v1'

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Decimal(scale=2, default=0)
        amount = Decimal(scale=2, compute=qty * rate)
        rate_aed = Decimal(scale=6, derived=True)
        amount_aed = Decimal(scale=2, compute=amount * rate_aed)

    lines = Table(Line)
    total_aed = Decimal(scale=2, compute=lines.sum('amount_aed'))

    def derive(self):
        for line in self.lines:
            # A volume rate: larger amounts convert at a better rate, which no formula here can look up.
            line.rate_aed = D('3.6725') if line.amount < 1000 else D('3.6800')
            if 'circle' in MISBEHAVE:
                line.amount_aed


class Quote(Model):
    """A line's typed rate applies only under a basis derive() sets; derive() still reads it."""
    permissions = FULL

    class Meta:
        calculation_language = 'finite-v1'

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        typed_rate = Decimal(scale=2, applies_when=parent.pricing_basis == 'manual')
        rate = Decimal(scale=2, derived=True)
        amount = Decimal(scale=2, compute=qty * rate)
        typed_amount = Decimal(scale=2, compute=qty * coalesce(typed_rate, 0))

    lines = Table(Line)
    manual = Boolean(default=False)
    pricing_basis = Text(derived=True)

    def derive(self):
        self.pricing_basis = 'manual' if self.manual else 'standard'
        for line in self.lines:
            line.rate = line.typed_rate if self.pricing_basis == 'manual' and line.typed_rate is not None else D('5.00')
            if 'circle' in MISBEHAVE:
                line.typed_amount


def seed(app):
    with app.database.transaction() as tx:
        tx.create(Factor, origin='a', target='b', factor=D('1.5'))


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    return template(tmp_path_factory, Plan, Trip, Leg, Factor, Sheet, Invoice, Bill, Exchange, Quote, seed=seed)


@pytest.fixture
def app(built, tmp_path):
    SEEN.clear()
    MISBEHAVE.clear()
    with built.open(tmp_path) as app:
        yield app


STOPS = [{'place': 'north', 'minutes': 10}, {'place': 'south', 'minutes': 5}, {'place': 'north', 'minutes': 20}]


def create(app, **values):
    status, body, _ = signed(app)('POST', '/api/trip', {'children': {'stops': STOPS}, **values})
    assert status == 201, body
    return body


def edit(app, model, record_id, body):
    return patch(signed(app), f'/api/{model}/{record_id}', body)


def go(app, model, record_id, to, body=None):
    return move(signed(app), f'/api/{model}/{record_id}', to, body)


def preview(app, model, body):
    return signed(app)('POST', f'/api/_draft/{model}', body)


def places(body):
    return [(row['place'], row['stops'], row['minutes'], row['note']) for row in body['children']['places']]


def test_derived_rows_and_fields_are_cleaned_calculated_and_returned_on_save(app):
    body = create(app)
    # One row per distinct place, built from the other Table, with its declared default and cleaned Decimals.
    assert places(body) == [('north', 2, '30.00', 'derived'), ('south', 1, '5.00', 'derived')]
    assert body['place_count'] == 2 and body['longest'] == '20.50'
    # The calculation reads the derived rows, so derive() ran first.
    assert body['total_minutes'] == '35.00'
    with app.database.transaction() as tx:
        saved = tx.get(Trip, body['id'])
        assert saved.longest == D('20.50') and saved.total_minutes == D('35.00')
    # derive() saw a read-only context and a session with no write methods.
    assert SEEN[0] == {'create': False, 'connection': False, 'readonly': True}


def test_rows_built_from_a_linked_record_with_a_remainder_row(app):
    status, plan, _ = signed(app)('POST', '/api/plan', {'parts': 3})
    assert status == 201, plan
    body = create(app, plan=plan['id'], amount='100.00')
    assert [(row['amount'], row['remainder']) for row in body['children']['shares']] == [('33.33', False), ('33.33', False), ('33.34', True)]
    # The rows follow the linked record on the next save.
    assert edit(app, 'plan', plan['id'], {'parts': 2})[0] == 200
    status, body, _ = edit(app, 'trip', body['id'], {'amount': '10.01'})
    assert status == 200, body
    assert [(row['amount'], row['remainder']) for row in body['children']['shares']] == [('5.00', False), ('5.01', True)]


def test_derived_rows_keep_their_ids_when_they_come_out_the_same(app):
    body = create(app)
    ids = [row['id'] for row in body['children']['places']]
    stop = body['children']['stops'][1]['id']
    status, after, _ = edit(app, 'trip', body['id'], {'children': {'stops': {'update': [{'id': stop, 'minutes': 7}]}}})
    assert status == 200, after
    assert [row['id'] for row in after['children']['places']] == ids
    assert places(after)[1] == ('south', 1, '7.00', 'derived') and after['total_minutes'] == '37.00'
    # A new place adds a row; the others keep theirs.
    status, after, _ = edit(app, 'trip', body['id'], {'children': {'stops': {'create': [{'_key': 'n1', 'place': 'east', 'minutes': 1}]}}})
    assert status == 200, after
    assert [row['place'] for row in after['children']['places']] == ['east', 'north', 'south']
    assert len({row['id'] for row in after['children']['places']} & set(ids)) == 2


def test_a_preview_runs_derive_before_its_calculations(app):
    status, body, _ = preview(app, 'trip', {'values': {'children': {'stops': STOPS}}})
    assert status == 200 and body['errors'] == {}, body
    values = body['values']
    assert [(row['place'], row['minutes']) for row in values['children']['places']] == [('north', '30.00'), ('south', '5.00')]
    assert (values['place_count'], values['longest'], values['total_minutes']) == (2, '20.50', '35.00')
    with app.database.transaction() as tx:
        assert tx.count(Trip) == 0


def test_a_value_its_field_refuses_reads_as_empty_in_derive(app):
    """Half-typed numbers reach every preview: derive() must see None, never the raw text, and a save still says 422."""
    c = signed(app)
    body = {'children': {'stops': [{'_key': 'a', 'place': 'A', 'minutes': '7x'}, {'_key': 'b', 'place': 'A', 'minutes': 5}]}}
    status, draft, _ = c('POST', '/api/_draft/trip', {'values': body})
    assert status == 200 and set(draft['errors']) == {'stops.a.minutes'}
    assert draft['values']['total_minutes'] == '5.00'
    status, answer, _ = c('POST', '/api/trip', body)
    assert status == 422 and 'stops.a.minutes' in answer['fields']


def test_derived_values_with_more_decimal_places_than_the_field_allows_are_field_errors(app):
    saved = create(app)
    row = saved['children']['places'][0]['id']
    MISBEHAVE.add('precise')
    expected = {'longest': 'Use at most 2 decimal places', 'place_count': 'Expected an integer'}
    status, body, _ = signed(app)('POST', '/api/trip', {'children': {'stops': STOPS}})
    assert status == 422 and {key: body['fields'][key] for key in expected} == expected
    assert any(key.startswith('places.') and key.endswith('.minutes') for key in body['fields'])
    # A preview reports the same errors and shows the refused values as empty, never a 500.
    status, body, _ = preview(app, 'trip', {'values': {'children': {'stops': STOPS}}})
    assert status == 200 and {key: body['errors'][key] for key in expected} == expected, body
    assert body['values']['longest'] is None and body['values']['place_count'] is None
    # On a saved record the error on a rebuilt row is keyed by the saved row the preview shows.
    status, body, _ = preview(app, 'trip', {'id': saved['id'], 'values': {}})
    assert status == 200 and body['errors'][f'places.{row}.minutes'] == 'Use at most 2 decimal places', body
    assert body['values']['children']['places'][0]['id'] == row and body['values']['children']['places'][0]['minutes'] is None
    status, body, _ = edit(app, 'trip', saved['id'], {'title_text': 'changed'})
    assert status == 422 and body['fields'][f'places.{row}.minutes'] == 'Use at most 2 decimal places'
    assert signed(app)('GET', f"/api/trip/{saved['id']}")[1]['longest'] == '20.50'


def test_a_locked_record_keeps_its_derived_values(app):
    body = create(app)
    assert go(app, 'trip', body['id'], 'closed')[0] == 200
    calls = len(SEEN)
    # An ordinary write on a locked record keeps its saved results and its derived values: derive() does not run.
    status, after, _ = edit(app, 'trip', body['id'], {'remarks': 'noted'})
    assert status == 200 and len(SEEN) == calls
    assert after['place_count'] == 2 and places(after) == places(body)


def test_a_validation_error_from_derive_refuses_the_save_and_writes_nothing(app):
    body = create(app)
    MISBEHAVE.add('refuse')
    status, refused, _ = edit(app, 'trip', body['id'], {'title_text': 'changed'})
    assert status == 422 and refused['fields'] == {'amount': 'Refused by derive'}
    status, shown, _ = preview(app, 'trip', {'id': body['id'], 'values': {}})
    assert status == 200 and shown['errors'] == {'amount': 'Refused by derive'}
    assert signed(app)('GET', f"/api/trip/{body['id']}")[1]['title_text'] == 'trip'


@pytest.mark.parametrize('misbehave, model, values', [
    ('field', Trip, {}),
    ('rows', Sheet, {'children': {'lines': [{'qty': '1'}]}}),
    ('append', Sheet, {'children': {'lines': [{'qty': '1'}]}}),
])
def test_derive_sets_only_what_is_declared_derived(app, misbehave, model, values):
    MISBEHAVE.add(misbehave)
    with app.business.context(ADMIN) as context, pytest.raises(AttributeError):
        context.create(model, **values)
    with app.database.transaction() as tx:
        assert tx.count(model) == 0


def test_clients_and_python_callers_cannot_write_derived_fields_or_tables(app):
    c = signed(app)
    status, body, _ = c('POST', '/api/trip', {'place_count': 5})
    assert status == 422 and body['fields'] == {'place_count': DERIVED_WRITE}
    status, body, _ = c('POST', '/api/trip', {'children': {'places': [{'place': 'x'}]}})
    assert status == 422 and set(body['fields']) == {'places'}
    saved = create(app)
    row = saved['children']['places'][0]['id']
    status, body, _ = edit(app, 'trip', saved['id'], {'children': {'places': {'update': [{'id': row, 'stops': 9}]}}})
    assert status == 422 and set(body['fields']) == {'places'}
    with app.business.context(ADMIN) as context, pytest.raises(ValidationError) as caught:
        context.update(Trip, saved['id'], longest='1.00')
    assert caught.value.errors == {'longest': DERIVED_WRITE}


def test_the_schema_marks_derived_fields_and_tables_read_only(app):
    trip = schema_model(signed(app), 'trip')
    children = {child['name']: child for child in trip['children']}
    assert children['places'].get('read_only') is True and children['shares'].get('read_only') is True
    assert 'read_only' not in children['stops']
    fields = {field['name']: field for field in trip['fields']}
    assert fields['place_count']['read_only'] is True and fields['longest']['read_only'] is True and fields['amount']['read_only'] is False
    # The form previews these on the server when the person pauses, so they show before the save.
    assert trip['derives'] == ['place_count', 'longest', 'places', 'shares']


# A hook refusing a move into a final state while other records depend on it

def leg(app, trip_id, label='L-2'):
    status, body, _ = signed(app)('POST', '/api/leg', {'label': label, 'trip': trip_id})
    assert status == 201, body
    return body['id']


def activity_count(app):
    with app.database.transaction() as tx:
        return tx.connection.execute('SELECT count(*) FROM evlet_activity').fetchone()[0]


def test_a_move_into_a_final_state_is_refused_while_records_depend_on_it(app):
    trip = create(app)['id']
    first = leg(app, trip)
    entries = activity_count(app)
    status, body, _ = go(app, 'trip', trip, 'cancelled')
    assert status == 422 and body['fields'] == {'_form': 'Cancel the later documents first: L-2'}
    assert signed(app)('GET', f'/api/trip/{trip}')[1]['docstate'] == 'open' and activity_count(app) == entries
    assert SEEN[-1] == {'close': 'cancelled'}
    # A move into a state that is not final does not ask.
    asked = [item for item in SEEN if 'close' in item]
    assert go(app, 'trip', trip, 'closed')[0] == 200
    assert [item for item in SEEN if 'close' in item] == asked
    # The void move asks too.
    status, body, _ = go(app, 'trip', trip, 'void', {'remark': 'mistake'})
    assert status == 422 and body['fields'] == {'_form': 'Cancel the later documents first: L-2'} and SEEN[-1]['close'] == 'void'
    # Once the dependent record is cancelled, the trip may close for good.
    assert go(app, 'leg', first, 'cancelled')[0] == 200
    status, body, _ = go(app, 'trip', trip, 'cancelled')
    assert status == 200 and body['docstate'] == 'cancelled'


def test_python_and_tool_callers_are_refused_the_same_way(app):
    trip = create(app)['id']
    leg(app, trip)
    with app.business.context(ADMIN) as context:
        with pytest.raises(ValidationError, match='later documents first'):
            context.move(Trip, trip, 'cancelled')
        # The context carries on: nothing was written by the refused change.
        assert context.get(Trip, trip).docstate == 'open'
    changes = {'changes': [{'kind': 'setting', 'key': 'mcp.allow_writes', 'value': True}]}
    assert signed(app)('POST', '/api/_controls/overrides', changes)[0] == 200
    tools = app.business.tools
    mcp = User(1, 'admin', 'admin', access=KeyAccess(True, None, None, 7))
    arguments = {'model': 'trip', 'id': trip, 'rule': 'cancelled'}
    with pytest.raises(ConnectorError) as caught:
        try:
            tools.execute(mcp, 'change_state', arguments)
        except ApprovalNeeded as exc:
            tools.decide(ADMIN, exc.approval['id'], True)
            tools.execute(mcp, 'change_state', arguments)
    assert caught.value.status == 422 and caught.value.fields == {'_form': 'Cancel the later documents first: L-2'}
    with app.database.transaction() as tx:
        assert tx.get(Trip, trip).docstate == 'open'


# Derived fields on the rows of a Table callers edit

LINES = [{'_key': 'a', 'qty': '3', 'price': '10.00', 'discount': '0.1', 'unit': 'a'},
         {'_key': 'b', 'qty': '1', 'price': '2.50', 'unit': 'c'}]


def nets(body):
    return [(row['net'], row['converted']) for row in body['children']['lines']]


def test_derived_row_fields_are_set_cleaned_calculated_and_returned(app):
    status, body, _ = signed(app)('POST', '/api/sheet', {'decimals': 1, 'children': {'lines': LINES}})
    assert status == 201, body
    # net = qty x price x (1 - discount), rounded to the record's decimals; converted through the factor table.
    assert nets(body) == [('27.0000', '40.5000'), ('2.5000', None)] and body['total'] == '29.5000'
    # Editing a line recalculates its derived values; the rows stay the caller's.
    line = body['children']['lines'][1]['id']
    status, after, _ = edit(app, 'sheet', body['id'], {'decimals': 2, 'children': {'lines': {'update': [{'id': line, 'price': '2.55', 'unit': 'a'}]}}})
    assert status == 200, after
    assert nets(after) == [('27.0000', '40.5000'), ('2.5500', '3.8250')] and after['total'] == '29.5500'
    assert [row['id'] for row in after['children']['lines']] == [row['id'] for row in body['children']['lines']]
    with app.database.transaction() as tx:
        # Stored exactly, as scaled integers (scale 4).
        assert [row[0] for row in tx.connection.execute('SELECT net FROM sheet_lines ORDER BY "evlet_position"')] == [270000, 25500]
    # A preview sets them too.
    status, shown, _ = preview(app, 'sheet', {'values': {'children': {'lines': LINES}}})
    assert status == 200 and shown['errors'] == {}, shown
    assert nets(shown['values']) == [('27.0000', '40.5000'), ('2.5000', None)] and shown['values']['total'] == '29.5000'


def test_callers_cannot_write_derived_row_fields(app):
    c = signed(app)
    status, body, _ = c('POST', '/api/sheet', {'children': {'lines': [{'_key': 'a', 'qty': '1', 'net': '5'}]}})
    assert status == 422 and body['fields'] == {'lines.net': DERIVED_WRITE}
    saved = c('POST', '/api/sheet', {'children': {'lines': LINES}})[1]
    line = saved['children']['lines'][0]['id']
    status, body, _ = edit(app, 'sheet', saved['id'], {'children': {'lines': {'update': [{'id': line, 'converted': '1'}]}}})
    assert status == 422 and body['fields'] == {'lines.converted': DERIVED_WRITE}
    with app.business.context(ADMIN) as context, pytest.raises(ValidationError) as caught:
        context.update(Sheet, saved['id'], children={'lines': {'create': [{'_key': 'n', 'net': '1'}]}})
    assert caught.value.errors == {'lines.net': DERIVED_WRITE}
    # The schema marks them read only on the row; the Table itself stays editable.
    schema = c('GET', '/api/schema')[1]
    child = next(model for model in schema['models'] if model['name'] == 'sheet')['children'][0]
    assert 'read_only' not in child
    row = next(model for model in schema['models'] if model['name'] == child['model'])
    assert {field['name']: field['read_only'] for field in row['fields'] if field['name'] in ('qty', 'net', 'converted')} == {
        'qty': False, 'net': True, 'converted': True}


# derive() runs between the formulas

TAX_LINES = [{'_key': 'a', 'qty': '2', 'rate': '30.00'}, {'_key': 'b', 'qty': '1', 'rate': '10.00', 'vat': '0'},
             {'_key': 'c', 'qty': '4', 'rate': '5.00'}]


def summary(body):
    return [(row['vat'], row['base'], row['tax']) for row in body['children']['tax_lines']]


@pytest.mark.parametrize('name', ['invoice', 'bill'])
def test_derive_builds_a_vat_summary_from_formula_amounts(app, name):
    status, body, _ = signed(app)('POST', f'/api/{name}', {'children': {'lines': TAX_LINES}})
    assert status == 201, body
    # derive() saw the line amounts and the subtotal of this write; tax_total and total read what it built.
    assert SEEN == [D('90.00')]
    assert summary(body) == [('0.00', '10.00', '0.00'), ('0.05', '80.00', '4.00')]
    assert (body['subtotal'], body['tax_total'], body['discount'], body['total'], body['line_count']) == ('90.00', '4.00', '0.00', '94.00', 3)
    # Editing a line's qty: the new amount reaches derive(), and the formulas after it follow.
    line = body['children']['lines'][0]['id']
    status, after, _ = edit(app, name, body['id'], {'children': {'lines': {'update': [{'id': line, 'qty': '3'}]}}})
    assert status == 200, after
    assert SEEN[-1] == D('120.00')
    assert summary(after) == [('0.00', '10.00', '0.00'), ('0.05', '110.00', '5.50')]
    assert (after['subtotal'], after['tax_total'], after['discount'], after['total']) == ('120.00', '5.50', '10.00', '115.50')
    # A rebuilt row keeps the id of the saved row it replaces.
    assert [row['id'] for row in after['children']['tax_lines']] == [row['id'] for row in body['children']['tax_lines']]
    # The preview runs in the same order.
    status, shown, _ = preview(app, name, {'values': {'children': {'lines': TAX_LINES[:1]}}})
    assert status == 200 and shown['errors'] == {}, shown
    assert summary(shown['values']) == [('0.05', '60.00', '3.00')]
    assert (shown['values']['subtotal'], shown['values']['tax_total'], shown['values']['total']) == ('60.00', '3.00', '63.00')


@pytest.mark.parametrize('model, values, message', [
    (Invoice, {'children': {'lines': TAX_LINES}}, 'read total, which depends on discount'),
    (Bill, {'children': {'lines': TAX_LINES}}, 'read total, which depends on discount'),
    (Exchange, {'children': {'lines': [{'qty': '1'}]}}, 'read lines.amount_aed, which depends on lines.rate_aed'),
    (Quote, {'manual': True, 'children': {'lines': [{'typed_rate': '7.00'}]}}, 'read lines.typed_amount, which depends on pricing_basis'),
])
def test_reading_a_formula_that_depends_on_a_derived_value_is_an_error(app, model, values, message):
    MISBEHAVE.add('circle')
    with app.business.context(ADMIN) as context, pytest.raises(AttributeError, match=rf'derive\(\) {message} that derive\(\) sets'):
        context.create(model, **values)
    with app.database.transaction() as tx:
        assert tx.count(model) == 0


def test_a_derived_row_field_on_a_table_people_edit(app):
    status, body, _ = signed(app)('POST', '/api/exchange', {'children': {'lines': [{'qty': '2', 'rate': '10.00'}, {'qty': '1', 'rate': '1000.00'}]}})
    assert status == 201, body
    rows = [(row['amount'], row['rate_aed'], row['amount_aed']) for row in body['children']['lines']]
    assert rows == [('20.00', '3.672500', '73.45'), ('1000.00', '3.680000', '3680.00')] and body['total_aed'] == '3753.45'


def test_the_split_around_derive_is_cached_per_model(app):
    registry = app.business.registry
    before, after = registry.derive_split(Invoice)
    assert registry.derive_split(Invoice) is registry.derive_split(Invoice)
    assert after == {'tax_total': 'tax_lines', 'total': 'discount'}
    assert {(tuple(field['path']), field['field']) for field in before['fields']} == {(('lines',), 'amount'), ((), 'subtotal')}
    keys, after = registry.derive_split(Bill)
    assert after == {'tax_total': 'tax_lines', 'total': 'discount'} and {'lines.amount', 'subtotal'} <= set(keys)
    # A formula over a field whose rule waits on derive() runs after it; the field itself does not.
    _, blocked = registry.derive_split(Quote)
    assert 'lines.typed_rate' not in blocked and blocked['lines.typed_amount'] == 'pricing_basis'


def test_derive_reads_a_field_whose_rule_waits_on_it(app):
    with app.business.context(ADMIN) as context:
        manual = context.create(Quote, manual=True, children={'lines': [{'qty': '2', 'typed_rate': '7.00'}]})
        standard = context.create(Quote, children={'lines': [{'qty': '2', 'typed_rate': '7.00'}]})
        manual, standard = context.get(Quote, manual.id), context.get(Quote, standard.id)
    line = manual.lines[0]
    assert (manual.pricing_basis, line.typed_rate, line.rate, line.amount, line.typed_amount) == \
        ('manual', D('7.00'), D('7.00'), D('14.00'), D('14.00'))
    # The rule applies after derive(): under the standard basis the typed rate is stored empty.
    line = standard.lines[0]
    assert (standard.pricing_basis, line.typed_rate, line.rate, line.amount, line.typed_amount) == \
        ('standard', None, D('5.00'), D('10.00'), D('0.00'))
