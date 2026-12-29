"""Table(totals=...): fields of the owning model shown under a table, in order."""

import re

import pytest

from evlet import Child, Currency, Decimal, Main, Model, Percent, Prompt, Registry, Rule, Section, Table, Text
from evlet.prompts import schema as prompt_schema
from evlet.ui.metadata import view_for
from support import client
from support_records import ALL, schema_entry


class Line(Child):
    qty = Decimal(default='1')
    rate = Currency(currency='AED', default='0')
    amount = Currency(currency='AED', derived=True)


def add_up(document):
    for line in document.lines:
        line.amount = line.qty * line.rate
    document.net_total = sum(line.amount for line in document.lines)
    document.grand_total = document.net_total * (100 - document.discount_percent) / 100


def quotation(totals=('net_total', 'discount_percent', 'grand_total'), layout=None, **extra):
    """A fresh owning model with lines, a discount and a grand total; extra adds fields or tables."""
    namespace = {'permissions': ALL, '__module__': __name__, 'customer': Text(), 'derive': add_up, **extra}
    namespace['lines'] = Table(Line, totals=totals)
    namespace['net_total'] = Currency(currency='AED', derived=True)
    namespace['discount_percent'] = Percent(default='0')
    namespace['grand_total'] = Currency(currency='AED', derived=True)
    if layout is not None:
        namespace['Meta'] = type('Meta', (), {'layout': layout})
    return type('Quotation', (Model,), namespace)


class Secret(Child):
    permissions = {'admin': ALL['admin']}
    amount = Currency(currency='AED', default='0')


class Deal(Model):
    # Nobody infers what derive() reads: a role that may not read the lines is not given their sum either.
    permissions = {**ALL, 'viewer': Rule(('read',), read_fields=('customer', 'discount_percent'))}
    customer = Text()
    lines = Table(Secret, totals=('net_total', 'discount_percent'))
    net_total = Currency(currency='AED', derived=True)
    discount_percent = Percent(default='0')

    def derive(self):
        self.net_total = sum(line.amount for line in self.lines)

    class Meta:
        layout = (Main(('customer',)), Section('Money', ('discount_percent',)))


class Order(Model):
    permissions = ALL
    lines = Table(Line)
    total = Currency(currency='AED', derived=True)

    def derive(self):
        self.total = sum(line.qty * line.rate for line in self.lines)
        for line in self.lines:
            line.amount = line.qty * line.rate


Quotation = quotation()


@pytest.mark.parametrize('totals, extra, message', [
    (('net_total', 'nope'), {}, "Quotation.lines: totals names 'nope', which is not a field of Quotation"),
    (('net_total', 'notes'), {'notes': Table(Line)}, "Quotation.lines: totals names 'notes', which is a Table"),
    (('net_total', 'secret'), {'secret': Text(hidden=True)}, "Quotation.lines: totals names 'secret', which is hidden=True"),
    (('net_total', 'grand_total', 'net_total'), {}, "Quotation.lines: totals names 'net_total' twice"),
    (('net_total', 42), {}, 'Table totals must be a tuple of field names'),
    (('net_total', 'discount_percent', 'grand_total'), {'extras': Table(Line, totals=('grand_total',))},
     "Quotation.lines: totals names 'grand_total', which is already in the totals of extras"),
])
def test_registration_names_the_model_table_and_field(totals, extra, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        quotation(totals, **extra)


def test_the_schema_carries_totals_by_role(serve):
    app = serve(Quotation, Order, Deal)
    admin = client(app)
    quote = schema_entry(admin, 'quotation')
    assert quote['children'][0]['totals'] == ['net_total', 'discount_percent', 'grand_total']
    assert 'totals' not in schema_entry(admin, 'order')['children'][0]
    # Nothing new is stored: the totals are the model's ordinary fields.
    assert [field['name'] for field in quote['fields'] if field['name'] != 'name'][:4] == [
        'customer', 'net_total', 'discount_percent', 'grand_total']
    assert schema_entry(admin, 'deal')['children'][0]['totals'] == ['net_total', 'discount_percent']
    # The viewer cannot read the lines: no Table, so the discount shows in the block that names it.
    viewer = schema_entry(client(app, 'viewer'), 'deal')
    assert viewer['children'] == []
    names = {field['name'] for field in viewer['fields']}
    assert 'discount_percent' in names and 'net_total' not in names
    assert [(group['label'], group['fields']) for group in viewer['layout']] == [('Deal', ['customer']), ('Money', ['discount_percent'])]


def test_a_totals_field_counts_as_placed_and_a_block_naming_it_is_warned_about():
    # Without Meta.layout: Details leaves the totals out, and nothing falls to Other.
    assert [(group['label'], group['fields']) for group in view_for(quotation())['layout']] == [('Details', ['customer'])]
    registry = Registry(quotation(layout=(Main(('customer',)), Main('lines'), Section('Money', ('discount_percent',)))))
    model = registry.models['quotation']
    (_, text), = [item for item in registry.layout_warnings if item[0] is model]
    assert "names 'discount_percent', which shows in the totals of the Table 'lines'" in text and text.endswith('it is ignored')
    # The block keeps it for a role that cannot read the Table; the browser drops it while the Table shows.
    assert [(group['label'], group['fields']) for group in view_for(model)['layout']] == [
        ('Quotation', ['customer']), ('Money', ['discount_percent'])]


class Bill(Prompt):
    class Meta:
        title = 'Bill'
    lines = Table(Line, totals=('net_total', 'grand_total'))
    net_total = Currency(currency='AED', derived=True)
    grand_total = Currency(currency='AED', derived=True)

    def derive(self):
        for line in self.lines:
            line.amount = line.qty * line.rate
        self.net_total = self.grand_total = sum(line.amount for line in self.lines)


def test_a_prompt_table_carries_its_totals_and_keeps_them_out_of_its_fields():
    entry = prompt_schema(Registry(), Bill, '_prompt.bill')[0]
    assert entry['children'][0]['totals'] == ['net_total', 'grand_total']
    assert all(block['kind'] == 'table' for block in entry['record_layout']['blocks'])
