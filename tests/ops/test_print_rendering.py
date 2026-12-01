"""Real PDFs through WeasyPrint: page layout, footnotes, watermarks, fonts and the Playground's invoice and report."""

import pytest

from evlet.printing import Footnote, PageBreak, Watermark, available, document, document_context, markup
from evlet.printing import Text as Words
from support import client
from support_ops import LONG_ITEM, SalesInvoice, TaxInvoicePrint, account, add_invoice, print_app, print_context, signed_in

pytestmark = pytest.mark.skipif(not available(), reason='needs the print extra: pip install evlet[print]')
PX_TO_MM = 25.4 / 96


class EveryPage(TaxInvoicePrint):
    default = False
    footnote = Footnote(Words('Goods remain our property until paid'), place='every_page', height='10mm')
    watermark = Watermark(html='<b>{{ doc.name }}</b>', size=40)


class Letterhead(TaxInvoicePrint):
    default = False
    header_first = (Words('LETTERHEAD'),)
    first_margin_top = '40mm'
    main = (*TaxInvoicePrint.main, PageBreak(), Words('Terms on their own page'))
    watermark = Watermark(image='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
                          size=30, opacity=0.2)


@pytest.fixture(scope='module')
def app(tmp_path_factory):
    app = print_app(tmp_path_factory.mktemp('print'), designs=(TaxInvoicePrint, EveryPage, Letterhead))
    yield app
    app.database.close()


@pytest.fixture(scope='module')
def rendered(app):
    """Lay out one invoice per (design, lines, ...) once for the whole module."""
    call, done = signed_in(app), {}

    def render(design=TaxInvoicePrint, lines=3, **invoice):
        key = (design, lines, tuple(sorted(invoice.items())))
        if key not in done:
            record = add_invoice(call, lines=lines, number=f'INV-{len(done):05}', **invoice)
            done[key] = document(design, print_context(app, SalesInvoice, record['id']), app.business)
        return done[key]
    return render


def walk(box):
    yield box
    for child in getattr(box, 'children', ()) or ():
        yield from walk(child)


def classes(box):
    element = getattr(box, 'element', None)
    return (element.get('class') or '').split() if element is not None and hasattr(element, 'get') else []


def words(page):
    return ' '.join(box.text for box in walk(page._page_box) if isinstance(getattr(box, 'text', None), str)).split()


def joined(page):
    """The page's text with no spaces, so text split across boxes still compares."""
    return ''.join(words(page))


def outermost(page, name):
    found, seen = [], set()
    for box in walk(page._page_box):
        element = getattr(box, 'element', None)
        if getattr(box, 'element_tag', '') == 'div' and name in classes(box) and type(box).__name__ != 'LineBox' and id(element) not in seen:
            seen.add(id(element))
            found.append(box)
    return found


def content_bottom(page):
    """The lowest table row or totals block on a page."""
    return max((box.border_box_y() + box.border_height() for box in walk(page._page_box)
                if getattr(box, 'element_tag', '') == 'tr' or 'evlet-totals' in classes(box)), default=0)


def test_a_long_invoice_numbers_its_pages_and_repeats_its_header_and_watermark(rendered):
    doc = rendered(lines=70, item='Item {i}')
    assert len(doc.pages) == 3
    assert 'Page1of3' in joined(doc.pages[0]) and 'Page3of3' in joined(doc.pages[-1])
    for page in doc.pages:
        assert 'Sample' in words(page) and 'DRAFT' in words(page)
        marks = outermost(page, 'evlet-watermark')
        assert len(marks) == 1 and marks[0].border_width() == pytest.approx(page._page_box.width * 0.5, rel=0.02)
    # The watermark's condition: an issued invoice has none.
    assert 'DRAFT' not in words(rendered(lines=1, status='issued').pages[0])


# Line counts around page breaks: long and short rows, the footnote moving to a page of its own.
@pytest.mark.parametrize('lines', [1, 28, 60, 61, 70])
def test_the_footnote_sits_at_the_bottom_of_the_last_page(rendered, lines):
    doc = rendered(lines=lines, item=LONG_ITEM if lines % 2 else 'Item {i}')
    boxes = [(number, box.border_box_y(), box.border_box_y() + box.border_height(), page._page_box.content_box_y() + page._page_box.height)
             for number, page in enumerate(doc.pages, 1) for box in outermost(page, 'evlet-footnote')]
    # One footnote, in one piece, on the last page, flush with the bottom of the content area.
    assert len(boxes) == 1, boxes
    page, top, low, bottom = boxes[0]
    assert page == len(doc.pages) and abs(bottom - low) * PX_TO_MM < 0.5
    last = doc.pages[-1]._page_box
    # Never over the rows or totals of its page, and the totals are on that page too.
    assert content_bottom(doc.pages[-1]) <= top + 0.5
    totals = next(box for box in walk(last) if 'evlet-totals' in classes(box))
    # No space is reserved on earlier pages: they are full, and the one before the last is free only
    # for what moved on with the footnote (the totals and at most one row).
    rows = [box for box in walk(last) if getattr(box, 'element_tag', '') == 'tr']
    moved = (low - top) + totals.border_height() + max((row.border_height() for row in rows), default=0)

    def free(page):
        return page._page_box.content_box_y() + page._page_box.height - content_bottom(page)
    assert all(free(earlier) * PX_TO_MM < 10 for earlier in doc.pages[:-2])
    if len(doc.pages) > 1:
        assert free(doc.pages[-2]) < moved + 8 / PX_TO_MM


def test_an_every_page_footnote_and_an_html_watermark_repeat_on_each_page(rendered):
    doc = rendered(EveryPage, lines=70)
    assert len(doc.pages) > 1
    for page in doc.pages:
        assert 'property' in words(page) and any(word.startswith('INV-') for word in words(page))


def test_a_first_page_header_page_breaks_and_an_image_watermark(rendered):
    doc = rendered(Letterhead, lines=2)
    assert len(doc.pages) == 2
    assert 'LETTERHEAD' in words(doc.pages[0]) and 'LETTERHEAD' not in words(doc.pages[1])
    assert 'Sample' in words(doc.pages[1]) and 'Terms' in words(doc.pages[1])
    assert any(type(box).__name__ == 'InlineReplacedBox' for box in walk(doc.pages[0]._page_box))


def test_long_text_wraps_numbers_never_wrap_and_arabic_uses_the_bundled_font(rendered):
    doc = rendered(lines=2, item='SN-' + 'A7F3' * 40, name='شركة أفق الخليج للمقاولات')
    page = doc.pages[0]._page_box
    right = page.content_box_x() + page.width
    assert all(box.border_box_x() + box.border_width() <= right + 1 for box in walk(page) if getattr(box, 'element_tag', '') == 'td')
    amounts = [box.text for box in walk(page) if isinstance(getattr(box, 'text', None), str) and box.text.startswith('AED')]
    assert amounts and all(text.startswith('AED ') for text in amounts) and 'AED 10.00' in amounts
    # The bundled fonts are embedded, so the PDF looks the same on every server.
    content = doc.write_pdf(uncompressed_pdf=True)
    assert b'+Noto-Sans-Arabic' in content and b'+Noto-Sans' in content


def test_an_editor_downloads_the_playground_invoice_and_report_as_pdfs(secured):
    from examples.playground.models import Invoice
    from examples.playground.prints import InvoicePrint
    admin, editor, viewer = client(secured), client(secured, 'editor'), client(secured, 'viewer')
    customer = admin('POST', '/api/customer', {'customer_name': 'Gulf Horizon Contracting', 'currency': 'AED'})[1]
    status, record, _ = admin('POST', '/api/invoice', {'customer': customer['id'], 'reference': 'PO-55120', 'total': '5616.35',
                                                       'posting_date': '2026-11-03', 'status': 'sent'})
    assert status == 201, record
    status, content, headers = editor('GET', f"/api/invoice/{record['id']}/prints/InvoicePrint.pdf")
    assert status == 200 and content.startswith(b'%PDF') and len(content) > 1000
    assert headers[b'content-disposition'] == f"inline; filename*=UTF-8''{record['name']}.pdf".encode()
    assert viewer('GET', f"/api/invoice/{record['id']}/prints/InvoicePrint.pdf")[0] == 403
    status, content, _ = editor('POST', '/api/_reports/InvoicesByStatus/prints/InvoicesByStatusPrint', {'filters': {'status': 'sent'}})
    assert status == 200 and content.startswith(b'%PDF') and len(content) > 1000
    business, person = secured.business, account(secured)
    with business.database.transaction() as tx:
        context = document_context(business, tx, person, Invoice, business.policy.record(tx, person, Invoice, record['id']))
    html, _ = markup(InvoicePrint, context, business)
    assert 'AED 5,616.35' in html and 'DRAFT' not in html
