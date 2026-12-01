"""Declaring models: fields and defaults, reserved and unsafe names, the State field, layouts, registries and build steps."""

from decimal import Decimal

import pytest

from evlet import (Activity, AnyLink, Child, Currency, Integer, Model, Registry, Rule, Select, State, Table, Text, ValidationError,
                   models, release)
from evlet.ui.metadata import view_for
from examples.playground.models import Customer, Invoice, registry
from finite_fixtures import FiniteMeta

EVERYTHING = {'admin': Rule(('read', 'create', 'update', 'delete'))}
STEPS = (State.Step('open'), State.Step('done'))


def test_defaults_inheritance_and_serialization():
    class Named(Model):
        title = Text(required=True)

    class Product(Named):
        quantity = Integer(default=1, minimum=0)
        price = Currency(default="12.50")
        notes = Text(default=lambda: "New")

    item = Product(title="Notebook")
    assert item.price == Decimal("12.50")
    assert item.to_dict() == {"id": None, "title": "Notebook", "quantity": 1, "price": "12.50", "notes": "New", "name": None}
    with pytest.raises(AttributeError):
        item.title = "Changed"


@pytest.mark.parametrize("data, field", [
    ({}, "customer_name"), ({"customer_name": None}, "customer_name"), ({"customer_name": "  "}, "customer_name"),
    ({"customer_name": 12}, "customer_name"), ({"customer_name": "x" * 121}, "customer_name"),
    ({"customer_name": "A", "id": 8}, "id"), ({"customer_name": "A", "unknown": 1}, "unknown"),
    ({"customer_name": "\ud800"}, "customer_name"), ({"customer_name": "A", "self": 1}, "self"),
])
def test_a_record_names_each_invalid_field(data, field):
    with pytest.raises(ValidationError) as caught:
        Customer(**data)
    assert field in caught.value.errors


@pytest.mark.parametrize("value", [True, 1.1, "1", 2**63, -(2**63) - 1, -1])
def test_integers_are_whole_numbers_in_range(value):
    class Counter(Model):
        count = Integer(required=True, minimum=0)
    with pytest.raises(ValidationError):
        Counter(count=value)


# A Currency field keeps 6 places; its currency's own places are checked when the record is written.
@pytest.mark.parametrize("total", ["NaN", "Infinity", "sNaN", "garbage", "1.0000001", 1.2, True, "1e100", "-0.01", "0"])
def test_currency_refuses_invalid_or_lossy_values(total):
    with pytest.raises(ValidationError):
        Invoice(customer=1, reference="INV-1", total=total)


@pytest.mark.parametrize("customer", [0, True])
def test_a_link_refuses_zero_and_booleans(customer):
    with pytest.raises(ValidationError):
        Invoice(customer=customer, reference="INV-1", total="1.00")


def test_the_registry_is_explicit_and_its_schema_is_renderer_neutral():
    schema = registry.schema()
    assert schema["version"] == 1
    invoice = next(model for model in schema["models"] if model["name"] == "invoice")
    fields = {field["name"]: field for field in invoice["fields"]}
    assert fields["customer"]["target"] == "customer" and fields["total"]["type"] == "currency"
    assert "primevue" not in str(schema).lower()
    assert Registry(Customer).schema()["models"] == [schema["models"][0]]
    with pytest.raises(ValueError, match="not registered"):
        Registry(Invoice)
    with pytest.raises(ValueError, match="Duplicate"):
        Registry(Customer, Customer)

    class Unregistered(Model):
        pass
    with pytest.raises(ValueError, match="registry"):
        registry.name_for(Unregistered)


@pytest.mark.parametrize("name", ["id", "ID", "to_dict", "bad-name", "_private"])
def test_unsafe_or_reserved_field_names_are_refused(name):
    with pytest.raises(ValueError):
        type("Invalid", (Model,), {name: Text()})


@pytest.mark.parametrize("build", [
    lambda: Registry(Model), lambda: Registry(type("Schema", (Model,), {})), lambda: Registry(type("Bad-Name", (Model,), {})),
    lambda: type("Bad", (Model,), {"Name": Text(), "name": Text()}), lambda: type("Bad", (Customer,), {"name": "override"})])
def test_invalid_models_are_refused(build):
    with pytest.raises(ValueError):
        build()


def test_a_reserved_document_field_is_named():
    with pytest.raises(ValueError, match=r'Shipment\.source: "source" is reserved on documents.*rename the field'):
        type('Shipment', (Model,), {'permissions': EVERYTHING, 'source': Text(),
                                    'lines': Table(type('ShipmentLine', (Child,), {'qty': Integer()}))})
    with pytest.raises(ValueError, match=r'Shipment\.context, Shipment\.key: '):
        type('Shipment', (Model,), {'permissions': EVERYTHING, 'key': Text(), 'context': Text()})
    # A flat record may name an AnyLink field source: it has no dialog source to shadow.
    posting = type('Posting', (Model,), {'permissions': EVERYTHING, 'source': AnyLink(index=True)})
    assert 'source' in posting.__fields__


def test_a_child_is_not_a_root_model():
    line = type('OrderLine', (Child,), {'qty': Integer()})
    with pytest.raises(ValueError, match=r'OrderLine is a Child row model\. Declare row models inside their document with Table\(\.\.\.\)'):
        Registry(line)
    order = type('Order', (Model,), {'permissions': EVERYTHING, 'lines': Table(line)})
    assert [child.name for child in Registry(order).children] == ['lines']


def test_a_layout_leaves_fields_for_other_and_names_mistakes():
    def visit(layout):
        return type('Visit', (Model,), {'title': Text(), 'room': Text(), 'notes': Text(), 'secret': Text(hidden=True),
                                        'Meta': type('Meta', (), {'layout': layout})})
    main = {'collapsible': False, 'collapsed': False, 'flow': 'rows', 'main': True}
    other = {'label': 'Other', 'collapsible': True, 'collapsed': True, 'flow': 'rows'}
    assert view_for(visit((('Visit', ('title',)),)))['layout'] == [
        {'label': 'Visit', 'fields': ['title'], **main}, {'fields': ['room', 'notes'], **other}]
    assert view_for(visit((('Visit', ('title', 'room', 'notes')),)))['layout'] == [
        {'label': 'Visit', 'fields': ['title', 'room', 'notes'], **main}]
    # A mistake is ignored with a warning naming the model and the item; the fields it misplaced go to Other.
    built = Registry(visit((('Visit', ('title', 'room')), ('More', ('room',)), ('Extra', ('title', 'secret', 'nope')))))
    assert [text for _, text in built.layout_warnings] == [
        "Visit.Meta.layout: ('More', ('room',)) places 'room' again; it is ignored",
        "Visit.Meta.layout: ('Extra', ('title', 'secret', 'nope')) places 'title' again; it is ignored",
        "Visit.Meta.layout: ('Extra', ('title', 'secret', 'nope')) names 'secret', which is not a visible field of Visit; it is ignored",
        "Visit.Meta.layout: ('Extra', ('title', 'secret', 'nope')) names 'nope', which is not a visible field of Visit; it is ignored"]
    assert view_for(built.models['visit'])['layout'] == [{'label': 'Visit', 'fields': ['title', 'room'], **main},
                                                         {'fields': ['notes'], **other}]


# The State field is always docstate

@pytest.mark.parametrize('base, name', [(Model, 'status'), (Model, 'stage'), (Model, 'state'), (Model, 'Docstate'), (Child, 'status')])
def test_a_state_under_another_name_is_refused(base, name):
    with pytest.raises(ValueError, match=rf'^Ticket\.{name} is a State: name the State field docstate \(rename it with a migration'):
        type('Ticket', (base,), {name: State(*STEPS)})


@pytest.mark.parametrize('base, field', [(Model, Text()), (Model, Select(('open', 'done'))), (Child, Text())])
def test_docstate_is_only_for_the_state(base, field):
    with pytest.raises(ValueError, match=r'^Ticket\.docstate is reserved for the State field: declare docstate = State\(...\) '
                                         r'or rename the field'):
        type('Ticket', (base,), {'docstate': field})


def test_the_state_shows_as_status_unless_it_has_a_label():
    plain = type('Ticket', (Model,), {'title': Text(), 'docstate': State(*STEPS)})
    named = type('Order', (Model,), {'title': Text(), 'docstate': State(*STEPS, label='Stage')})
    assert plain.__state__ == named.__state__ == 'docstate'
    assert plain.__declared_fields__['docstate'].label == 'Status' and named.__declared_fields__['docstate'].label == 'Stage'

    def labels(model):
        return {field['name']: field['label'] for field in Registry(model).ui_schema()['models'][0]['fields']}
    assert labels(plain)['docstate'] == 'Status' and labels(named)['docstate'] == 'Stage'


# Build steps that higher layers register

ORDER = ('ledger_declared', 'ledger_class', 'statemanager', 'activity_declared',
         'meaning', 'guards', 'kept_plan', 'sequences', 'namings', 'measures', 'cards', 'posted_reads',
         'activities', 'api', 'ledger_schema')


@pytest.fixture
def calls(monkeypatch):
    seen = []
    for name, function in list(models.BUILD_STEPS.items()):
        def recorded(*args, name=name, function=function, **kwargs):
            seen.append(name)
            return function(*args, **kwargs)
        monkeypatch.setitem(models.BUILD_STEPS, name, recorded)
    return seen


def test_the_build_order_is_fixed_and_every_step_is_registered():
    assert models.BUILD_ORDER == ORDER and set(models.BUILD_STEPS) == set(ORDER)


def test_class_steps_run_in_order(calls):
    class Entry(Model):
        class Meta:
            ledger = True
            timestamps = 'created'
        amount = Integer()
    assert calls == ['ledger_declared', 'ledger_class', 'statemanager']
    assert set(Entry.__fields__) == {'amount', 'created_at'}
    calls.clear()

    class Noted(Model):
        class Meta:
            activity = Activity()
        title = Text()
    assert calls == ['ledger_declared', 'statemanager', 'activity_declared']
    assert Noted.__declaration_mode__ is True


class Posting(Model):
    permissions = EVERYTHING
    amount = Currency(default=0)


class Bill(Model):
    Meta = FiniteMeta
    permissions = EVERYTHING
    lines = Table(type('BillLine', (Child,), {'amount': Currency(default=0)}))
    total = Currency(compute=lines.sum('amount'))
    docstate = State(State.Step('draft'), State.Step('issued', release=True),
                     rules=(State.Move('draft', 'issued', 'Issue', key='issue'),))

    @release
    def post(self):
        self.context.session.create(Posting, amount=self.total)


def test_registry_steps_run_in_order(calls):
    built = Registry(Posting, Bill)
    built.schema()
    first = list(dict.fromkeys(calls))
    assert [name for name in first if name in ORDER[4:]] == list(ORDER[4:])
    assert built.posted_reads and built.kept_plans and built.activities is not None


def test_an_unregistered_step_says_what_to_do(monkeypatch):
    monkeypatch.delitem(models.BUILD_STEPS, 'meaning')
    with pytest.raises(RuntimeError, match='meaning is not registered: import evlet'):
        Registry(Posting)
    with pytest.raises(ValueError, match='Unknown model build step'):
        models.build_step('unknown')


def test_meta_duplicate_must_be_a_boolean():
    for value in ('no', 0, None, 1):
        ticket = type('Ticket', (Model,), {'subject': Text(), 'Meta': type('Meta', (), {'duplicate': value})})
        with pytest.raises(ValueError, match=rf'Ticket.Meta.duplicate must be True or False, not {value!r}'):
            Registry(ticket)

