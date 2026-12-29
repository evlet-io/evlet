# Calculations

A model says what a document holds and what must be true of it. Values the document works out, such as line
amounts and totals, are plain Python in its `derive(self)` method. They run on the server, on every save and
every preview, and no caller can write them. There is no formula language and nothing is calculated in the
browser: a page that wants totals before saving asks the server for a preview.

## Four ways to fill a field

| A field that | Declare | Who may change it |
| --- | --- | --- |
| Starts with a fixed value | `default=` | Anyone who may write the field |
| Copies a value from a linked record | `fetch="customer.currency"` | Anyone who may write the field; nobody with `read_only=True` |
| Is worked out from the document | `derived=True`, set in `derive()` | Only the document |
| Is read from other records each time | `query=` with `stored=False` | Nobody |

```python
from datetime import timedelta

from evlet import Child, Currency, Date, Decimal, Integer, Link, Model, Table, Text, ValidationError, validate

class Customer(Model):
    name = Text(required=True)
    credit_days = Integer(default=30)

class Invoice(Model):
    class Line(Child):
        item = Text(required=True)
        qty = Decimal(scale=2, default=1)
        rate = Currency(default=0)
        amount = Currency(derived=True)

    customer = Link(Customer, required=True)
    credit_days = Integer(fetch="customer.credit_days")
    issued_on = Date(required=True)
    due_on = Date(derived=True)
    lines = Table(Line, min_rows=1, sums=("amount",))
    total = Currency(derived=True)

    def derive(self):
        for line in self.lines:
            line.amount = (line.qty or 0) * (line.rate or 0)
        self.total = sum(line.amount for line in self.lines)
        if self.issued_on:
            self.due_on = self.issued_on + timedelta(days=self.credit_days or 0)

    @validate
    def has_a_value(self):
        if not self.total:
            raise ValidationError({"lines": "Enter at least one amount"})
```

[Derived values](../guides/derived-values.md) covers `derive()` in full, and [validation](../guides/validation.md)
covers the checks.

## Order of a save

1. The caller's values are cleaned: types, scale, bounds.
2. `fetch=` copies from linked records.
3. Query fields that read nothing `derive()` sets.
4. `derive()`.
5. `fetch=` through a Link that `derive()` set, then the remaining query fields.
6. Field checks: required values, Links, table limits.
7. `@validate` methods, which see the final values.

An error at any step is returned under its field and nothing is written.

## Copies from a linked record

`fetch="link.field"` fills the field when the link is chosen and again when it changes to another record. A
value the caller sends in the same write is kept, and so is one a person edited later while the link stays the
same. With `read_only=True` the copy is refreshed on every save. With `stored=False` nothing is stored: every
read shows the linked record's value now.

A fetch goes through one Link. For a value further away, or one that depends on two fields, look the record up in
`derive()` with `self.context.session.get(Model, id)`.

## Query fields

```python
from evlet import Child, Decimal, Link, depends

class OrderLine(Child):
    item = Link(Item, required=True)
    warehouse = Link(Warehouse, required=True)

    @depends("item", "warehouse")
    def stock(self):
        page = self.context.list(StockBalance, filters={"item": self.item, "warehouse": self.warehouse}, limit=1)
        return page["rows"][0]["actual_qty"] if page["rows"] else None

    available_qty = Decimal(query=stock, stored=False)
```

A query field reads other records, with the permissions of whoever is looking. `@depends` names the values it uses, and it is empty while one of them is.
A query that depends on a derived value runs after `derive()`, so `derive()` cannot read it; the error names
both fields.

## Previews

`POST /api/_draft/{model}` settles a draft exactly as a save would and writes nothing. The generated screens ask for
one each time an edit is committed (a field left, an option picked), and so can
[your own pages](../guides/custom-pages.md). A preview is asked for long before a form is complete, so `derive()`
meets empty values: write `(line.qty or 0)`.

## Rounding

A value `derive()` assigns is rounded to its field: the field's `scale`, or for a `Currency` the places of its
currency ([decimal places](../guides/currencies.md#decimal-places-per-currency)), with the field's `rounding`.
That is `"half_up"` by default for Currency and `"half_even"` for Decimal. Numbers a caller sends are never rounded:
too many places is an error. Use Python's `decimal.Decimal` for constants; a float is refused.

## Saved results

Reading a record never recalculates it. A stored value changes only when the document is saved, so changing
`derive()`, a price list or a customer leaves saved invoices as they are until their next save.

* A **released** record keeps its derived values on every write. To change them, move it out of the released
  set.
* A **locked** record keeps them on ordinary writes, which can only change `versioned=False` fields.

After changing `derive()`, saved records that should follow are saved again in a data step of a migration
([Recalculating stored values](../reference/migrations.md#recalculating-stored-values)).

## Permissions

`derive()` is trusted code: it reads the whole document and any record, whoever saves. A role sees a derived
value unless its rule leaves it out of `read_fields`. Evlet does not know what `derive()` read, so **a value built
from an input a role may not see has to be left out of that role's `read_fields` too**:

```python
permissions = {
    "admin": Rule(("read", "create", "update", "delete")),
    "sales": Rule(("read", "create", "update"), read_fields=("customer", "lines", "total")),  # cost, margin left out
}
```

## Conditions

Moves, actions, approvals and measures take a small condition over the saved record, such as
`when=F("total") > 0`. They answer yes or no and never fill a field. [Conditions](../reference/conditions.md) lists what
they can say.
