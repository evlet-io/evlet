"""Reports: Playground reports by role, drill-down columns, units from filters, and Report.trusted."""

import pytest

import evlet
from evlet import Application, Column, Currency, Database, Date, Link, Model, Ref, Registry, Report, Rule, Sum, Text
from evlet.permissions import CALLER, calling
from support import client
from support_controls import add_user, local_auth, start

ALL = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}


def run(call, name, filters=None, **options):
    status, result, _ = call('POST', f'/api/_reports/{name}', {'filters': filters or {}, **options})
    assert status == 200, result
    return result


def csv_lines(call, name, filters=None, **options):
    status, content, _ = call('POST', f'/api/_reports/{name}/export.csv', {'filters': filters or {}, **options})
    assert status == 200, content
    return content.decode('utf-8-sig').splitlines()


# ---------- the Playground ----------

def seed(api):
    owners = {}
    for title, currency in (('Al Sahra Trading', 'AED'), ('Gulf Supplies', 'AED'), ('Boston Imports', 'USD')):
        status, body, _ = api('POST', '/api/customer', {'customer_name': title, 'currency': currency})
        assert status == 201, body
        owners[title] = body['id']
    for owner, reference, total, status, posted in (('Al Sahra Trading', 'PO-1', '100.00', 'sent', '2026-10-01'),
                                                    ('Al Sahra Trading', 'PO-2', '250.50', 'sent', '2026-10-15'),
                                                    ('Gulf Supplies', 'PO-3', '75.00', 'draft', '2026-09-30'),
                                                    ('Boston Imports', 'PO-4', '999.00', 'sent', '2026-10-02')):
        assert api('POST', '/api/invoice', {'customer': owners[owner], 'reference': reference, 'total': total,
                                            'status': status, 'posting_date': posted})[0] == 201
    return owners


@pytest.fixture
def playground(secured):
    editor = client(secured, 'editor')
    return secured, editor, seed(editor)


def test_reports_run_before_there_is_data(secured):
    editor = client(secured, 'editor')
    for name in ('InvoiceRegister', 'InvoicesByCustomer', 'SalesByCustomer', 'LedgerBalances'):
        result = run(editor, name)
        assert result['rows'] == [] and result['total'] == 0, result


def test_the_catalog_and_every_run_follow_the_report_roles(playground):
    app, editor, _ = playground
    catalog = {item['name']: item for item in editor('GET', '/api/_reports')[1]['reports']}
    assert set(catalog) == {'InvoiceRegister', 'InvoicesByCustomer', 'InvoicesByStatus', 'SalesByCustomer', 'LedgerBalances',
                            'CustomerStatement', 'PointsByCustomer'} and catalog['InvoiceRegister']['model'] == 'invoice'
    columns = {column['name']: column for column in catalog['SalesByCustomer']['columns']}
    assert columns['customer']['report'] == 'InvoiceRegister'
    assert columns['customer']['filters'] == {'customer': 'customer', 'status': 'status', 'from_date': 'from_date', 'to_date': 'to_date'}
    viewer = client(app, 'viewer')
    assert [item['name'] for item in viewer('GET', '/api/_reports')[1]['reports']] == ['InvoiceRegister', 'InvoicesByCustomer', 'CustomerStatement']
    for name in ('SalesByCustomer', 'LedgerBalances', 'PointsByCustomer'):
        assert viewer('POST', f'/api/_reports/{name}', {'filters': {}})[0] == 403, name
        assert viewer('POST', f'/api/_reports/{name}/export.csv', {'filters': {}})[0] == 403, name


def test_the_invoice_register_filters_sorts_and_totals_every_row(playground):
    _, editor, owners = playground
    result = run(editor, 'InvoiceRegister', {'from_date': '2026-10-01'}, limit=1, sort='-total')
    # AED invoices only, posted from 1 October: two rows, the larger first, totalled over both.
    assert result['total'] == 2 and result['rows'][0]['reference'] == 'PO-2'
    assert result['totals'] == {'scope': 'all', 'values': {'total': '350.50'}}
    assert [row['reference'] for row in run(editor, 'InvoiceRegister', {'customer': owners['Gulf Supplies']})['rows']] == ['PO-3']
    assert csv_lines(editor, 'InvoiceRegister', sort='posting_date')[0] == 'Invoice,Customer,Customer reference,Posted,Status,Total (AED)'


def test_grouped_reports_total_over_every_row(playground):
    _, editor, owners = playground
    result = run(editor, 'SalesByCustomer')
    assert result['rows'] == [{'customer': owners['Al Sahra Trading'], 'invoices': 2, 'total': '350.50'}]
    assert result['totals']['values'] == {'invoices': '2', 'total': '350.50'}
    assert [row['total'] for row in run(editor, 'SalesByCustomer', {'status': None}, sort='total')['rows']] == ['75.00', '350.50']
    result = run(editor, 'InvoicesByCustomer', limit=2, sort='-total')
    assert [(row['customer'], row['total']) for row in result['rows']] == [(owners['Al Sahra Trading'], '250.50'), (owners['Al Sahra Trading'], '100.00')]
    assert result['groups'] == {'scope': 'all', 'items': [{'value': owners['Al Sahra Trading'], 'count': 2, 'totals': {'total': '350.50'}}]}
    assert result['totals']['values'] == {'total': '425.50'}


def test_ledger_reports_read_the_read_only_ledger(playground):
    _, editor, owners = playground
    for invoice in editor('GET', '/api/invoice')[1]['items']:
        if invoice['reference'] in ('PO-1', 'PO-2', 'PO-4'):
            url = f"/api/invoice/{invoice['id']}"
            assert editor('POST', f'{url}/actions/post', {}, headers={b'if-match': editor('GET', url)[2][b'etag']})[0] == 200
    # AED customers only: Boston Imports bills in another currency.
    assert run(editor, 'LedgerBalances')['rows'] == [{'customer': owners['Al Sahra Trading'], 'entries': 2, 'amount': '350.50'}]
    assert run(editor, 'LedgerBalances', {'to_date': '2026-10-10'})['totals']['values'] == {'entries': '1', 'amount': '100.00'}
    url = f"/api/customer/{owners['Gulf Supplies']}"
    for _ in range(2):
        assert editor('POST', f'{url}/actions/award_points', {}, headers={b'if-match': editor('GET', url)[2][b'etag']})[0] == 200
    assert run(editor, 'PointsByCustomer')['rows'] == [{'customer': owners['Gulf Supplies'], 'points': 20}]


def test_the_customer_statement_totals_in_the_customers_currency(playground):
    _, editor, owners = playground
    result = run(editor, 'CustomerStatement', {'customer': owners['Boston Imports']})
    assert result['units'] == {'total': 'USD'} and result['totals']['values'] == {'total': '999.00'}
    assert csv_lines(editor, 'CustomerStatement', {'customer': owners['Al Sahra Trading']})[0] == 'Invoice,Posted,Status,Total (AED)'


def test_closing_invoices_sets_the_period_lock_from_a_prompt(secured):
    admin = client(secured)
    status, opened, _ = admin('POST', '/api/_services/playground.close_period', {})
    assert status == 200, opened
    status, result, _ = admin('POST', f"/api/_prompts/{opened['prompt']['ticket']}/submit",
                              {'values': {'up_to': '2026-09-30', 'reason': 'September closed'}})
    assert status == 200, result
    periods = admin('GET', '/api/_controls/periods')[1]
    assert [(lock['scope'], lock['date']) for lock in periods['locks']] == [('', '2026-09-30')]
    assert periods['history'][0]['detail'] == 'Locked up to 30-09-2026: September closed'


def test_payments_remember_the_currency_and_customers_import_from_csv(playground):
    _, editor, owners = playground
    invoice = editor('GET', '/api/invoice')[1]['items'][0]['id']
    assert editor('POST', '/api/payment', {'invoice': invoice, 'reference': 'PAY-1', 'currency': 'USD', 'amount': '1.00'})[0] == 201
    assert editor('GET', '/api/payment/remembered')[1] == {'values': {'currency': 'USD'}}
    rows = 'Name,Currency\r\nZayed Medical,AED\r\nOasis Foods,KWD\r\n'
    status, result, _ = editor('POST', '/api/customer/import', {'csv': rows, 'mapping': {'Name': 'customer_name', 'Currency': 'currency'}})
    assert status == 201 and result['created'] == 2, result
    assert len(editor('GET', '/api/customer')[1]['items']) == len(owners) + 2


# ---------- drill-down columns and units from filters ----------

class Company(Model):
    permissions = ALL
    code = Text(default='')
    currency = Text(default='AED', max_length=3)


class Account(Model):
    permissions = ALL
    code = Text(default='')


class Entry(Model):
    permissions = ALL
    company = Link(Company, required=True)
    account = Link(Account, required=True)
    on = Date(required=True)
    amount = Currency(required=True)


def entry_filters(report):
    filters = {}
    if report.company:
        filters['company'] = report.company
    if getattr(report, 'account', None):
        filters['account'] = report.account
    if report.from_date:
        filters['on__gte'] = report.from_date
    return filters


class ByAccount(Report):
    title = 'By account'
    roles = ('admin', 'editor', 'viewer')
    autorun = True
    company = Link(Company)
    from_date = Date()
    columns = (Column('account', type='link', link='account', report='AccountLines',
                      filters={'account': 'account', 'company': 'company', 'from_date': 'from_date'}),
               Column('amount', type='currency', total=True, unit=Ref('company.currency')))

    def run(self):
        groups = self.context.aggregate(Entry, measures={'amount': Sum('amount')}, group_by=('account',), filters=entry_filters(self))
        return {'rows': groups[self.context.offset:self.context.offset + self.context.limit], 'total': len(groups)}


def company_currency(report):
    """A callable unit: the report with its filters in, the unit's text out (None: no common unit)."""
    return report.context.get(Company, report.company).currency if report.company else None


class AccountLines(Report):
    title = 'Account lines'
    roles = ('admin', 'editor')
    company = Link(Company)
    account = Link(Account)
    from_date = Date()
    columns = (Column('on', type='date'), Column('amount', type='currency', total=True, unit=company_currency))

    def run(self):
        page = self.context.list(Entry, filters=entry_filters(self), order_by=('on',), limit=self.context.limit, offset=self.context.offset)
        return {'rows': [{'on': row['on'], 'amount': row['amount']} for row in page['rows']], 'total': page['total']}


@pytest.fixture(scope='module')
def books(tmp_path_factory):
    """Read only: two companies in KWD and USD with three entries on one account."""
    app = start(tmp_path_factory.mktemp('books'), Company, Account, Entry, reports=(ByAccount, AccountLines))
    add_user(app, 'viewer', 'viewer')
    with app.database.transaction() as tx:
        north, south = tx.create(Company, code='north', currency='KWD').id, tx.create(Company, code='south', currency='USD').id
        cash = tx.create(Account, code='cash').id
        tx.create(Entry, company=north, account=cash, on='2026-03-01', amount='10.000')
        tx.create(Entry, company=north, account=cash, on='2026-03-05', amount='1.250')
        tx.create(Entry, company=south, account=cash, on='2026-03-02', amount='4.00')
    yield app, str(north), str(cash)
    app.database.close()


def catalog_columns(call, name):
    return {column['name']: column for column in next(item for item in call('GET', '/api/_reports')[1]['reports'] if item['name'] == name)['columns']}


def test_a_total_takes_its_unit_from_the_filters(books):
    app, north, cash = books
    admin = client(app)
    columns = catalog_columns(admin, 'ByAccount')
    assert columns['amount']['unit'] is None and columns['amount']['unit_from_filters'] is True
    page = run(admin, 'ByAccount', {'company': north})
    assert page['units'] == {'amount': 'KWD'} and page['totals']['values'] == {'amount': '11.25'}
    assert page['rows'] == [{'account': cash, 'amount': '11.25'}]
    # Every company at once: amounts in different currencies have no common unit, so there is no total.
    page = run(admin, 'ByAccount')
    assert page['units'] == {'amount': None} and 'totals' not in page
    # The export names the unit of its run, and keeps the currency's places.
    assert csv_lines(admin, 'ByAccount', {'company': north}) == ['Account,Amount (KWD)', f'{cash},11.250']
    page = run(admin, 'AccountLines', {'company': north, 'account': cash})
    assert page['units'] == {'amount': 'KWD'} and page['totals']['values'] == {'amount': '11.25'}


def test_a_column_drills_down_to_another_report_the_role_can_run(books):
    app, north, cash = books
    admin, viewer = client(app), client(app, 'viewer')
    assert catalog_columns(admin, 'ByAccount')['account']['report'] == 'AccountLines'
    assert catalog_columns(admin, 'ByAccount')['account']['filters'] == {'account': 'account', 'company': 'company', 'from_date': 'from_date'}
    # The viewer cannot run Account lines, so their column links to no report.
    assert 'report' not in catalog_columns(viewer, 'ByAccount')['account']
    assert run(admin, 'AccountLines', {'company': north, 'account': cash, 'from_date': '2026-03-02'})['rows'] == [{'on': '2026-03-05', 'amount': '1.25'}]


def wrong(columns, **filters):
    return type('Wrong', (Report,), {'title': 'Wrong', 'roles': ('admin',), 'columns': columns, 'company': Link(Company), **filters,
                                     'run': lambda self: {'rows': [], 'total': 0}})


def application(tmp_path, *models, reports):
    database = Database(tmp_path / 'wrong.sqlite3', Registry(*models))
    return Application(database, auth=local_auth(database), reports=reports)


@pytest.mark.parametrize('columns, message', [
    ((Column('amount', type='currency', total=True, unit=Ref('missing.currency')),), 'has no field missing'),
    ((Column('amount', type='currency', total=True, unit=Ref('company.code.more')),), 'through code, which is not a Link'),
    ((Column('amount', type='currency', total=True, unit=Ref('company.colour')),), 'Company has no field colour'),
    ((Column('code', report='Nowhere'),), 'unknown report: Nowhere'),
    ((Column('code', report='ByAccount', filters={'colour': 'code'}),), 'ByAccount has no filter colour'),
    ((Column('code', report='ByAccount', filters={'company': 'missing'}),), 'neither a column nor a filter'),
])
def test_wrong_units_and_links_fail_when_the_application_is_built(tmp_path, columns, message):
    with pytest.raises(ValueError, match=message):
        application(tmp_path, Company, Account, Entry, reports=(ByAccount, AccountLines, wrong(columns)))


def test_column_options_are_checked():
    with pytest.raises(ValueError, match='column unit'):
        Column('amount', type='currency', total=True, unit=3)
    with pytest.raises(ValueError, match='go with report='):
        Column('code', filters={'a': 'b'})
    with pytest.raises(ValueError, match="filter to this report's column"):
        Column('code', report='ByAccount', filters={'a': 1})
    assert hash(Column('code', report='ByAccount', filters={'a': 'b'})) == hash(Column('code', report='ByAccount', filters={'a': 'c'}))


# ---------- Report.trusted ----------

class Movement(Model):
    """A ledger only admins may open."""
    class Meta:
        ledger = True
    permissions = {'admin': Rule(('read',))}
    account = Link(Account, required=True)
    on = Date(required=True)
    amount = Currency(required=True)


def balances(session):
    return session.aggregate(Movement, measures={'amount': Sum('amount')}, group_by=('account',))


class Balances(Report):
    title = 'Balances'
    roles = ('admin', 'editor')
    trusted = True
    columns = (Column('account', type='link', link='account'), Column('amount', type='currency', total=True, unit='AED'))

    def run(self):
        rows = balances(self.context.session)
        return {'rows': rows[self.context.offset:self.context.offset + self.context.limit], 'total': len(rows)}


class Untrusted(Report):
    """The same query without Report.trusted: the person's rules apply, so an editor cannot read the ledger."""
    title = 'Untrusted'
    roles = ('admin', 'editor')
    columns = Balances.columns

    def run(self):
        rows = self.context.aggregate(Movement, measures={'amount': Sum('amount')}, group_by=('account',))
        return {'rows': rows, 'total': len(rows)}


class Peek(Report):
    """Without Report.trusted, run() gets no session."""
    title = 'Peek'
    roles = ('admin', 'editor')
    columns = Balances.columns

    def run(self):
        return {'rows': balances(self.context.session), 'total': 0}


def test_a_trusted_report_reads_a_ledger_its_runner_cannot_open(tmp_path):
    app = start(tmp_path, Account, Movement, reports=(Balances, Untrusted, Peek))
    for role in ('editor', 'viewer'):
        add_user(app, role, role)
    with app.database.transaction() as tx:
        cash = tx.create(Account, code='cash').id
        tx.create(Movement, account=cash, on='2026-03-01', amount='10.00')
        tx.create(Movement, account=cash, on='2026-03-02', amount='2.50')
    editor = client(app, 'editor')
    assert run(editor, 'Balances')['rows'] == [{'account': str(cash), 'amount': '12.50'}]
    assert '12.50' in '\n'.join(csv_lines(editor, 'Balances'))
    # The report's roles still decide who runs it.
    assert client(app, 'viewer')('POST', '/api/_reports/Balances', {'filters': {}})[0] == 403
    # Without Report.trusted the editor's own rules refuse the ledger, and run() has no session.
    assert editor('POST', '/api/_reports/Untrusted', {'filters': {}})[0] == 403
    assert editor('POST', '/api/_reports/Peek', {'filters': {}})[0] == 403
    app.database.close()


def test_report_trusted_is_a_boolean(tmp_path):
    bad = type('Wrong', (Report,), {'title': 'Wrong', 'roles': ('admin',), 'trusted': 'yes', 'columns': (Column('a'),),
                                    'run': lambda self: {'rows': [], 'total': 0}})
    with pytest.raises(ValueError, match='trusted is True or False'):
        application(tmp_path, Account, Movement, reports=(bad,))


def test_trusted_is_exported_and_lifts_the_caller_surface():
    assert evlet.trusted is __import__('evlet.permissions', fromlist=['trusted']).trusted and 'trusted' in evlet.__all__
    with calling():
        assert CALLER.get() is True
        with evlet.trusted():
            assert CALLER.get() is False
        assert CALLER.get() is True
