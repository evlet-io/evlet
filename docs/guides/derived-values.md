# Derived values

Some stored values come from the rest of the document in ways a formula cannot express: one
row per distinct value used in another Table, or rows built from a linked record, with a
remainder row. A document builds them in `derive(self)` and marks each field or Table it sets
`derived=True`.

```python
class Invoice(Model):
    class Meta:
        calculation_language = "finite-v1"

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Decimal(scale=2, default=0)
        vat = Decimal(scale=2, default="0.05")
        amount = Decimal(scale=2, compute=qty * rate)

    class TaxLine(Child):
        vat = Decimal(scale=2)
        base = Decimal(scale=2)
        tax = Decimal(scale=2)

    lines = Table(Line)
    tax_lines = Table(TaxLine, derived=True)
    discount = Decimal(scale=2, derived=True)
    subtotal = Decimal(scale=2, compute=lines.sum("amount"))
    tax_total = Decimal(scale=2, compute=tax_lines.sum("tax"))
    total = Decimal(scale=2, compute=subtotal + tax_total - discount)

    def derive(self):
        # One tax line per VAT rate, from the formula amounts of this write.
        bases = {}
        for line in self.lines:
            bases[line.vat] = bases.get(line.vat, D(0)) + line.amount  # D is decimal.Decimal
        self.tax_lines = [{"vat": vat, "base": base, "tax": (base * vat).quantize(D("0.01"))}
                          for vat, base in sorted(bases.items())]
        self.discount = D(10) if self.subtotal > 100 else D(0)
```

* **When it runs.** On every write of the document (create, update, move, action) and every
  preview (`POST /api/_draft/{model}`), after the caller's values are checked and fetched. The
  calculations run in dependency order around it:

  ```
  formulas and suggestions that read nothing derive() sets → derive() → everything else → @validate
  ```

  A formula reads a derived value when it reads a derived field, a derived Table or a derived
  row field, directly or through another formula, rule or suggestion. So above, `derive()` sees each line's
  `amount` and the `subtotal` of this write, and `tax_total` and `total` read what it built. A
  model without `derive()` calculates in one pass.
* **Suggestions it reads.** An `initial=` suggestion that reads nothing `derive()` sets fills its
  field before `derive()` runs, on a document created from Python, the API or a prompt as in the
  browser, and on an update that changes one of its inputs. A value the caller set is never
  replaced. The suggestion stays a suggestion: after `derive()`, the full pass decides it exactly
  as on a model without `derive()`, so the next change of its input fires it again. A suggestion
  that reads a derived value runs after `derive()`.
* **Rules that wait on it.** `derive()` sees the caller's value of a field whose rule or suggestion
  waits on `derive()`; the rule applies after it. So with `typed_rate = Decimal(applies_when=parent.pricing_basis
  == "manual")` and a derived `pricing_basis`, `derive()` reads `line.typed_rate` as the caller sent
  it, and a save under another basis then stores it empty. A formula that reads such a field still
  waits on `derive()`, since its result changes once the rule clears the field. Both the finite-v1 plan and legacy string
  formulas run this way. A locked or released record keeps its derived values on the writes
  that keep its saved results, so `derive()` does not run there
  ([Server writes](owned-tables.md#server-writes)).
* **A circle is an error.** Reading, inside `derive()`, a formula that depends on a derived
  value raises `AttributeError`, naming both: `derive() read total, which depends on discount
  that derive() sets` (`lines.amount_aed` and `lines.rate_aed` on a row). Compute such a value
  in `derive()` itself, or move the formula's part that `derive()` needs into its own formula.
* **Like caller input.** What it sets is cleaned like a value a caller sent (a string becomes
  a Decimal, defaults fill the fields a row it builds leaves out, fetches run on those rows),
  then calculated, validated and stored, and the save or preview response returns it. A
  `ValidationError` it raises is reported like a field error, and the save writes nothing.
* **What it reads.** A value the field refuses, such as `12x` half typed in a preview, reads as `None`
  in `derive()`, like one not filled in yet, and is reported under its field. So write
  `(line.qty or 0) * (line.rate or 0)`: a preview is asked for long before a form is complete.
* **What it may set.** Only the fields and Tables declared `derived=True`, and the rows of those
  Tables. Assigning anything else raises `AttributeError`. Rows are dictionaries of the row's
  fields. A derived Table's row keeps the id of the saved row in the same place, so a Table
  that comes out the same is not rewritten and its row ids stay. Its rows' own Tables are not
  filled by `derive()`.
* **Fields on rows people edit.** A field of a `Child` row may be `derived=True` when the
  document's Table of those rows is not: `derive()` sets it on each row. It keeps those rows:
  adding, removing or reordering them raises `AttributeError` (declare the Table `derived=True`
  to build its rows). The values are cleaned, calculated, validated and returned like the
  others, and the save and preview responses carry them on each row.

  ```python
  class Exchange(Model):
      class Line(Child):
          qty = Decimal(scale=2, default=1)
          rate = Decimal(scale=2, default=0)
          amount = Decimal(scale=2, compute=qty * rate)
          rate_aed = Decimal(scale=6, derived=True)
          amount_aed = Decimal(scale=2, compute=amount * rate_aed)

      lines = Table(Line)
      total_aed = Decimal(scale=2, compute=lines.sum("amount_aed"))

      def derive(self):
          for line in self.lines:
              # A volume rate: no formula here can look it up. line.amount_aed is not calculated yet.
              line.rate_aed = D("3.6725") if line.amount < 1000 else D("3.68")
  ```
* **Callers cannot write them.** Every caller, HTTP, `Context`, actions' callers, tools, MCP
  and the connector, is refused a derived field or Table with `DERIVED_FIELD_WRITE: this value
  is set by the record` (422), like `COMPUTED_FIELD_WRITE`. A derived row field is refused on the
  row, keyed `table.field` (`lines.net`). `/api/schema` marks derived fields `read_only` (on the
  row model for a row field) and derived Tables `"read_only": true` in `children`, and the record
  page shows those rows without editing and never sends them.
* **Rounding is the app's job.** A value `derive()` sets is not rounded for it. One with more
  decimal places than its field allows, or a fraction for an `Integer`, is a field error like a
  value a caller sent (`longest: Use at most 2 decimal places`, keyed `table.row.field` on a
  row): the save is a 422 and writes nothing, and a preview returns the error with that value
  empty, so formulas never read a value the field refuses. Round in `derive()` with
  `quantize()` (or `round_money` for an amount in a currency), as the examples above do.
  Formula results are different: they round to the field's scale by its `rounding`
  ([Writers, scales and rounding](../reference/formulas.md#writers-scales-and-rounding)).
* **Trusted and read only.** `derive()` is app code. `self.context` is a read-only context
  whose `session` is the write's transaction, read only (`get`, `list`, `count`, `related` and
  `aggregate`; no write methods), for looking up linked records. Reads through it bypass
  permissions, as in any Python session. Because it cannot write, a lookup never starts
  another settlement.
* **Its model.** `self.model` is the model class on every draft `derive()` and the hooks
  see, and on each row (`line.model` is the row model). Use it for class attributes and shared
  helpers instead of a registry of subclasses. A field, Table or class attribute named `model`
  takes its place.
* **Trusted session writes.** App code that writes through the transaction session (an
  action's or a `@state` hook's `self.context.session`, a job's `tx`, `database.transaction()` of an
  application) gets the same derived values. `session.create`, `session.update` and
  `session.delete` of a model that declares `derive()`, or of one of its Table rows, write the
  record and then settle the saved document like any other write: `derive()`, cleaning and
  validation (`@validate`), then store what changed, and return the settled record. It runs as
  the engine, without roles or row scopes, like the session write itself. A failure raises and
  undoes that write even when the calling code catches it, and the rest of the transaction
  goes on.

  A document's rows can go with it: `children=` on `session.create` and `session.update` takes
  the document's Tables as the HTTP API does, a full list of rows (rows with an `id` are kept
  and changed, the others removed) or a change set (`create`, `update`, `delete`, `order`). The
  rows are written and the document settles once, so a Table with `min_rows` can be created
  in one call, and `derive()` runs once instead of once per row. Derived Tables and derived row
  fields are refused there too (`DERIVED_FIELD_WRITE`).

  ```python
  order = session.create(Order, customer=customer, children={"lines": [{"item": item, "qty": 2}]})
  session.update(Order, order.id, children={"lines": {"delete": [line_id]}})
  ```

  The rules:
  * A document with calculations is a finite-v1 document, which the session already refuses to
    write: app code writes it through `Context.create`/`update` (or an action or move), and
    `derive()` runs there.
  * A record in its released set keeps its stored values, as on every other write, and refuses
    `children=`.
  * `children=` is only for a document that declares `derive()` (`ValueError` otherwise). A model
    with a field named `children` takes it as that field.
  * `session.maintenance()` stays a raw repair: `derive()` does not run, so the repair must
    leave the derived values consistent (or the next save restores them).
  * A session with no application behind it (a bare `Database`, or a migration step) refuses
    these writes with `ValueError`, since settling needs the application's Tables and Links. Use
    `maintenance()` there.
  * Ledger models cannot declare `derive()`, so `insert_many` and the other ledger writes do not
    run it.
* A `derived=True` field or Table without `derive()`, `derive()` without one, `derived=True` on a
  calculated, State, Sequence or standard field, on both a Table and one of its row fields, or
  deeper than the rows of the document's own Tables, is a `ValueError` when the class is defined.
  A Table row (`Child`) cannot declare `derive()`, and a ledger model takes no `derived=`.
* Adding a derived field or Table to a saved model needs its migration, like any field. Saved
  records get the values on their next save.

