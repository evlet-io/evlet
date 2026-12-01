"""Print designs without laying out a PDF: declarations, the print permission, routes, escaping and stored designs."""

import threading

import pytest

from evlet import Application, Database, Policy, PrintDesign, Registry, Rule, User
from evlet.printing import (Compiler, Fields, Footnote, Formats, Image, PageNumber, Spacer, Table, Text as Words, Watermark,
                            available, design_from, design_to, fetcher, report_context)
from support import client
from support_ops import (DESIGNS, Customer, InvoiceLine, InvoiceTotals, SalesInvoice, ShortPrint, TaxInvoicePrint,
                         account, add_invoice, print_app, print_context, print_html, signed_in)

STUB = b'%PDF-1.7 stub'


@pytest.fixture
def app(tmp_path):
    app = print_app(tmp_path)
    yield app
    app.database.close()


@pytest.fixture
def stub_render(monkeypatch):
    """Replace only the PDF layout; everything before it (permissions, context, templates) runs for real."""
    import evlet.printing
    monkeypatch.setattr(evlet.printing, 'available', lambda: True)
    monkeypatch.setattr(evlet.printing, 'render', lambda design, context, business: STUB)


@pytest.mark.parametrize('attributes, message', [
    ({}, 'set model or report'),
    ({'model': SalesInvoice, 'report': InvoiceTotals}, 'set model or report'),
    ({'model': SalesInvoice, 'main': (Table('nope'),)}, "Table names 'nope'"),
    ({'model': SalesInvoice, 'main': (Table('lines', columns=('price',)),)}, "Table column 'price'"),
    ({'model': SalesInvoice, 'main': (Fields('missing'),)}, "Fields names 'missing'"),
    ({'model': SalesInvoice, 'main': [Words('x')]}, 'main is a tuple of blocks'),
    ({'model': SalesInvoice, 'size': 'B9'}, 'size is'),
    ({'model': SalesInvoice, 'margins': ('1mm',)}, 'margins is'),
    ({'model': InvoiceLine}, 'a child table prints with its document'),
    ({'report': InvoiceTotals, 'roles': ('viewer',)}, "roles must be among the report's roles"),
    ({'report': InvoiceTotals, 'main': (Table('rows', columns=('cost',)),)}, 'a report Table'),
])
def test_invalid_designs_fail_at_start(tmp_path, attributes, message):
    design = type('BadPrint', (PrintDesign,), attributes)
    with pytest.raises(ValueError, match=message):
        print_app(tmp_path, designs=[design])


@pytest.mark.parametrize('make, message', [
    (lambda: Words('x', align='middle'), 'align'),
    (lambda: Spacer('tall'), 'Spacer height'),
    (lambda: Watermark(text='A', html='B'), 'one of text, image or html'),
    (lambda: Watermark(text='A', size=200), 'Watermark size'),
    (lambda: Watermark(text='A', opacity=2), 'opacity'),
    (lambda: Watermark(text='A', rotate=180), 'rotate'),
    (lambda: Footnote(Words('x'), place='every_page'), 'every-page footnote height'),
    (lambda: Footnote(Words('x'), height='10mm'), 'height reserves'),
    (lambda: Footnote(), 'one or more blocks'),
    (lambda: Image(''), 'Image takes'),
    (lambda: PageNumber('Page'), 'PageNumber takes a format'),
])
def test_block_options_are_checked(make, message):
    with pytest.raises(ValueError, match=message):
        make()


def test_one_default_design_per_model_and_designs_need_authentication(tmp_path):
    class Other(TaxInvoicePrint):
        pass
    with pytest.raises(ValueError, match='already the default'):
        print_app(tmp_path, designs=[TaxInvoicePrint, Other])
    database = Database(tmp_path / 'plain.sqlite3', Registry(Customer, SalesInvoice, InvoiceLine))
    with pytest.raises(ValueError, match='require authentication'):
        Application(database, prints=[TaxInvoicePrint])


def test_print_is_its_own_permission_and_needs_read():
    policy = Policy(Registry(Customer, SalesInvoice, InvoiceLine), rules={
        ('viewer', SalesInvoice): Rule(('read', 'print')), ('editor', SalesInvoice): Rule(('read', 'update'))})
    assert policy.allows(User(1, 'a', 'admin'), SalesInvoice, 'print')
    assert policy.allows(User(2, 'v', 'viewer'), SalesInvoice, 'print')
    assert not policy.allows(User(3, 'e', 'editor'), SalesInvoice, 'print')
    with pytest.raises(ValueError, match='Write permissions require read access'):
        Policy(Registry(Customer, SalesInvoice, InvoiceLine), rules={('viewer', SalesInvoice): Rule(('print',))})


def test_the_catalog_and_schema_list_designs_by_permission(app):
    admin, editor, viewer = signed_in(app), signed_in(app, 'editor'), signed_in(app, 'viewer')
    # The default design comes first.
    assert [entry['name'] for entry in admin('GET', '/api/_prints')[1]['models']] == ['TaxInvoicePrint', 'ShortPrint']
    assert [entry['name'] for entry in editor('GET', '/api/_prints')[1]['models']] == ['TaxInvoicePrint', 'ShortPrint']
    assert viewer('GET', '/api/_prints')[1]['models'] == []
    assert 'prints' not in next(item for item in viewer('GET', '/api/schema')[1]['models'] if item['name'] == 'salesinvoice')
    entry = next(item for item in admin('GET', '/api/schema')[1]['models'] if item['name'] == 'salesinvoice')
    assert entry['prints'][0] == {'name': 'TaxInvoicePrint', 'title': 'Tax invoice', 'default': True}
    assert 'print' not in entry['permissions']
    report = next(item for item in editor('GET', '/api/schema')[1]['reports'] if item['name'] == 'InvoiceTotals')
    assert report['prints'] == [{'name': 'ReportPrint', 'title': 'ReportPrint', 'default': False}]


def test_a_record_prints_as_an_inline_pdf_or_a_download(app, stub_render):
    admin, viewer = signed_in(app), signed_in(app, 'viewer')
    record = add_invoice(admin)
    path = f"/api/salesinvoice/{record['id']}/prints/TaxInvoicePrint.pdf"
    status, content, headers = admin('GET', path)
    assert (status, content, headers[b'content-type']) == (200, STUB, b'application/pdf')
    assert headers[b'content-disposition'] == b"inline; filename*=UTF-8''INV-2026-00042.pdf"
    # Inline PDFs show only in the application's own frame; downloads stay sandboxed.
    assert headers[b'content-security-policy'] == b"default-src 'none'; frame-ancestors 'self'"
    status, _, headers = admin('GET', path + '?download=1')
    assert status == 200 and headers[b'content-disposition'].startswith(b'attachment;')
    assert headers[b'content-security-policy'] == b"default-src 'none'; sandbox"
    # The viewer reads the invoice, but its Rule does not name print.
    assert viewer('GET', f"/api/salesinvoice/{record['id']}")[0] == 200
    assert viewer('GET', path)[:2] == (403, {'error': 'You do not have permission for this operation'})
    # Unknown designs, designs of another model and missing records answer 404.
    assert admin('GET', f"/api/salesinvoice/{record['id']}/prints/Nope.pdf")[0] == 404
    assert admin('GET', f"/api/salesinvoice/{record['id']}/prints/ReportPrint.pdf")[0] == 404
    assert admin('GET', '/api/salesinvoice/999/prints/TaxInvoicePrint.pdf')[0] == 404
    assert admin('DELETE', path)[0] == 405


def test_a_report_prints_with_its_filters(app, stub_render):
    editor, viewer = signed_in(app, 'editor'), signed_in(app, 'viewer')
    add_invoice(signed_in(app), lines=1)
    path = '/api/_reports/InvoiceTotals/prints/ReportPrint'
    status, content, headers = editor('POST', path, {'filters': {'status': 'draft'}})
    assert (status, content) == (200, STUB)
    assert headers[b'content-disposition'] == b"inline; filename*=UTF-8''Invoices%20by%20customer.pdf"
    assert viewer('POST', path, {'filters': {}})[0] == 403
    assert editor('POST', '/api/_reports/InvoiceTotals/prints/TaxInvoicePrint', {})[0] == 404
    assert editor('POST', path, {'filters': {'status': 'lost'}})[0] == 422
    assert editor('GET', path)[0] == 405


def test_a_report_context_reads_every_page(app):
    customer = signed_in(app)('POST', '/api/customer', {'customer_name': 'Bulk'})[1]
    with app.database.transaction() as tx:
        for index in range(230):
            tx.create(SalesInvoice, name=f'B-{index:04}', customer=customer['id'], status='issued', grand_total='1.50')
    with app.business.context(account(app), readonly=True) as context:
        data = report_context(context, InvoiceTotals, {'status': 'issued'})
    assert len(data['report']['rows']) == 230 and data['report']['totals'] == {'grand_total': pytest.approx(345)}
    assert data['report']['filters'] == {'status': 'issued'}


def test_filing_a_copy_keeps_the_pdf_as_an_attachment(app, stub_render):
    admin = signed_in(app)
    record = add_invoice(admin)
    status, data, _ = admin('POST', f"/api/salesinvoice/{record['id']}/prints/TaxInvoicePrint/file", {})
    assert status == 201 and data['name'] == 'INV-2026-00042.pdf' and data['size'] == len(STUB)
    items = admin('GET', f"/api/salesinvoice/{record['id']}/attachments")[1]['items']
    assert [item['name'] for item in items] == ['INV-2026-00042.pdf']
    assert admin('GET', f"/api/salesinvoice/{record['id']}/attachments/{items[0]['id']}")[1] == STUB


def test_trusted_code_prints_through_its_context_with_the_users_permissions(app, stub_render):
    from evlet.auth import AccessError
    record = add_invoice(signed_in(app))
    with app.business.context(account(app), readonly=True) as context:
        assert context.print(TaxInvoicePrint, record['id']) == STUB
    with app.business.context(account(app, 'viewer'), readonly=True) as context:
        with pytest.raises(AccessError, match='permission'):
            context.print(TaxInvoicePrint, record['id'])


def test_without_the_print_extra_printing_answers_503(app, monkeypatch):
    import evlet.printing
    monkeypatch.setattr(evlet.printing, 'available', lambda: False)
    admin = signed_in(app)
    record = add_invoice(admin)
    status, data, _ = admin('GET', f"/api/salesinvoice/{record['id']}/prints/TaxInvoicePrint.pdf")
    assert (status, data) == (503, {'error': 'Printing is not installed on this server (pip install evlet[print])'})
    assert admin('GET', '/api/_prints')[1]['available'] is False
    assert admin('GET', '/api/schema')[1]['printing'] == {'available': False}


def render_while(monkeypatch, during):
    """Stub the PDF layout; while it runs, `during` saves from another thread. Returns what each save did."""
    import evlet.printing
    saves = []

    def render(design, context, business):
        outcome = {}

        def save():
            try:
                during()
                outcome['saved'] = True
            except Exception as exc:
                outcome['error'] = type(exc).__name__
        thread = threading.Thread(target=save)
        thread.start()
        thread.join(timeout=3)
        # A save still waiting after three seconds is held up by this render.
        saves.append('waiting' if thread.is_alive() else outcome.get('error', 'saved'))
        return STUB
    monkeypatch.setattr(evlet.printing, 'available', lambda: True)
    monkeypatch.setattr(evlet.printing, 'render', render)
    return saves


def test_other_saves_complete_while_a_record_prints_or_previews(app, monkeypatch):
    admin = signed_in(app)
    record = add_invoice(admin)
    saves = render_while(monkeypatch, lambda: app.database.update(Customer, record['customer'], note='changed during render'))
    assert admin('GET', f"/api/salesinvoice/{record['id']}/prints/TaxInvoicePrint.pdf")[:2] == (200, STUB)
    definition = design_to(ShortPrint, app.business.registry)
    result = app.business.prints.designer.preview(account(app), {'definition': definition, 'record': record['id']})
    assert result['size'] == len(STUB) and saves == ['saved', 'saved']


def test_filing_a_copy_refuses_a_record_that_changed_while_printing(app, monkeypatch):
    admin = signed_in(app)
    record = add_invoice(admin)
    path = f"/api/salesinvoice/{record['id']}/prints/TaxInvoicePrint/file"
    saves = render_while(monkeypatch, lambda: app.database.update(SalesInvoice, record['id'], posting_date='2026-11-04'))
    status, data, _ = admin('POST', path, {})
    assert saves == ['saved'] and status == 409 and 'changed while it was printing' in data['error']
    assert admin('GET', f"/api/salesinvoice/{record['id']}/attachments")[1]['items'] == []
    # A change to another record while printing keeps the copy.
    saves = render_while(monkeypatch, lambda: app.database.update(Customer, record['customer'], note='not the invoice'))
    status, data, _ = admin('POST', path, {})
    assert saves == ['saved'] and status == 201 and data['name'] == 'INV-2026-00042.pdf'


def test_fields_the_user_cannot_read_never_reach_the_template(app):
    record = add_invoice(signed_in(app))
    # The editor cannot read cost; the admin can. The show_if block is hidden for a draft.
    editor = print_html(app, ShortPrint, SalesInvoice, record['id'], 'editor')
    assert '1200' not in editor and '1,200' not in editor and 'Hidden' not in editor and 'Gulf Horizon' in editor
    assert '1200.00' in print_html(app, ShortPrint, SalesInvoice, record['id'])


def test_an_unreadable_name_falls_back_to_the_record_id(tmp_path):
    app = print_app(tmp_path, rules={('editor', SalesInvoice): Rule(('read', 'print'), read_fields=('customer', 'status'))})
    try:
        record = add_invoice(signed_in(app))
        doc = print_context(app, SalesInvoice, record['id'], 'editor')['doc']
        assert str(doc['name']) == str(doc['title']) == record['id']
        assert 'INV-2026-00042' not in repr(doc)
    finally:
        app.database.close()


def test_values_are_escaped_in_text_and_html_blocks(app):
    record = add_invoice(signed_in(app), name='<b>Acme</b> <img src="file:///etc/hosts">')
    html = print_html(app, ShortPrint, SalesInvoice, record['id'])
    assert '<b>Acme</b>' not in html and '&lt;b&gt;Acme&lt;/b&gt;' in html and '<img src="file' not in html
    # The block's own markup stays.
    assert '<p class="x">' in html


@pytest.mark.parametrize('format, markup', [
    ('Page {page} of {pages}', 'Page <span class="evlet-page"></span> of <span class="evlet-pages"></span>'),
    ('{page}/{pages}', '<span class="evlet-page"></span>/<span class="evlet-pages"></span>'),
    ('{0} of {1}', '<span class="evlet-page"></span> of <span class="evlet-pages"></span>'),
    ('<b>{page}</b> {x}', '&lt;b&gt;<span class="evlet-page"></span>&lt;/b&gt; {x}'),
])
def test_page_number_formats_become_page_counters(app, format, markup):
    record = add_invoice(signed_in(app), lines=1)
    compiler = Compiler(TaxInvoicePrint, print_context(app, SalesInvoice, record['id']), app.business)
    assert compiler.render_pagenumber(PageNumber(format)) == f'<p>{markup}</p>'
    assert '.evlet-page::before { content: counter(page); }' in compiler.css()


def test_numbers_money_dates_and_arabic_are_formatted():
    from markupsafe import Markup
    formats = Formats(TaxInvoicePrint, Markup)

    def shown(value, *args):
        return formats.number(value, *args).striptags()
    assert [shown('2036.5'), shown('5.0000'), shown('0.125'), shown('1250000'), shown('3.14159', 2)] == [
        '2,036.50', '5', '0.125', '1,250,000', '3.14']
    assert formats.money('5616.35', 'AED').striptags() == 'AED 5,616.35' and formats.money('5616.35').striptags() == '5,616.35'
    assert str(formats.date('2026-11-03')) == '<bdi dir="ltr">03-11-2026</bdi>'
    assert str(formats.ar('<x>')) == '<span lang="ar" dir="rtl">&lt;x&gt;</span>'


def test_printed_times_use_the_instance_timezone():
    from types import SimpleNamespace
    design = SimpleNamespace(date_format='%d-%m-%Y', currency='AED')
    utc, dubai = Formats(design, str), Formats(design, str, zone='Asia/Dubai')
    assert utc.date('2026-11-20T21:30:00.000000Z') == '<bdi dir="ltr">20-11-2026 21:30</bdi>'
    assert dubai.date('2026-11-20T21:30:00.000000Z') == '<bdi dir="ltr">21-11-2026 01:30</bdi>'
    # A Date has no time of day and never moves.
    assert dubai.date('2026-11-20') == '<bdi dir="ltr">20-11-2026</bdi>'


@pytest.mark.skipif(not available(), reason='needs the print extra: pip install evlet[print]')
def test_the_fetcher_loads_only_bundled_fonts_and_the_designs_assets():
    fetch = fetcher(TaxInvoicePrint)
    for url in ('file:///etc/hosts', 'http://127.0.0.1:8000/api/schema', 'https://example.com/a.png',
                'https://print.evlet.invalid/fonts/../x', 'https://print.evlet.invalid/assets/missing.png'):
        with pytest.raises(ValueError):
            fetch.fetch(url)
    assert fetch.fetch('https://print.evlet.invalid/fonts/NotoSans-Regular.woff2').read(4) == b'wOF2'


def test_designs_round_trip_through_json(app):
    for design in DESIGNS:
        data = {**design_to(design, app.business.registry), 'default': False}
        assert design_to(design_from(design.__name__ + 'Copy', data, app.business), app.business.registry) == data


@pytest.mark.parametrize('change, message', [
    ({'main': [{'type': 'chart'}]}, 'Each block has a type'),
    ({'main': [{'type': 'text', 'text': 'x', 'colour': 'red'}]}, 'does not take colour'),
    ({'main': [{'type': 'image', 'src': 'https://example.com/logo.png'}]}, 'data:image'),
    ({'watermark': {'image': 'file:///etc/hosts'}}, 'data:image'),
    ({'model': 'nothing'}, 'Choose a model'),
    ({'page': {'size': 'B9'}}, 'size is'),
    ({'footer': [{'type': 'pagenumber', 'format': 'Page'}]}, 'PageNumber takes a format'),
    ({'surprise': 1}, 'Unknown design option'),
])
def test_stored_definitions_are_checked(app, change, message):
    data = {**design_to(ShortPrint, app.business.registry), **change}
    with pytest.raises(ValueError, match=message):
        design_from('StoredPrint', data, app.business)


def test_stored_design_values_are_escaped(secured):
    from examples.playground.models import Invoice
    admin = client(secured)
    customer = admin('POST', '/api/customer', {'customer_name': '<script>x</script>', 'currency': 'AED'})[1]
    record = admin('POST', '/api/invoice', {'customer': customer['id'], 'reference': 'PO-2', 'total': '10.00'})[1]
    design = design_from('EscapePrint', {'model': 'invoice', 'main': [
        {'type': 'text', 'html': '<p>{{ doc.customer.customer_name }}</p>'},
        {'type': 'text', 'text': '{{ doc.customer.customer_name }}'}]}, secured.business)
    html = print_html(secured, design, Invoice, record['id'])
    assert '<script>' not in html and html.count('&lt;script&gt;x&lt;/script&gt;') == 2


def test_controls_previews_saves_and_removes_a_stored_design(secured, stub_render):
    admin, editor = client(secured), client(secured, 'editor')
    customer = admin('POST', '/api/customer', {'customer_name': 'Gulf <b>Horizon</b>', 'currency': 'AED'})[1]
    invoice = admin('POST', '/api/invoice', {'customer': customer['id'], 'reference': 'PO-1', 'total': '10.00', 'status': 'draft'})[1]
    status, listing, _ = admin('GET', '/api/_controls/prints')
    assert status == 200 and listing['available'] is True
    app_design = next(item for item in listing['designs'] if item['name'] == 'InvoicePrint')
    assert app_design['source'] == 'app' and app_design['definition']['model'] == 'invoice'
    assert 'invoice' in [model['name'] for model in listing['models']] and 'table' in listing['blocks']
    definition = {**app_design['definition'], 'title': 'Statement', 'default': False,
                  'main': [{'type': 'heading', 'text': 'Statement'}, {'type': 'text', 'html': '<p class="who">{{ doc.customer.customer_name }}</p>'}]}
    # A preview renders an unsaved definition against a record; the PDF waits under a token for this user only.
    status, preview, _ = admin('POST', '/api/_controls/prints/preview', {'definition': definition, 'record': invoice['id']})
    assert status == 200 and preview['url'].startswith('/api/_controls/prints/preview/')
    status, content, headers = admin('GET', preview['url'])
    assert (status, content, headers[b'content-type']) == (200, STUB, b'application/pdf')
    assert editor('GET', preview['url'])[0] == 404
    assert admin('GET', '/api/_controls/prints/preview/' + 'x' * 24 + '.pdf')[0] == 404
    assert admin('POST', '/api/_controls/prints/preview', {'definition': definition, 'record': 999})[0] == 404
    assert admin('POST', '/api/_controls/prints/preview', {'definition': definition, 'record': 'not an id'})[0] == 422
    assert admin('POST', '/api/_controls/prints/preview', {'definition': {**definition, 'main': [{'type': 'nope'}]}, 'record': 1})[0] == 422
    # An app's design cannot be overwritten; a stored one under its own name can.
    assert admin('PUT', '/api/_controls/prints/InvoicePrint', {'definition': definition})[0] == 422
    status, saved, _ = admin('PUT', '/api/_controls/prints/StatementPrint', {'definition': definition})
    assert status == 200 and saved['source'] == 'stored'
    assert [entry['name'] for entry in editor('GET', '/api/_prints')[1]['models']] == ['InvoicePrint', 'StatementPrint']
    assert editor('GET', f"/api/invoice/{invoice['id']}/prints/StatementPrint.pdf")[:2] == (200, STUB)
    with secured.database.transaction() as tx:
        rows = tx.connection.execute("SELECT detail FROM evlet_audit WHERE area='Print designs' AND target='StatementPrint'").fetchall()
    assert [row['detail'] for row in rows] == ['Added']
    # Only Controls opens the designer.
    assert editor('GET', '/api/_controls/prints')[0] == 404
    assert editor('PUT', '/api/_controls/prints/StatementPrint', {'definition': definition})[0] == 404
    assert admin('DELETE', '/api/_controls/prints/StatementPrint')[0] == 204
    assert [entry['name'] for entry in editor('GET', '/api/_prints')[1]['models']] == ['InvoicePrint']
    assert admin('DELETE', '/api/_controls/prints/StatementPrint')[0] == 404
