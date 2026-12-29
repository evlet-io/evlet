"""Section rows in Tables (Table(..., sections=True)): headings stored apart from the rows they group.

Validation, derive(), sums and row queries see only real lines; `self.lines.sections()` gives the grouping."""

from decimal import Decimal as D
import re

import pytest

from evlet import (Child, Database, Decimal, Integer, Model, PrintDesign, Prompt, Registry, Rule, Section, State, Table, Text,
                   action)
from evlet.printing import Column, Table as PrintTable, document_context
from evlet.sections import STORE
from support import client
from support_records import ADMIN, build, patch, post, schema_entry

FULL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update', 'delete')),
        'viewer': Rule(('read',))}
# What derive() saw, for the assertions.
SEEN = []


class Line(Child):
    item = Text(max_length=40, required=True)
    qty = Decimal(scale=2, default=1, minimum=0)
    amount = Decimal(scale=2, default=0)
    warehouse = Text(max_length=40)

    class Meta:
        layout = (Section('Item', ('item',), description='What is sold.'),
                  Section('Stock', ('qty', 'amount', 'warehouse'), collapsed=True))


class Quote(Model):
    permissions = FULL


    title_text = Text(max_length=40, default='quote')
    docstate = State(State.Step('draft'), State.Step('sent', lock=True),
                     rules=(State.Move('draft', 'sent', 'Send', key='sent'),), default='draft')
    lines = Table(Line, sections=True, sums=('qty', 'amount'))
    line_count = Integer(derived=True)
    total_qty = Decimal(scale=2, derived=True)
    total_amount = Decimal(scale=2, derived=True)

    def derive(self):
        SEEN.append(([line.item for line in self.lines], [(label, [line.item for line in rows]) for label, rows in self.lines.sections()]))
        self.line_count = len(self.lines)
        self.total_qty = sum(line.qty for line in self.lines)
        self.total_amount = sum(line.amount for line in self.lines)

    @action('Regroup')
    def regroup(self):
        # Assigning rows without sections keeps them; naming sections replaces them.
        first, *rest = list(self.lines)
        self.lines = [{'section': 'Main'}, first, {'section': 'Rest'}, *rest]

    @action('Drop empty lines')
    def drop_empty(self):
        self.lines = [line for line in self.lines if line.qty]


class Order(Model):
    """A document trusted session writes settle (derive() runs)."""
    permissions = FULL

    class Row(Child):
        item = Text(max_length=40, required=True)

    lines = Table(Row, sections=True)
    line_count = Integer(derived=True)

    def derive(self):
        SEEN.append(([line.item for line in self.lines], [(label, [line.item for line in rows]) for label, rows in self.lines.sections()]))
        self.line_count = len(self.lines)


class Plain(Model):
    permissions = FULL

    class Row(Child):
        note = Text(max_length=40)

    rows = Table(Row)


class Limited(Model):
    permissions = FULL

    class Row(Child):
        permissions = {'admin': Rule(('read', 'update')), 'editor': Rule(('read', 'update'))}
        note = Text(max_length=40)
    rows = Table(Row, sections=True)


class QuotePrint(PrintDesign):
    model = Quote
    title = 'Quote'
    main = (PrintTable('lines', columns=(Column('item'), Column('qty'), Column('amount'))),)


MODELS = (Quote, Order, Plain, Limited)


@pytest.fixture
def app(serve):
    SEEN.clear()
    return serve(*MODELS)


def shape(lines):
    return [('§ ' + line['section']) if 'section' in line else line['item'] for line in lines]


def create(call):
    status, data, _ = call('POST', '/api/quote', {'children': {'lines': [
        {'section': 'Goods'}, {'item': 'Shelf', 'qty': '4', 'amount': '8913.04'},
        {'section': 'Services'}, {'item': 'Install', 'qty': '1', 'amount': '4861'}, {'item': 'Deliver', 'qty': '1', 'amount': '2430.80'},
        {'section': 'Later'}]}})
    assert status == 201, data
    return data, f"/api/quote/{data['id']}"


def stored_sections(app):
    with app.database.transaction() as tx:
        return tx.connection.execute(f'SELECT count(*) FROM {STORE}').fetchone()[0]


def test_the_schema_marks_the_table_and_names_the_summed_fields(app):
    call = client(app)
    lines = schema_entry(call, 'quote')['children'][0]
    assert lines['sections'] is True and lines['sums'] == ['qty', 'amount']
    assert 'sections' not in schema_entry(call, 'plain')['children'][0]
    # A row model declares its own form layout with Section blocks for the row editor.
    layout = schema_entry(call, 'quote_lines')['layout']
    assert [(part['label'], part['fields'], part.get('description')) for part in layout] == [
        ('Item', ['item'], 'What is sold.'), ('Stock', ['qty', 'amount', 'warehouse'], None)]


def test_section_rows_take_their_places_and_python_sees_only_real_lines(app):
    data, _ = create(client(app))
    assert shape(data['children']['lines']) == ['§ Goods', 'Shelf', '§ Services', 'Install', 'Deliver', '§ Later']
    heading = data['children']['lines'][0]
    assert set(heading) == {'id', 'section'} and isinstance(heading['id'], str) and len(heading['id']) == 13
    # Sums and derive() count real lines only; the required item does not apply to a section row.
    assert data['line_count'] == 3 and data['total_qty'] == '6.00' and data['total_amount'] == '16204.84'
    assert SEEN[-1] == (['Shelf', 'Install', 'Deliver'], [('Goods', ['Shelf']), ('Services', ['Install', 'Deliver']), ('Later', [])])
    # Row queries never see section rows.
    with app.database.transaction() as tx:
        rows = next(child.model for child in tx.registry.children if child.parent is Quote)
        listed = tx.list(rows, filters={'evlet_owner': data['id']}, order_by=('evlet_position',))
        assert [row.item for row in listed] == ['Shelf', 'Install', 'Deliver']
    assert stored_sections(app) == 3


@pytest.mark.parametrize('row', [{'qty': '1'}, {'section': 'X', 'qty': '1'}, {'section': ''}, {'section': 'x' * 201}, {'section': 5}])
def test_bad_rows_and_section_labels_are_refused(app, row):
    call = client(app)
    _, url = create(call)
    assert patch(call, url, {'children': {'lines': {'create': [row]}}})[0] == 422


def test_change_sets_create_rename_move_and_delete_sections(app):
    call = client(app)
    data, url = create(call)
    goods, services, later = (line['id'] for line in data['children']['lines'] if 'section' in line)
    status, data, _ = patch(call, url, {'children': {'lines': {
        'update': [{'id': goods, 'section': 'Products'}], 'delete': [later],
        'create': [{'section': 'Extras', '_key': 'extras'}, {'item': 'Bolt', 'qty': '2'}]}}})
    assert status == 200, data
    assert shape(data['children']['lines']) == ['§ Products', 'Shelf', '§ Services', 'Install', 'Deliver', '§ Extras', 'Bolt']
    assert data['_row_ids']['extras'] == data['children']['lines'][5]['id']
    # order moves rows and section rows together.
    ids = {line.get('section') or line['item']: line['id'] for line in data['children']['lines']}
    order = [ids[name] for name in ('Services', 'Install', 'Products', 'Shelf', 'Deliver', 'Extras', 'Bolt')]
    status, data, _ = patch(call, url, {'children': {'lines': {'order': order}}})
    assert shape(data['children']['lines']) == ['§ Services', 'Install', '§ Products', 'Shelf', 'Deliver', '§ Extras', 'Bolt']
    # A row never becomes a section row, and an id must belong to this Table.
    status, errors, _ = patch(call, url, {'children': {'lines': {'update': [{'id': ids['Shelf'], 'section': 'Nope'}]}}})
    assert status == 422 and 'cannot become a section' in errors['fields']['lines']
    assert patch(call, url, {'children': {'lines': {'update': [{'id': '01hc1sd9vc1ye', 'section': 'Nope'}]}}})[0] == 422


def test_a_full_list_states_its_sections_and_a_change_set_keeps_them(app):
    call = client(app)
    data, url = create(call)
    rows = [line for line in data['children']['lines'] if 'item' in line]
    status, data, _ = patch(call, url, {'children': {'lines': [{'section': 'All'}, *({'id': row['id']} for row in rows)]}})
    assert status == 200, data
    assert shape(data['children']['lines']) == ['§ All', 'Shelf', 'Install', 'Deliver'] and stored_sections(app) == 1
    status, data, _ = patch(call, url, {'children': {'lines': {'create': [{'item': 'Bolt'}]}}})
    assert shape(data['children']['lines']) == ['§ All', 'Shelf', 'Install', 'Deliver', 'Bolt']


def test_section_rows_are_refused_where_a_table_cannot_hold_them(app):
    status, errors, _ = client(app)('POST', '/api/plain', {'children': {'rows': [{'section': 'Goods'}]}})
    assert status == 422 and 'no section rows' in errors['fields']['rows']
    with pytest.raises(ValueError, match='field named section'):
        Table(type('Bad', (Child,), {'section': Text()}), sections=True)
    with pytest.raises(ValueError, match='True or False'):
        Table(Line, sections='yes')
    with pytest.raises(ValueError, match='Tables of saved records'):
        type('Ask', (Prompt,), {'rows': Table(type('Row', (Child,), {'note': Text()}), sections=True)})
    with pytest.raises(ValueError, match='derive\\(\\) cannot build it'):
        type('Built', (Model,), {'lines': Table(type('Row', (Child,), {'note': Text()}), sections=True, derived=True),
                                 'derive': lambda self: None})


def test_permission_checks_apply_to_section_rows(app):
    admin, viewer, editor = client(app), client(app, 'viewer'), client(app, 'editor')
    _, url = create(admin)
    # A role that cannot update the record cannot add sections; it reads them with the record.
    assert patch(viewer, url, {'children': {'lines': {'create': [{'section': 'Mine'}]}}})[0] == 403
    assert shape(viewer('GET', url)[1]['children']['lines'])[0] == '§ Goods'
    # The row model has no create permission, so no section row can be added either.
    status, limited, _ = editor('POST', '/api/limited', {})
    assert status == 201, limited
    assert patch(editor, f"/api/limited/{limited['id']}", {'children': {'rows': {'create': [{'section': 'Goods'}]}}})[0] == 403


def test_locked_records_refuse_section_changes(app):
    call = client(app)
    data, url = create(call)
    assert post(call, url, 'moves/sent')[0] == 200
    goods = data['children']['lines'][0]['id']
    for change in ({'create': [{'section': 'New'}]}, {'update': [{'id': goods, 'section': 'Renamed'}]}, {'delete': [goods]}):
        status, errors, _ = patch(call, url, {'children': {'lines': change}})
        assert status == 422 and 'locked' in errors['fields']['lines'], change


def test_actions_assign_rows_with_and_without_sections(app):
    call = client(app)
    _, url = create(call)
    status, data, _ = post(call, url, 'actions/drop_empty')
    assert status == 200, data
    assert shape(data['children']['lines']) == ['§ Goods', 'Shelf', '§ Services', 'Install', 'Deliver', '§ Later']
    status, data, _ = post(call, url, 'actions/regroup')
    assert status == 200, data
    assert shape(data['children']['lines']) == ['§ Main', 'Shelf', '§ Rest', 'Install', 'Deliver']


def test_trusted_session_writes_take_section_rows_and_delete_removes_them(app):
    with app.database.transaction() as tx:
        order = tx.create(Order, children={'lines': [{'section': 'Goods'}, {'item': 'Shelf'}]})
        assert order.line_count == 1
    assert SEEN[-1][1] == [('Goods', ['Shelf'])]
    with app.database.transaction() as tx:
        tx.update(Order, order.id, children={'lines': {'create': [{'section': 'More'}, {'item': 'Bolt'}]}})
    assert SEEN[-1][1] == [('Goods', ['Shelf']), ('More', ['Bolt'])]
    call = client(app)
    url = f'/api/order/{order.id}'
    assert shape(call('GET', url)[1]['children']['lines']) == ['§ Goods', 'Shelf', '§ More', 'Bolt']
    assert call('DELETE', url, headers={b'if-match': call('GET', url)[2][b'etag']})[0] == 204
    assert stored_sections(app) == 0


def test_activity_records_section_changes(app):
    call = client(app)
    data, url = create(call)
    goods = data['children']['lines'][0]['id']
    patch(call, url, {'children': {'lines': {'update': [{'id': goods, 'section': 'Products'}], 'create': [{'section': 'Extra'}]}}})
    status, history, _ = call('GET', f'{url}/history')
    assert status == 200, history
    entries = history['items'] if isinstance(history, dict) else history
    changed = [entry for entry in entries if entry.get('kind') == 'changed']
    sections = changed[0]['data']['rows']['lines']['sections']
    assert sections['renamed'] == [{'id': goods, 'old': 'Goods', 'new': 'Products'}]
    assert [item['label'] for item in sections['added']] == ['Extra']
    created = [entry for entry in entries if entry.get('kind') == 'created'][0]
    assert [item['label'] for item in created['data']['rows']['lines']['sections']['added']] == ['Goods', 'Services', 'Later']


def test_line_pages_carry_their_section_rows(app):
    call = client(app)
    _, url = create(call)
    pages = [call('GET', f'{url}/lines/lines?limit=1&offset={offset}')[1] for offset in range(3)]
    assert pages[0]['total'] == 3
    assert [shape(page['items']) for page in pages] == [['§ Goods', 'Shelf'], ['§ Services', 'Install'], ['Deliver', '§ Later']]


def test_print_groups_rows_under_their_sections_with_sums(app):
    data, _ = create(client(app))
    with app.database.transaction() as tx:
        context = document_context(app.business, tx, ADMIN, Quote, app.business.policy.record(tx, ADMIN, Quote, data['id']))
    # doc.lines holds real rows only, so templates that loop over lines are unchanged.
    assert [row['item'] for row in context['doc']['lines']] == ['Shelf', 'Install', 'Deliver']
    assert [(group['label'], [row['item'] for row in group['rows']], group['sums']) for group in context['sections']['lines']] == [
        ('Goods', ['Shelf'], {'qty': D('4.00'), 'amount': D('8913.04')}),
        ('Services', ['Install', 'Deliver'], {'qty': D('2.00'), 'amount': D('7291.80')}),
        ('Later', [], {'qty': D('0'), 'amount': D('0')})]
    pytest.importorskip('jinja2')
    from evlet.printing import Compiler
    body = re.search(r'<tbody>(.*?)</tbody>', Compiler(QuotePrint, context, app.business).html(), re.S).group(1)
    headings = re.findall(r'<tr class="evlet-section">(.*?)</tr>', body, re.S)
    cells = [[re.sub('<[^>]+>', '', cell) for cell in re.findall(r'<td[^>]*>(.*?)</td>', row)] for row in headings]
    assert [row[0] for row in cells] == ['Goods', 'Services', 'Later']
    assert cells[1][1] == '2' and cells[1][2] == '7,291.80' and body.count('<tr>') == 3


def test_turning_sections_on_and_off_needs_no_migration(serve, tmp_path):
    def declared(sections):
        row = type('Row', (Child,), {'__module__': __name__, 'note': Text(max_length=40)})
        return type('Order', (Model,), {'__module__': __name__, 'permissions': FULL, 'rows': Table(row, sections=sections)})
    opened = []

    def reopened(sections):
        opened.append(build(Database(tmp_path / 'records.sqlite3', Registry(declared(sections)))))
        return client(opened[-1])

    call = client(serve(declared(False), folder=tmp_path))
    status, data, _ = call('POST', '/api/order', {'children': {'rows': [{'note': 'a'}, {'note': 'b'}]}})
    assert status == 201
    url = f"/api/order/{data['id']}"
    # The same database starts with sections=True: no schema change, saved rows unchanged.
    status, data, _ = patch(reopened(True), url, {'children': {'rows': {'create': [{'section': 'Top'}], 'order': []}}})
    assert status == 200, data
    assert [row.get('section') or row['note'] for row in data['children']['rows']] == ['a', 'b', 'Top']
    # Off again: the rows are as they were and the stored headings are not shown.
    assert [row['note'] for row in reopened(False)('GET', url)[1]['children']['rows']] == ['a', 'b']
    for app in opened:
        app.database.close()
