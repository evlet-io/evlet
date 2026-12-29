"""CSV import (Meta.importable): column mapping, dry runs that write nothing, and all-or-nothing creates."""

import csv
import io

import pytest

from evlet import Child, Currency, Date, Integer, Link, Model, Registry, Rule, Table, Text, ValidationError, validate
from support import client
from support_controls import add_user, start

FULL = {role: Rule(('read', 'create', 'update', 'delete')) for role in ('admin', 'editor')} | {'viewer': Rule(('read',))}


class Customer(Model):
    class Meta:
        importable = True
        title_field = 'customer_name'
    permissions = {**FULL, 'editor': Rule(('read', 'create', 'update', 'delete'), write_fields=('customer_name', 'city'))}
    customer_name = Text(required=True, unique=True)
    city = Text(default='')
    credit = Integer(default=0)


class Line(Child):
    item = Text(required=True)
    qty = Integer(default=1, minimum=1)
    rate = Currency(default=0)
    amount = Currency(derived=True)


class Invoice(Model):
    class Meta:
        importable = True
    permissions = FULL
    customer = Link(Customer, required=True)
    posted = Date(required=True)
    reference = Text(default='')
    lines = Table(Line)
    total = Currency(derived=True)

    def derive(self):
        for line in self.lines:
            line.amount = (line.qty or 0) * (line.rate or 0)
        self.total = sum(line.amount for line in self.lines)

    @validate
    def has_lines(self):
        if not self.lines:
            raise ValidationError({'lines': 'Add at least one line'})


class Note(Model):
    """Not importable: no Meta.importable."""
    permissions = FULL
    text = Text(default='')


CUSTOMERS = {'Customer': 'customer_name', 'Town': 'city', 'Limit': 'credit'}


@pytest.fixture
def shop(tmp_path):
    app = start(tmp_path, Customer, Invoice, Note, name='import.sqlite3')
    for role in ('editor', 'viewer'):
        add_user(app, role, role)
    yield app, client(app)
    app.database.close()


@pytest.fixture(scope='module')
def checker(tmp_path_factory):
    """An admin client shared by the module, only for dry runs that are refused."""
    app = start(tmp_path_factory.mktemp('import-checks'), Customer, Invoice, Note, name='import.sqlite3')
    yield client(app)
    app.database.close()


def text(*rows):
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


def count(app, model):
    with app.database.transaction() as tx:
        return tx.count(model)


def test_the_import_describes_what_a_csv_can_fill_for_each_role(shop):
    app, admin = shop
    status, page, _ = admin('GET', '/api/invoice/import')
    assert status == 200, page
    assert [(column['path'], column.get('table')) for column in page['columns']] == [
        ('customer', None), ('posted', None), ('reference', None),
        ('children.lines.item', 'lines'), ('children.lines.qty', 'lines'), ('children.lines.rate', 'lines')]
    assert page['columns'][0]['target'] == 'customer' and page['saved'] is None
    schema = {item['name']: item for item in admin('GET', '/api/schema')[1]['models']}
    assert schema['invoice']['importable'] is True and 'importable' not in schema['note']
    assert admin('GET', '/api/note/import')[0] == 404
    # A role that cannot create sees no Import and is refused.
    viewer = client(app, 'viewer')
    assert 'importable' not in {item['name']: item for item in viewer('GET', '/api/schema')[1]['models']}['customer']
    assert viewer('GET', '/api/customer/import')[0] == 403
    assert viewer('POST', '/api/customer/import', {'csv': text(['Customer'], ['B']), 'mapping': {'Customer': 'customer_name'}})[0] == 403
    # The editor may write name and city only: credit is not offered and not accepted.
    editor = client(app, 'editor')
    assert [column['path'] for column in editor('GET', '/api/customer/import')[1]['columns']] == ['customer_name', 'city']
    status, result, _ = editor('POST', '/api/customer/import', {'csv': text(['Customer', 'Limit'], ['Acme', '5']),
                                                                'mapping': {'Customer': 'customer_name', 'Limit': 'credit'}})
    assert status == 422 and result['fields'] == {'mapping': 'credit is not a field you can import into'}
    status, result, _ = editor('POST', '/api/customer/import', {'csv': text(['Customer'], ['Acme']), 'mapping': {'Customer': 'customer_name'}})
    assert status == 201 and result['created'] == 1


def test_a_dry_run_checks_every_row_and_writes_nothing(shop):
    app, admin = shop
    body = {'csv': text(['Customer', 'Town', 'Limit'], ['Acme', 'Dubai', '1,000'], ['Globex', '', 'lots'], ['', 'Doha', '5']), 'mapping': CUSTOMERS}
    status, result, _ = admin('POST', '/api/customer/import/check', body)
    assert status == 200, result
    assert (result['dry_run'], result['records'], result['valid'], result['created']) == (True, 3, 1, 0)
    assert [(item['line'], item['column'], item['message']) for item in result['errors']] == [
        (3, 'Limit', 'Expected a whole number'), (4, 'Customer', 'This field is required')]
    assert list(csv.reader(io.StringIO(result['error_csv']))) == [
        ['Customer', 'Town', 'Limit', 'Error'], ['Globex', '', 'lots', 'Limit: Expected a whole number'],
        ['', 'Doha', '5', 'Customer: This field is required']]
    assert count(app, Customer) == 0
    body['csv'] = text(['Customer', 'Town', 'Limit'], ['Acme', 'Dubai', '1,000'])
    status, result, _ = admin('POST', '/api/customer/import/check', body)
    assert status == 200 and result['errors'] == [] and result['valid'] == 1 and count(app, Customer) == 0


def test_an_import_is_all_or_nothing_unless_asked(shop):
    app, admin = shop
    good = text(['Customer', 'Town', 'Limit'], ['Acme', 'Dubai', '1000'], ['Globex', 'Doha', '5'])
    status, result, _ = admin('POST', '/api/customer/import', {'csv': good, 'mapping': CUSTOMERS, 'save_mapping': True})
    assert status == 201 and result['created'] == 2 and len(result['ids']) == 2 and count(app, Customer) == 2
    assert admin('GET', '/api/customer/import')[1]['saved'] == {'mapping': CUSTOMERS, 'key': None}
    # A duplicate name fails its row; nothing in the file is created.
    again = {'csv': text(['Customer', 'Town'], ['Initech', 'Riyadh'], ['Acme', 'Dubai']), 'mapping': {'Customer': 'customer_name', 'Town': 'city'}}
    status, result, _ = admin('POST', '/api/customer/import', again)
    assert status == 200 and result['created'] == 0 and [item['line'] for item in result['errors']] == [3] and count(app, Customer) == 2
    status, result, _ = admin('POST', '/api/customer/import', {**again, 'all_or_nothing': False})
    assert status == 201 and result['created'] == 1 and count(app, Customer) == 3


def test_a_key_column_groups_rows_into_one_document_with_lines(shop):
    _, admin = shop
    assert admin('POST', '/api/customer', {'customer_name': 'Acme'})[0] == 201
    rows = text(['Invoice', 'Customer', 'Date', 'Item', 'Qty', 'Rate'],
                ['INV-1', 'Acme', '31-03-2026', 'Widget', '2', '5.00'], ['INV-1', '', '', 'Gadget', '1', '7.50'], ['', '', '', 'Bolt', '10', '0.10'],
                ['INV-2', 'Acme', '2026-04-01', 'Widget', '1', '5.00'], ['INV-3', 'Nobody', '2026-04-02', '', '', ''])
    mapping = {'Invoice': 'reference', 'Customer': 'customer', 'Date': 'posted', 'Item': 'children.lines.item',
               'Qty': 'children.lines.qty', 'Rate': 'children.lines.rate'}
    status, result, _ = admin('POST', '/api/invoice/import/check', {'csv': rows, 'mapping': mapping, 'key': 'Invoice'})
    assert status == 200 and result['records'] == 3, result
    assert [(item['line'], item['column'], item['message']) for item in result['errors']] == [(6, 'Customer', 'No Customer is called Nobody')]
    status, result, _ = admin('POST', '/api/invoice/import', {'csv': rows, 'mapping': mapping, 'key': 'Invoice', 'all_or_nothing': False})
    assert status == 201 and result['created'] == 2, result
    invoices = admin('GET', '/api/invoice')[1]['items']
    first = admin('GET', f"/api/invoice/{next(item['id'] for item in invoices if item['reference'] == 'INV-1')}")[1]
    assert first['posted'] == '2026-03-31' and first['total'] == '18.50'
    assert [(row['item'], row['qty']) for row in first['children']['lines']] == [('Widget', 2), ('Gadget', 1), ('Bolt', 10)]
    # A document's own validation runs: an invoice without lines is refused.
    status, result, _ = admin('POST', '/api/invoice/import', {'csv': text(['Customer', 'Date'], ['Acme', '2026-05-01']),
                                                              'mapping': {'Customer': 'customer', 'Date': 'posted'}})
    assert status == 200 and result['created'] == 0 and result['errors'][0]['column'] == 'lines'


@pytest.mark.parametrize('body, field', [
    ({'csv': '', 'mapping': {}}, 'csv'), ({'csv': 'a,a\n1,2', 'mapping': {}}, 'csv'),
    ({'csv': 'a\n1', 'mapping': {'b': 'customer_name'}}, 'mapping'), ({'csv': 'a\n1', 'mapping': {'a': 'nope'}}, 'mapping'),
    ({'csv': 'a,b\n1,2', 'mapping': {'a': 'customer_name', 'b': 'customer_name'}}, 'mapping'),
    ({'csv': 'a\n1', 'mapping': {'a': 'customer_name'}, 'key': 'z'}, 'key'), ({'csv': 'a\n', 'mapping': {'a': 'customer_name'}}, 'csv'),
    ({'csv': 'a\n1', 'mapping': {'a': 'customer_name'}, 'extra': 1}, '_form'),
])
def test_bad_files_and_mappings_are_refused(checker, body, field):
    status, result, _ = checker('POST', '/api/customer/import/check', body)
    assert status == 422 and field in result['fields'], result


def test_meta_importable_is_a_boolean(tmp_path):
    from evlet import Application, Database
    from evlet.imports import importable
    from support_controls import local_auth
    wrong = type('Wrong', (Model,), {'Meta': type('Meta', (), {'importable': 'yes'}), 'permissions': FULL, 'code': Text()})
    database = Database(tmp_path / 'wrong.sqlite3', Registry(wrong))
    app = Application(database, auth=local_auth(database))
    with pytest.raises(ValueError, match='importable is True or False'):
        importable(app.business, wrong)
    database.close()
