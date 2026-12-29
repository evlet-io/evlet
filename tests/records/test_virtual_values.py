"""Virtual values (stored=False) on Records read through a Context: as the HTTP detail shows them, calculated on demand."""

from decimal import Decimal as D

from evlet import Child, Decimal, Model, Table, Text, depends
from support import client
from support_records import ADMIN, ALL


class Invoice(Model):
    permissions = ALL

    class Line(Child):
        amount = Decimal(scale=2, default=0)

        @depends('amount')
        def halved(self):
            return self.amount / 2
        half = Decimal(scale=2, query=halved, stored=False)

    lines = Table(Line)
    total = Decimal(scale=2, derived=True)
    paid = Decimal(scale=2, default=0)

    def derive(self):
        self.total = sum(line.amount for line in self.lines)

    @depends('paid', 'total')
    def settled(self):
        return 'paid' if self.paid >= self.total else 'unpaid'
    payment_status = Text(query=settled, stored=False)


def test_a_record_reads_its_virtual_values_as_the_http_detail_does(serve):
    app = serve(Invoice)
    with app.business.context(ADMIN) as context:
        record_id = context.create(Invoice, paid='10', children={'lines': [{'amount': '30'}]}).id
    _, detail, _ = client(app)('GET', f'/api/invoice/{record_id}')
    assert (detail['payment_status'], detail['children']['lines'][0]['half']) == ('unpaid', '15.00')
    with app.business.context(ADMIN) as context:
        record = context.get(Invoice, record_id)
        # A row reads its virtual value before the record has read any.
        assert record.lines[0].half == D('15.00') and record.payment_status == 'unpaid'
        # After a write the record reads the new values, calculated again.
        record.paid = D('30')
        record.save()
        assert record.payment_status == 'paid'
        record.reload()
        assert record.payment_status == 'paid' and record.lines[0].half == D('15.00')


def test_listing_records_calculates_nothing_until_a_virtual_value_is_read(serve):
    app = serve(Invoice)
    with app.business.context(ADMIN) as context:
        for index in range(50):
            context.create(Invoice, paid=str(index), children={'lines': [{'amount': '10'}]})
    calls = []
    real = app.business.virtual_values

    def virtual_values(*args, **kwargs):
        calls.append(args[1])
        return real(*args, **kwargs)
    app.business.virtual_values = virtual_values
    with app.business.context(ADMIN) as context:
        rows = context.list(Invoice, limit=50)['rows']
        assert len(rows) == 50 and [str(row.paid) for row in rows[:2]] == ['0.00', '1.00']
        assert calls == []
        assert [row.payment_status for row in rows[9:12]] == ['unpaid', 'paid', 'paid']
        assert rows[9].payment_status == 'unpaid'
        assert calls == [Invoice] * 3
