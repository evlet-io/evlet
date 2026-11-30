# Ledger models

Some tables hold many rows that only trusted Python writes: movements, positions and balances,
points, meter readings. As normal models they carry columns and machinery they never use: text
record ids, `name` and `title`, record times, revisions, unsaved changes, forms and generated
screens. A **ledger model** drops all of that. It is still a model and a table, declared and
migrated the same way, but stored lean and with no public surface.

A ledger model computes nothing. Rows are stored exactly as given, and the business logic that
decides them stays in the app.

```python
from evlet import Date, Decimal, Activity, Link, Model, Text

class PointMove(Model):
    member = Link(Member, required=True)
    on_date = Date(required=True)
    reason = Text(default='')
    points = Decimal(scale=2, required=True)

    class Meta:
        ledger = True
        append_only = True              # the database refuses UPDATE and DELETE
        activity = None                  # or Activity(), Activity(tamper_evident=True)
        timestamps = 'created'          # None (default), "created", "modified" or "both"
        indexes = [('member', 'on_date')]
        period = 'on_date'              # closed periods, as for any model

class PointBalance(Model):              # a cache the app keeps up to date
    member = Link(Member, required=True)
    points = Decimal(scale=2, required=True)

    class Meta:
        ledger = True
        timestamps = 'modified'
        indexes = [(('member',), {'unique': True})]
```

## In short

`Meta.ledger = True` makes a lean model for high-volume rows that trusted Python writes, such as
movements and balances: an integer `id` the database assigns, the declared columns and nothing
else, no public surface, and optional `append_only`, `activity`, `timestamps`, `indexes` and
`period`. Transactions also take named locks on business keys with `tx.lock(...)`, and reserve
ledger ids with `tx.reserve_ids(model, count)` so the rows of one batch can link to each other. See
[Write to a ledger](../guides/ledger.md).

## How it fits

`Meta.ledger = True` is a storage mode of `Model`, not a second persistence API. A ledger model is
declared, registered and migrated like any model and read through the same session, measures and
reports, but its table holds an integer id the database assigns and the declared columns only, and
`Meta.api` is forced to `None`, so every caller surface already leaves it out. Append-only tables use
database triggers, as `evlet_audit` and `evlet_activity` do. Named locks (`tx.lock`) only check that a
write transaction is open on SQLite, whose writers are already serialised. The framework adds no
finance or stock concepts; balancing, reversals and cache rebuilds are app code. See [ledger models](../guides/ledger.md).

