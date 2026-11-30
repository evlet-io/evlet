# Queries

```python
invoices = database.list(
    Invoice,
    filters={"total__gte": "100.00", "customer__name__icontains": "acme"},
    order_by=("-total", "id"),
    limit=20,
    offset=0,
)
count = database.count(Invoice, filters={"customer": customer.id})
```

Filter keys contain a field path and an optional operator separated by `__`.
A plain key means equality, including a field named `gt` or `contains`. Supported operators are `eq`, `ne`, `gt`, `gte`,
`lt`, `lte`, `between`, `in`, `nin`, `isnull`, `contains`, `icontains`, `nicontains` and `startswith`.
`ne` uses SQL inequality: it excludes NULL rows when compared with a non-NULL
value. `nin` (not in) and `nicontains` (not like) also match NULL, as "is not one of these" reads.
`between` takes `[first, last]`, both included. Use `isnull` explicitly for NULL values. Filters combine with AND. Link paths allow up to three relationship hops, for example
`invoice__customer__name`. Ordering accepts the same paths and a leading `-`
for descending order. IDs break ties when no ID order is supplied.

## Filter lists and child tables

Filters can also be a list. A list can name the same field twice and can match rows of a
child table (a `Table` declaration or a `ChildTable`):

```python
database.list(Item, filters=[
    ["disabled", "eq", False],
    ["standard_rate", "between", ["50.00", "900.00"]],
    # One price row must be wholesale and above 100.
    {"child": "prices", "match": "any", "where": [["price_list", "eq", "wholesale"], ["rate", "gt", "100.00"]]},
    # No barcode row may be a UPC.
    {"child": "barcodes", "match": "none", "where": [["barcode_type", "eq", "UPC"]]},
    # Shorthand for a group of one condition that any row meets.
    ["prices.customer", "eq", customer.id],
])
```

Each entry is `[field, operator, value]` or a child group. A group compiles to a correlated
`EXISTS` (`"match": "any"`, the default) or `NOT EXISTS` (`"none"`) on the child table's
indexed parent link, so a parent appears once however many rows match, and one row must meet
every condition of its group. Two groups on the same table are independent: each may be met by
a different row. Groups do not nest. There is no OR between conditions.

Each field kind takes these operators (the schema sends them as each field's `operators`):

| Kind | Operators |
|---|---|
| Text, LongText, Email, URL, Phone, Sequence | `eq` `ne` `in` `nin` `contains` `icontains` `nicontains` `startswith` `isnull` |
| Select, State, Link | `eq` `ne` `in` `nin` `isnull` |
| Integer, Decimal, Currency, Percent, Duration | `eq` `ne` `gt` `gte` `lt` `lte` `between` `in` `nin` `isnull` |
| Date, DateTime, Time | `eq` `ne` `gt` `gte` `lt` `lte` `between` `isnull` |
| Boolean | `eq` `ne` `isnull` |
| Tags, MultiSelect | `contains` `isnull` |
| AnyLink | `eq` `isnull`, and `ne` with null |
| RichText | `contains` `icontains` `nicontains` `isnull`, on its plain text |
| Image | `isnull` |

Any other operator for a field is refused with 422. `evlet.query.operators_for(model, name)`
returns the same list.

Queries allow at most 50 conditions (counting those inside child groups), 100 values in an `in`
or `nin` filter, four order fields,
and 100 returned rows. Trusted session queries (`tx.list`, `tx.count`, `tx.aggregate` and the
`database` forms) take [long `in` lists](#long-in-lists-in-trusted-code). Empty `in` lists match nothing; empty `nin` lists match everything. Use `isnull` for nulls
inside membership queries. Text matching treats `%` and `_` literally;
`icontains` uses SQLite's built-in ASCII case folding, not full Unicode folding.
Values are parameterized. Field paths and operators are checked against the
registry; callers cannot supply SQL. Query values receive type validation without
applying a field's business minimum/maximum or custom validator.

## Long `in` lists in trusted code

Batch jobs that verify or rebuild large tables often select rows by a long list of ids or
keys. A trusted session accepts `in` and `nin` lists of any length up to 30,000 values in all
for one query, for example `tx.count(Entry, filters={"id__in": ids})` with 10,000 ids. Each
value is validated and bound as its own parameter, so values never become SQL. The total
stays below SQLite's limit of 32,766 parameters per statement, with
room for the query's other values. Split a longer list with the standard library:

```python
from itertools import batched

for chunk in batched(ids, 30_000):
    total += tx.count(Entry, filters={"id__in": list(chunk)})
```

The design binds parameters rather than using a temporary table: it needs no schema writes,
so it also works in read-only transactions and needs no cleanup, and it runs the same SQL on
both databases.

Only trusted Python code gets long lists. HTTP lists and aggregates, `Context`, Eva, tools,
MCP and Connector keep the limit of 100 values per `in` or `nin`.

