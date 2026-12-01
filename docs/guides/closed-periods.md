# Closed periods

`Meta.period` names the stored Date or DateTime field that places a record in a period.
A lock date closes every period on or before it. `Meta.period_scope` optionally names a stored
Link whose records each have their own lock too, such as one per company.

```python
class Invoice(Model):
    class Meta:
        period = "posting_date"
        period_scope = "company"   # optional
```

Admins set the locks in Controls, Periods ([Periods](#periods-in-controls)). The lock that
applies to a record is the later of the instance lock and its scope record's lock. A
DateTime is read in the instance timezone.

Every writer is refused, trusted Python included, when the saved date or the new date is on or
before the lock: creating a record dated in a closed period, changing or deleting one in it,
moving a date into or out of it, moves and corrections on such a document, and rows a
`@release` or `@release.exit` hook posts dated in it (the error is then on that row's period field). The error is on the period field: `"This date is in a closed period (locked up to
31-03-2026)"`, a 422 over HTTP and a `ValidationError` in Python. A record with no date is in
no period.

One move passes: a move within the release (from one `release=True` step to another, such as
unpaid to paid), which changes only the State, `versioned=False` fields and `tracking="exclude"`
fields. A closed period
protects content, not process ([Moves within the release](hooks-and-releases.md#moves-within-the-release)).
Such a move also keeps the record's saved results, so it does not recalculate.

For a migration or a data repair, trusted code opens closed periods for one block. The reason
is required, logged on the `evlet.periods` logger and written to the audit log. No route
reaches it.

```python
with database.transaction() as tx, tx.unlocked_periods("Load March from the old system"):
    tx.create(Invoice, posting_date=date(2026, 3, 10), customer=customer_id)

with business.context(user) as context, context.unlocked_periods("Fix a mistyped date"):
    context.update(Invoice, invoice_id, posting_date="2026-03-11")
```

## Reading and setting locks from code

Trusted code reads the lock that applies, and sets one, with `evlet.periods` (0.4.22). A month-end action or a job
closes periods without anyone opening Controls:

```python
from datetime import date
from evlet import periods

periods.lock_date(context, Invoice)                       # the instance lock, or None
periods.lock_date(context, Invoice, company_id)           # the later of the instance lock and that company's lock

class Closing(Model):
    @action
    def close(self):
        periods.set_lock(self.context, Invoice, self.company, self.up_to, "Month end closing")
```

`lock_date(context, model, scope_id=None)` takes a document context (`business.context(user)`, `self.context`) or a
transaction session. `model` has `Meta.period`; `scope_id` is a record of its `Meta.period_scope` Link's target, or
None for the instance lock. It returns a `datetime.date` or None. Reading a lock needs no permission.

`set_lock(context, model, scope_id, date, reason)` saves the lock of one scope (`date=None` opens every period of it)
in the context's transaction and returns the scope's earlier lock date. It writes the same `evlet_period_locks` row
and the same audit row as the [Periods page](#periods-in-controls), area `Periods`, with the reason after the detail
(`"Locked up to 31-03-2026: Month end closing"`), and the next write in the transaction sees the new lock. It
follows the page's rules:

- Trusted code only: an action, a prompt's `submit()`, a state hook, a job, a script, or code inside
  `evlet.trusted()`. A caller served over HTTP (a route, a tool, MCP) is refused with 403.
- Moving a lock later needs no role. Moving it earlier or opening it reopens closed periods, so only a user with
  the admin role may: anyone else gets 403 (`Only an admin can move a period lock earlier or open closed periods`).
- The reason is required. A read-only context, a `datetime` in place of a date, a model without `Meta.period`, a
  `scope_id` on a model without `Meta.period_scope` and a scope record that does not exist are refused.
- Locks are not records, so no Activity entry is written; the audit row is the history, as on the page.

The 0.4.21 internal form `set_lock(connection, scope_key, date, actor)` still works, with a `DeprecationWarning`;
`evlet.periods.save_lock` is its new name.

## Periods in Controls

Models with `Meta.period` are listed on the
Periods page with the date field that places a record in a period and, with `Meta.period_scope`,
the model whose records each have their own lock. The page shows every lock (all records, or one
scope record such as a company), who set it and when, and the last 50 changes.

Only admins set a lock, with the recent two-step code every Controls change asks. A lock saves at
once and applies to every process and script right away: it is read from `evlet_period_locks` in
the writing transaction. Each change writes an audit row in area `Periods` ("Locked up to
31-03-2026" or "Opened") with the earlier and the new date. Overrides in Controls never change
locks, and trusted code that writes a closed period with `unlocked_periods(reason)` writes an
audit row too.
Trusted code sets the same locks with `evlet.periods.set_lock(context, model, scope_id, date, reason)`, under the
same rules (moving a lock earlier is for an admin), and its audit row carries the reason
([Reading and setting locks from code](#reading-and-setting-locks-from-code)).

