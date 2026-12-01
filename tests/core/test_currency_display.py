"""How currencies are shown per site: the setting and its image checks, the schema, audit, who may change it, CSV and print."""

import json

import pytest

from evlet import currency_decimals, set_currency_display
from evlet.currencies import check, check_image, image_size, money_html
from evlet.printing import available as print_available
from support import client
from support_core import add_user, data_uri, png, save, save_currencies, webp


# Image checks

def test_png_and_webp_are_read_by_their_bytes():
    assert image_size(png(24, 18)) == ('image/png', 24, 18)
    assert image_size(webp(20, 12)) == ('image/webp', 20, 12)
    # The type comes from the bytes, not from what the data: URI claims.
    assert check_image(data_uri(webp(), 'image/png')).startswith('data:image/webp;base64,')


@pytest.mark.parametrize('content, kind, message', [
    (b'GIF89a' + b'\x00' * 40, 'image/png', 'Use a PNG or WebP image'),
    (b'\x89PNG\r\n\x1a\n' + b'not really a png at all', 'image/png', 'cut short or damaged'),
    (png()[:-4] + b'\x00\x00\x00\x00', 'image/png', 'checksum'),
    (png() + b'trailing', 'image/png', 'follows its end'),
    (png(129, 16), 'image/png', '129 x 16 pixels'),
    (png(16, 16, extra=b'k\x00' + b'x' * 33 * 1024), 'image/png', 'at most 32 KB'),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', 'image/svg+xml', 'SVG is not accepted'),
])
def test_wrong_type_too_large_and_fake_images_are_refused(content, kind, message):
    with pytest.raises(ValueError, match=message):
        check_image(data_uri(content, kind))


def test_values_are_normalized_and_defaults_drop_out():
    assert check({'USD': {'symbol': '$'}, 'EUR': {'symbol': '€', 'position': 'suffix', 'space': False}, 'INR': {}}) == {
        'EUR': {'symbol': '€', 'image': None, 'position': 'suffix', 'space': False, 'tint': False, 'decimals': 2},
        'USD': {'symbol': '$', 'image': None, 'position': 'prefix', 'space': True, 'tint': False, 'decimals': 2}}
    for bad, message in (({'aed': {}}, 'ISO 4217'), ({'AED': {'symbol': '<b>'}}, 'without < or >'),
                         ({'AED': {'position': 'left'}}, 'prefix or suffix'), ({'AED': {'colour': 'red'}}, 'send symbol'),
                         ({'AED': {'space': 'yes'}}, 'true or false'), ([], 'object keyed')):
        with pytest.raises(ValueError, match=message):
            check(bad)


def test_money_html_embeds_the_image_and_isolates_rtl_symbols():
    image = data_uri(png())
    html = money_html({'AED': {'symbol': 'AED', 'image': image, 'position': 'prefix', 'space': True, 'tint': True}}, 'AED', '1,234.50')
    assert html == f'<img class="evlet-currency" src="{image}" alt="AED"> 1,234.50'
    html = money_html({'AED': {'symbol': 'د.إ', 'image': None, 'position': 'suffix', 'space': True, 'tint': False}}, 'AED', '1,234.50')
    assert html == '1,234.50 <bdi>د.إ</bdi>'
    assert money_html({}, 'USD', '9.00') == 'USD 9.00'
    assert money_html({'USD': {'symbol': '<x>', 'image': None, 'position': 'prefix', 'space': False, 'tint': False}}, 'USD', '9') == '&lt;x&gt;9'


def test_print_money_uses_the_site_display_and_each_currencys_places():
    from markupsafe import Markup
    from evlet.printing import Formats

    class Design:
        currency = None
    image = data_uri(png())
    formats = Formats(Design, Markup, {'AED': {'symbol': 'AED', 'image': image, 'position': 'suffix', 'space': True, 'tint': False}})
    assert str(formats.money('5616.35', 'AED')) == f'<bdi dir="ltr">5,616.35 <img class="evlet-currency" src="{image}" alt="AED"></bdi>'
    assert formats.money('5616.35', 'USD').striptags() == 'USD 5,616.35'
    site = {'XCL': {'symbol': 'XCL', 'image': None, 'position': 'prefix', 'space': True, 'tint': False, 'decimals': 5}}
    plain = Formats(Design, str, site)

    def shown(value, code):
        return plain.money(value, code).replace('<bdi dir="ltr">', '').replace('</bdi>', '')
    assert [shown('1234.5', 'KWD'), shown('1234.5', 'JPY'), shown('0.12345', 'XCL'), shown('5616.35', 'AED'), shown('7', None)] == [
        'KWD 1,234.500', 'JPY 1,235', 'XCL 0.12345', 'AED 5,616.35', '7.00']


def test_csv_cells_carry_exactly_the_currencys_places():
    from evlet.forms import money_cell

    class Column:
        def __init__(self, unit, type='currency'):
            self.unit, self.type = unit, type
    assert [money_cell('1.5', Column('KWD')), money_cell('100.00', Column('JPY')), money_cell('2.5', Column('AED')),
            money_cell('2.5', Column(None)), money_cell('2.5', Column('KWD', 'decimal'))] == ['1.500', '100', '2.50', '2.5', '2.5']


# The setting over HTTP, on the Playground

def audit(app, column='detail'):
    with app.database._connection() as connection:
        return [row[0] for row in connection.execute(f"SELECT {column} FROM evlet_audit WHERE area='Display' ORDER BY id")]


def test_the_setting_reaches_the_schema_and_the_audit_log_and_resets(secured):
    admin = client(secured)
    image = data_uri(png(20, 20))
    status, payload, _ = save_currencies(admin, {'AED': {'image': image, 'tint': True}, 'USD': {'symbol': '$', 'position': 'prefix', 'space': False}})
    assert status == 200, payload
    assert admin('GET', '/api/schema')[1]['currency_display'] == {
        'AED': {'symbol': 'AED', 'image': image, 'position': 'prefix', 'space': True, 'tint': True, 'decimals': 2},
        'USD': {'symbol': '$', 'image': None, 'position': 'prefix', 'space': False, 'tint': False, 'decimals': 2}}
    assert client(secured, 'editor')('GET', '/api/schema')[1]['currency_display']['USD']['symbol'] == '$'
    assert admin('GET', '/api/_controls/state')[1]['settings']['display.currencies']['value']['AED']['image'] == image
    assert audit(secured) == ['Changed AED, USD']
    # The audit row names the image by type, size and hash; the bytes stay out of it.
    after = audit(secured, 'after')[0]
    assert json.loads(after)['AED']['image'].startswith('image/png, ') and 'sha256' in after and 'base64' not in after
    assert save_currencies(admin, None)[0] == 200
    assert 'currency_display' not in admin('GET', '/api/schema')[1]
    assert audit(secured)[-1] == 'Reset AED, USD to the default'


def test_a_fake_or_oversized_image_is_refused_and_nothing_is_saved(secured):
    admin = client(secured)
    status, payload, _ = save_currencies(admin, {'AED': {'image': data_uri(b'\x89PNG\r\n\x1a\n<script>', 'image/png')}})
    assert status == 422 and 'damaged' in payload['fields']['changes.0']
    status, payload, _ = save_currencies(admin, {'AED': {'image': data_uri(png(200, 40))}})
    assert status == 422 and '200 x 40 pixels' in payload['fields']['changes.0']
    assert 'currency_display' not in admin('GET', '/api/schema')[1]


def test_only_admins_change_how_currencies_are_shown(secured):
    admin = client(secured)
    assert admin('POST', '/api/_controls/roles', {'id': 'ops', 'base': 'editor', 'description': 'Runs the instance'})[0] == 201
    assert admin('PATCH', '/api/_controls/roles/ops', {'opens_controls': True})[0] == 200
    ops = add_user(secured, 'ops', 'opsuser')
    status, payload, _ = save_currencies(ops, {'USD': {'symbol': '$'}})
    assert status == 403 and payload['error'] == 'Only an admin can change how currencies are shown.'
    # Other settings stay open to roles that open Controls.
    assert save(ops, ('setting', 'unsaved.server_days', 20))[0] == 200
    assert client(secured, 'editor')('POST', '/api/_controls/overrides', {'changes': []})[0] == 404
    assert 'currency_display' not in admin('GET', '/api/schema')[1]


def test_report_csv_keeps_plain_numbers_and_names_the_code(secured):
    admin = client(secured)
    assert save_currencies(admin, {'AED': {'image': data_uri(png())}})[0] == 200
    customer = admin('POST', '/api/customer', {'customer_name': 'Gulf Horizon Contracting', 'currency': 'AED'})[1]
    status, record, _ = admin('POST', '/api/invoice', {'customer': customer['id'], 'reference': 'PO-1', 'total': '5616.35',
                                                       'posting_date': '2026-11-03', 'status': 'sent'})
    assert status == 201, record
    status, content, _ = admin('POST', '/api/_reports/SalesByCustomer/export.csv', {'filters': {'status': 'sent'}})
    assert status == 200, content
    lines = content.decode('utf-8-sig').splitlines()
    assert lines[0] == 'Customer,Invoices,Total (AED)' and lines[1].endswith(',1,5616.35')
    assert 'base64' not in content.decode() and '<img' not in content.decode()


@pytest.mark.skipif(not print_available(), reason='needs the print extra: pip install evlet[print]')
def test_a_pdf_shows_the_image_symbol_at_text_height(secured):
    from evlet import User
    from evlet.printing import document, document_context
    from examples.playground.models import Invoice
    from examples.playground.prints import InvoicePrint
    admin = client(secured)
    assert save_currencies(admin, {'AED': {'image': data_uri(png(24, 24))}})[0] == 200
    customer = admin('POST', '/api/customer', {'customer_name': 'Gulf Horizon Contracting', 'currency': 'AED'})[1]
    record = admin('POST', '/api/invoice', {'customer': customer['id'], 'reference': 'PO-55120', 'total': '5616.35',
                                            'posting_date': '2026-11-03', 'status': 'sent'})[1]
    business = secured.business
    with business.database.transaction() as tx:
        row = tx.connection.execute("SELECT id FROM evlet_users WHERE username = 'admin'").fetchone()
        person = User(row['id'], 'admin', 'admin')
        doc = document(InvoicePrint, document_context(business, tx, person, Invoice, business.policy.record(tx, person, Invoice, record['id'])), business)

    def walk(box):
        yield box
        for child in getattr(box, 'children', ()) or ():
            yield from walk(child)
    boxes = [box for box in walk(doc.pages[0]._page_box) if type(box).__name__ == 'InlineReplacedBox'
             and 'evlet-currency' in (box.element.get('class') or '')]
    # A replaced box 0.8em of the surrounding text high, not the image's 24 pixels.
    assert boxes and all(box.element.get('alt') == 'AED' and box.height < 20 for box in boxes)
    status, content, _ = admin('GET', f"/api/invoice/{record['id']}/prints/InvoicePrint.pdf")
    assert status == 200 and content.startswith(b'%PDF') and b'/Subtype /Image' in content


def test_trusted_code_sets_the_display_and_the_playground_starts_with_its_currencies(secured, tmp_path):
    path = tmp_path / 'symbol.png'
    path.write_bytes(png(18, 18))
    saved = set_currency_display(secured, {'AED': {'image': path}, 'USD': {'symbol': '$', 'image': png(), 'position': 'suffix'}}, actor='setup')
    assert saved['AED']['image'].startswith('data:image/png;base64,') and saved['USD']['position'] == 'suffix'
    assert audit(secured, 'actor') == ['setup']
    with pytest.raises(Exception, match='Use a PNG or WebP image'):
        set_currency_display(secured, {'AED': {'image': b'GIF89a' + b'\x00' * 20}})
    assert set_currency_display(secured, None) == {}
    from evlet.cli.playground import playground_app
    app = playground_app(tmp_path)
    displays = app.business.controls.settings['display.currencies']
    # The demo's client credit unit has 5 places; its KWD customers keep ISO's 3.
    assert 'AED' not in displays and displays['XCR']['decimals'] == 5 and currency_decimals('KWD', displays) == 3
    app.database.close()
