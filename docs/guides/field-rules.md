# Field rules and suggestions

Formulas can also suggest a starting value, and rules can make a field apply, be required,
visible or locked only in some cases. See [calculations](../concepts/calculations.md) for how
the plan runs and the [formula language](../reference/formulas.md) for the expressions.

## Initial suggestions

`initial=` suggests a value for an editable field. It uses the same language as `compute=`:

```python
class InvoiceLine(Child):
    item = Link(Item)
    qty = Decimal(default=1)
    rate = Currency(initial=F("item.selling_rate"))
    amount = Currency(compute=F("qty") * F("rate"))

class Invoice(Model):
    customer = Link(Customer)
    terms_days = Integer(initial=F("customer.credit_days"))
    warehouse = Link(Warehouse)
    lines = Table(InvoiceLine)
```

* On create, and whenever an input the expression reads changes in a write, the engine sets
  the field from the expression, unless the caller supplied that field in the same write.
  An input has changed only when its value after the write differs from the saved one: sending
  it with the value it already has is not a change, and neither is a calculated input that is
  only worked out again (on a save of other fields, or when a linked record's values arrive).
  A value the caller sent always stays, whatever fires after it in that write, including a
  suggestion through a Link that is itself suggested (`mode` from `company`, `company` from
  `customer`).
* A later edit by the user is kept until an input changes again. The field stays editable;
  the suggestion is not a binding.
* Inputs are the document's own fields, `parent.x`, collections and calculated fields. A
  linked record that changes on its own, or a new day for `today()`, does not trigger a
  suggestion: those values are read when a suggestion fires.
* A suggestion is written when its result is ready, including a ready null (an empty Link
  clears `rate`). While it is pending, for example waiting for a Link lookup, it waits and is
  written when the value arrives, unless the field is set first. An error leaves the field
  unchanged. A locked field is never overwritten by its suggestion: a suggestion that meets a
  lock is dropped, not kept for later, and fires again only when an input changes again.
* `initial` cannot be combined with `compute`, `default`, `fetch` or `query` on the same
  field. `fetch="link.field"` and `default=Ref("parent.x")` keep working as before.
* A suggestion is quantized like a calculation, but the field's bounds and validator apply
  to the value as a normal edit.

On an update the server starts from the saved document and applies the write's changes as
one batch, exactly as a browser session does, so both decide the same way.

## Field rules

Three Boolean expressions describe when an editable field applies, is required, or is
locked, and a fourth, `visible_when`, when it shows. They are the way forward; the legacy strings `visible_if`, `required_if` and
`read_only_if` keep working for legacy documents.

Prompts and report filters run finite expressions too: a form without storage gets its plan when it is
first used, and the browser calculates a prompt with it as it does a record ([Prompts and bound records](prompts.md)).

```python
class Deal(Model):
    stage = Select(("open", "won", "lost"), default="open")
    lost_reason = Text(applies_when=F("stage") == "lost", required_when=F("stage") == "lost")
    discount = Percent(locked_when=F("stage") == "won")
    card_ref = Text(visible_when=F("payment") == "card")
```

The server enforces them on every create and update, including `Context` writes and model
actions. Legacy `ChildTable` rows do not run finite rules or calculations, so registering a
`ChildTable` whose rows declare any is refused; declare such rows with `Table(Child)`.

* **applies_when** false: the field is not required, its validator does not run, and its
  value is stored as null. The engine clears it as soon as the rule turns false, so
  calculations that read it see null in the browser and on the server.
* **required_when** true: an empty value is the field error `This field is required`.
* **visible_when** false: the field is hidden in the form, and nothing else changes. Its value
  is kept, sent and saved as usual, its validator runs on it, and calculations read it. It is
  display only, **not a permission boundary**: the value still travels with the record in the
  API and in the browser. To keep a value from a role, leave it out of the role's
  `read_fields` or `write_fields` ([permissions](../concepts/permissions.md)).
* **In a Table's grid**, a row field whose `applies_when` or `visible_when` is false on every row has no
  column, as it has no line in the row editor. That is the case for a rule that reads only the owning
  record, such as `typed_rate = Decimal(applies_when=parent.pricing_basis == "manual")`. The column
  comes back as soon as one row shows the field; a table without rows keeps its columns. The
  Playground's Expense receipts show their Note column only on claims over 500.
* **locked_when** true: a changed value is the field error `This field is locked and cannot be
  changed now`. Only the caller's changes count (request body, `Context` values, action
  handlers); values the engine writes do not, with one exception: a write whose change makes a
  locked field stop applying would clear it, so it is refused with `This field is locked, so a
  change that would clear it is not allowed`, and a session keeps the saved value. On an update the lock is decided on the document
  as saved, before this write's changes, so one write cannot unlock a field and change it, and a
  lock that reads its own field (`locked_when=F("price") > 100`) keeps a saved 500. A new record,
  and a new row added to a saved record, have no saved state, so nothing on them is locked: their
  fields may be filled in any order, and initial suggestions fill them as usual. A field that
  locks once another is set (`locked_when=F("signed_at") != None`) can be entered in the same
  create as that other field; it is locked from the next write on. The browser follows the same
  rule. Saving the unchanged value is allowed.

A rule with no ready true or false value (pending, an error, or null) is undecided.
Undecided rules fail closed:

| Rule | Undecided means |
| --- | --- |
| `applies_when` | the field applies; nothing is cleared |
| `required_when` | the field is required |
| `locked_when` | the field is locked |
| `visible_when` | the field shows |

So `required_when=F("amount") > 1000` makes the field required while `amount` is empty.
Use `coalesce(F("amount"), 0) > 1000` when an empty value should not require it. A pending
lock explains itself (`This field is locked until the values its lock rule reads are filled
in`) only to a role that can read every input of the rule.

Rules cannot be declared on calculated fields, except `visible_when`, which only hides a
result. `applies_when` cannot be combined with `required=True` (use `required_when`),
`required_when` with `required_if`, or `locked_when` with `read_only_if`. A rule must be
Boolean (`COMPUTE_TYPE_ERROR` otherwise).

`visible_when` would hide a value people may have to enter, so a field that has it cannot be
`required=True` or have `required_when`: the field definition raises `A required field must stay
visible...`. Use `applies_when` with `required_when` for a value that is asked for only while it
shows. `hidden=True` with `visible_when` (never shown) and `visible_when` with `visible_if` are
refused too. With `applies_when` it is allowed: the field shows while both are true, and is
cleared only by `applies_when`.

### Table rules

A `Table` takes `applies_when` and `visible_when` too, decided on the record (or row) that owns
it:

```python
class Claim(Model):
    payment = Select(("cash", "card", "split"), default="cash")
    splits = Table(PayLine, applies_when=F("payment") == "split")
    extras = Table(PayLine, visible_when=F("payment") != "cash")
    split_total = Currency(compute=splits.sum("amount"))
```

* **applies_when** false: the whole Table block is hidden, calculations read the Table as
  empty (`split_total` is 0 in the browser and on the server), and a save removes its rows,
  saved ones included, just as a field that does not apply is stored empty. The browser keeps
  the rows in the open draft until it is saved, so setting `payment` back before saving brings
  them back. Rows of a Table that does not apply are not validated. On a locked or posted record
  the saved rows are kept. Rows saved before the rule was added stay until the record is next
  saved; meanwhile calculations (and `Recompute`) read the Table as empty.
* **visible_when** false: the Table block is hidden and its rows are kept, saved and calculated
  as usual. Display only, like a field's.

An undecided rule shows and keeps the Table. A Table rule cannot read its own rows
(`MODEL_DEPENDENCY_CYCLE`); it may read the owner's fields, `parent.` fields, Link paths and
other Tables. A Table with `applies_when` cannot require rows (`required=True` or `min_rows`),
nor can one with `visible_when`, and a `derived=True` Table takes no `applies_when` (derive()
builds its rows). The shipped plan carries a Table rule only when the role can read its rows and
every input; an `applies_when` the role cannot read keeps the plan on the server, so the browser
never shows totals that differ from the save.

### Order and cycles

Initial suggestions and rules join the template graph. A field's value is written by its
calculation, or by its `initial` and then its `applies_when`; readers follow the last writer.
An `initial` waits for its own field's `locked_when`. So these fail at registration with
`MODEL_DEPENDENCY_CYCLE`: a calculation and an initial that read each other, an initial that
reads its own field, and an `applies_when` that reads its own field.

### Permissions

Rules may read fields or Link paths the user cannot read; the server enforces them anyway.

* `/api/schema` lists a rule's expression only when the role can read every input. The
  shipped browser plan leaves such a rule out, together with lookup fields and owned tables the
  role cannot read, and the schema `order` names only readable fields and tables.
* An initial suggestion over inputs a role cannot read makes its field unreadable for that
  role, exactly like a calculated result, because the value would reveal them. The server
  still applies it on save.
* Error text never names a hidden input or value. The residual signal is the save outcome:
  a writer learns that a hidden rule is true (or undecided) when a change is rejected as
  locked or required, and that `applies_when` is false when a saved value comes back empty.
  Avoid rules over inputs a writer must not learn about.
* Row limits count every row, including rows a row scope hides. A writer can therefore learn
  roughly how many hidden rows a collection holds by adding rows until "Use at most N rows"
  (or removing them until "Add at least N rows"). The messages name only the declared limit,
  never a count. Avoid tight `max_rows` or `min_rows` on collections whose hidden row count
  must stay private.

### Rule guards and action availability

`State.Move(..., when=...)` and `@action(..., available_when=...)` use the same language and are
decided like `locked_when`: on the record as saved, in the write's transaction, with pending
or error results blocking. They are compiled with the document at registration but are not
entries of the shipped plan, so they do not change any plan or formula hash. A State field is
an ordinary Select in the plan, so rules and calculations read it. The same readability rule
applies: the schema shows a guard only to roles that can read its inputs, and the reasons
other roles get are generic. See [States and moves](states-and-moves.md).

