# Derived values

A document works out its own values in `derive(self)`: line amounts, totals, a due date, one tax line per VAT rate. Each
field or Table it sets is marked `derived=True`.

```python
from decimal import Decimal as D

class Invoice(Model):
    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Currency(default=0)
        vat = Decimal(scale=4, default="0.05")
        amount = Currency(derived=True)

    class TaxLine(Child):
        vat = Decimal(scale=4)
        base = Currency()
        tax = Currency()

    lines = Table(Line, sums=("amount",))
    tax_lines = Table(TaxLine, derived=True)
    discount = Currency(derived=True)
    subtotal = Currency(derived=True)
    tax_total = Currency(derived=True)
    total = Currency(derived=True)

    def derive(self):
        bases = {}
        for line in self.lines:
            line.amount = (line.qty or 0) * (line.rate or 0)
            vat = line.vat or D(0)
            bases[vat] = bases.get(vat, D(0)) + line.amount
        self.tax_lines = [{"vat": vat, "base": base, "tax": base * vat} for vat, base in sorted(bases.items())]
        self.subtotal = sum(line.amount for line in self.lines)
        self.tax_total = sum(line.tax for line in self.tax_lines)
        self.discount = D(10) if self.subtotal > 100 else D(0)
        self.total = self.subtotal + self.tax_total - self.discount
```

`derive()` is ordinary Python, run from top to bottom. What it assigned can be read back in the next line, already
rounded.

## When it runs

On every write of the document (create, update, move, action) and every preview (`POST /api/_draft/{model}`), after the
caller's values are cleaned and fetched and before `@validate`
([order of a save](../concepts/calculations.md#order-of-a-save)). It does not run where a record keeps its saved results:
on any write of a released record, and on ordinary writes of a locked one ([Server writes](owned-tables.md#server-writes)).

Adding a derived field to a saved model needs its migration, like any field. Saved records get the value on their next
save.

## Rounding

An assigned number is rounded to its field: to the field's `scale`, or for a `Currency` to the places of its currency,
with the field's `rounding` (`"half_up"` by default for Currency, `"half_even"` for Decimal). Calculations run with 60
digits, so round in between only where your rules say so, with `quantize()` or
[`round_money`](currencies.md#decimal-places-per-currency). A float is refused; write `D("0.05")`.

## What it reads

* The document, its rows, its fetched values and query fields that do not depend on a derived value. Reading one that
  does raises an error naming both: `derive() read margin, which depends on total that derive() sets`.
* A value that is empty or that its field refuses, such as `12x` half typed in a preview, reads as `None`. Write
  `(line.qty or 0)`. While a required field is empty or a value is refused, a `TypeError` or arithmetic error in
  `derive()` is not reported, because the missing value already is.
* `self.context` is a read-only context. `self.context.session` (`get`, `list`, `count`, `related` and `aggregate`) looks
  up other records as trusted code, without the caller's permissions.
* `self.model` is the model class, and `line.model` the row model: use it for class attributes and shared helpers. A
  field, Table or class attribute named `model` takes its place.

Because it reads without permissions, leave a derived value out of `read_fields` for every role that may not see what it
is built from ([permissions](../concepts/calculations.md#permissions)).

## What it sets

* **Fields** marked `derived=True`, on the document and on rows people edit (`line.amount` above), at any depth. Adding,
  removing or reordering rows of a Table people edit raises `AttributeError`.
* **Tables** marked `derived=True`, as a list of dictionaries. Fields a row leaves out get their defaults and fetches. A
  row keeps the id of the saved row in the same place, so a Table that comes out the same is not rewritten. A row's own
  Table cannot be derived.
* Assigning anything else raises `AttributeError`.
* What it sets is checked like a value a caller sent: a `minimum`, a `max_length` or a Link that does not exist is an
  error under that field. A `ValidationError` it raises is reported the same way.

A `derived=True` field or Table without `derive()`, `derive()` without one, and `derived=True` on a query, State,
Sequence or standard field are a `ValueError` when the class is defined, and so is `derive()` on a row (`Child`) or on a
ledger model.

## Callers cannot write it

HTTP, `Context`, actions' callers, MCP and imports are refused a derived field or Table with `DERIVED_FIELD_WRITE: this
value is set by the record` (422), under the field (`lines.amount` on a row). `/api/schema` marks them `read_only`, and the
record page shows them without editing and never sends them.

A value people may override is an ordinary field that `derive()` reads: `typed_rate` for people, `rate` derived from it
or from the price list.

## Sums under a Table

`Table(Line, sums=("amount",))` names the row columns whose sum shows at the foot of the table. The browser adds up the
rows it shows; nothing is stored. A total the document needs is a derived field. To show those under the table, name them
in `totals=` ([Record layouts](record-layouts.md)).

## Trusted session writes

App code that writes through the transaction session (an action's or a `@state` hook's `self.context.session`, a job's
`tx`, `database.transaction()` of an application) gets the same derived values. `session.create`, `session.update` and
`session.delete` of a model that declares `derive()`, or of one of its Table rows, write the record, then settle the
document like any other write and return it. It runs without roles or row scopes, like the session write itself. A failure
raises and undoes that write even when the calling code catches it.

`children=` takes the document's Tables as the HTTP API does, as a full list of rows or a change set (`create`, `update`,
`delete`, `order`), and the document settles once:

```python
order = session.create(Order, customer=customer, children={"lines": [{"item": item, "qty": 2}]})
session.update(Order, order.id, children={"lines": {"delete": [line_id]}})
```

* A released record keeps its stored values and refuses `children=`. On a locked record, a session write does run
  `derive()`.
* `children=` is only for a model that declares `derive()` (`ValueError` otherwise). A model with a field named `children`
  takes it as that field.
* `session.maintenance()` is a raw repair: `derive()` does not run, so the repair must leave the derived values right.
* A session with no application behind it (a bare `Database`) refuses these writes with `ValueError`. Use
  `maintenance()` there.
