# Reports

A report is a Python class that turns filters into typed rows. The browser shows it at
`/reports/<name>`: a filter bar, the rows, totals, an optional chart, Export (CSV) and Print.
The same report runs for Eva and MCP clients through the `run_report` tool.

In an app, put the class in a module under `reports/` ([the app layout](../reference/app-layout.md)). Evlet
discovers it when the app is built; run `evlet migrate acme` after adding it. In an app called
`sales`, this one is `sales.InvoiceRegister`, at `/reports/sales.InvoiceRegister`:

```python
# apps/sales/reports/invoices.py  (with an empty apps/sales/reports/__init__.py)
from evlet import Chart, Column, Date, Link, Report, Select, Sum

from ..models.invoice import Customer, Invoice

class InvoiceRegister(Report):
    title = 'Invoice register'
    roles = ('admin', 'editor', 'viewer')
    group = 'Sales'                        # the sidebar heading
    model = Invoice                        # its list page offers the report
    sortable = ('posting_date', 'total')   # columns people may sort by
    chart = Chart('bar', x='customer', y=('total',))

    customer = Link(Customer)              # filters are ordinary fields
    status = Select(['draft', 'sent'])
    from_date = Date(label='Posted from')

    columns = (Column('id', type='link', link='invoice', label='Invoice'),
               Column('customer', type='link', link='customer'),
               Column('posting_date', type='date', label='Posted'),
               Column('total', type='currency', total=True, unit='AED', source='invoice.total'))

    def run(self):
        filters = {'status': self.status} if self.status else {}
        page = self.context.list(Invoice, filters=filters, order_by=self.context.sort or ('-posting_date',),
                                 limit=self.context.limit, offset=self.context.offset)
        [everything] = self.context.aggregate(Invoice, measures={'total': Sum('total')}, filters=filters)
        return {'rows': [...], 'total': page['total'], 'totals': {'total': everything['total']}}
```

An application assembled in Python without an app package passes its reports itself:
`Application(database, auth=auth, reports=(InvoiceRegister,))`, and the report keeps its
class name, `InvoiceRegister`. The Playground is built that way. Its reports include **Invoice register** (a list with sorting and totals),
**Invoices by customer** (the register grouped by customer, with subtotals), **Sales by customer** (one row
per customer, with a chart, run as it opens; each customer drills down to the register), **Customer statement**
(a total in the chosen customer's currency, `unit=Ref('customer.currency')`) and **Points by customer**
(`trusted = True`, read from the points ledger). See `examples/playground/reports.py`.

## What a report declares

| Attribute | Default | Meaning |
| --- | --- | --- |
| `title` | the class name | The heading, the sidebar entry and the export file name |
| `roles` | `()` | Who may run it: `admin`, `editor`, `viewer`. `permissions` is an older alias |
| `autorun` | `False` | Run as soon as the filters are complete, and again after each change |
| `columns` | required | `Column` entries, in order |
| `group` | `''` | The sidebar heading it is listed under |
| `model` | `None` | A model whose list page shows a **Reports** menu with this report |
| `sortable` | `()` | Column names people may sort by |
| `chart` | `None` | A `Chart` drawn above the rows |
| `export` | `True` | Offer Export (CSV) |
| `group_by` | `None` | A column whose rows stay together, with a heading and a subtotal for each group |
| `trusted` | `False` | `True` gives `run()` a read-only transaction session, `self.context.session`, that reads any model without the person's rules ([below](#trusted-reads)) |

These names (and `group_by`) cannot also be filter fields. Filters are the report's own fields: any field type,
with defaults, `required`, `Ref` filters on Links and `visible_if`, `required_if`, `read_only_if`
and `compute` rules. The server settles them as you type; editing a filter never runs a report
that is not `autorun`. Filters do not run finite expressions yet: a filter that declares
`F(...)` in `compute`, `initial`, `applies_when`, `required_when` or `locked_when` is refused when
the class is defined, with a message that names the field. Use the string rules for now.

`Column(name, type='text', label=None, link=None, total=False, unit=None, source=None, report=None, filters=None)`:

| Option | Meaning |
| --- | --- |
| `type` | `text`, `integer`, `decimal`, `currency`, `date`, `boolean` or `link`. Every cell is cleaned through it |
| `link` | For a `link` column, the model its values open (`'invoice'`). The cell shows the record's title |
| `total` | Total this number column. Needs `unit`, the one currency or unit all its values share |
| `unit` | Text, `Ref('filter.field')` or a callable, worked out per run ([below](#a-unit-from-the-filters)). A currency code (`'AED'`) prints as money, with the site's symbol ([Currencies](currencies.md#currencies-in-controls)); any other text follows the number. CSV keeps the plain number and names the code in the header, `Total (AED)` |
| `source` | `'model.field'`: the column, its values and its total are left out for anyone who cannot read that field |
| `report`, `filters` | A drill down: each cell links to the report named `report`, its filters set by `filters`, `{'<that report's filter>': '<this row's column, or this report's filter>'}` ([below](#drill-down)) |

`Chart(type, x, y, label=None)`: `type` is `bar` or `line`, `x` a column for the labels and `y`
one to four number columns. It draws the rows on the current page. The same class with `model=`
is a record layout block over related records' measures ([Record layouts](record-layouts.md)); a
report chart takes no `model`, `link` or `filters`, and no `'stat'` type.

## Running

`run()` reads `self.context.limit`, `self.context.offset` and `self.context.sort`, and returns
`{'rows': [...], 'total': n}` with at most `limit` rows. `context.sort` is `None` or a one-item
tuple such as `('-total',)`, ready for `context.list(order_by=...)`; it only ever names a column in
`sortable`. Rows hold declared column names only.

Totals: return `'totals': {column: value}` for every row, usually from `context.aggregate`, and
the response says `{"scope": "all"}`. Without it the server adds up the page (`{"scope": "page"}`),
and the view labels the row **Total, this page** when there is more than one page.

Groups: with `group_by`, `context.sort` always starts with the group column, then the person's
sort, for example `('customer', '-total')`, so each group's rows arrive together. Return
`'groups': [{'value': ..., 'count': n, 'totals': {column: value}}]` for every group, usually from
`context.aggregate(..., group_by=(...))`. The response keeps the groups on the current page
(`{"scope": "all", "items": [...]}`). Without them the server counts and totals the page's rows
(`"scope": "page"`). A person who cannot read the group column sees the rows ungrouped. The CSV
export stays one line per row.

Read through `self.context` (`list`, `aggregate`, `get`): it applies the person's role, row scope
and field rules. A value a report computes itself is the report author's responsibility; declare
`source` on its column when it comes from one field.

### Models callers cannot reach

`run()` is trusted app code, like an action handler. It can read a model with `Meta.api = None`
([How much of a model callers reach](../reference/http-api.md#how-much-of-a-model-callers-reach)), which no route, schema
entry or tool reaches. The report itself is still a caller-facing route: it is listed and runs only
for the roles in `roles`, and it shows only the columns and totals it returns. Its catalog entry
never names the hidden model: `model` and the `link` of a link column on it are null, so the view
shows ids as plain text, and a column `source` on it is not hidden by field rules. Choose `roles`
with that in mind. A model with `Meta.api = "read"` reads like any other; the Playground's
`LedgerBalances` report totals its read-only ledger.

### Trusted reads

`run()` reads through `self.context` with the person's role, row scope and field rules, even on a ledger model.
A report over a ledger that only an accountant role may open, run by people who may see its totals, sets
`trusted = True`. Its `run()` then also gets `self.context.session`: the transaction session read only
(`get`, `list`, `count`, `related`, `aggregate`, as `derive()` gets it), which reads every model and row without
the person's rules. Without `trusted`, `self.context.session` is refused (403).

```python
class TrialBalance(Report):
    roles = ('admin', 'editor')
    trusted = True
    columns = (Column('account', type='link', link='account'), Column('balance', type='currency', total=True, unit='AED'))

    def run(self):
        rows = self.context.session.aggregate(GLEntry, measures={'balance': Sum('amount')}, group_by=('account',))
        return {'rows': rows[self.context.offset:self.context.offset + self.context.limit], 'total': len(rows)}
```

The report is still a caller-facing route: only its `roles` list and run it, it returns only its columns, and a
column `source` still hides the column from people who cannot read that field. Choose `roles` with that in mind.
`evlet.trusted()` is the other half: inside a request, it runs app
code as trusted Python, so `Meta.api` does not limit it. Report `run()`, actions, prompts and services already run
that way; a query function or helper called from a request wraps its reads in `with trusted():` when it must read a
model with `Meta.api = None`. It never lifts role rules: that is what `Report.trusted` is for.

### A unit from the filters

A total needs one unit. A report filtered to one company can total money in that company's currency:

```python
class CompanyLedger(Report):
    company = Link(Company)
    columns = (Column('account'), Column('amount', type='currency', total=True, unit=Ref('company.currency')))
```

`Ref('company.currency')` reads the `company` filter and, through the Link, the company's `currency` field, with the
person's permissions; each hop but the last is a Link. A callable gets the report with its filters and returns the
text, or None: `unit=lambda report: report.context.get(Company, report.company).currency if report.company else None`.
The unit is worked out once per run. The catalog sends such a column with `"unit": null` and `"unit_from_filters":
true`; the page answers `"units": {"amount": "KWD"}`, the CSV header says `Amount (KWD)` and the amounts keep that
currency's places. When the unit is None (no company chosen, or one the person cannot read), the column has no
total and no subtotals for that run, since its amounts may be in different currencies. A wrong path fails when the
application is built.

### Drill down

`Column(report=..., filters=...)` links each cell to another report, run with filters from the row:

```python
Column('account', type='link', link='account', report='AccountLines',
       filters={'account': 'account', 'from_date': 'from_date', 'to_date': 'to_date'})
```

Each key is a filter of the linked report; each value is a column of this report, read from the row, or, when no
column has that name, one of this report's filters, as this run used it. The cell opens
`/reports/AccountLines?account=…&from_date=…`, and reports read their filters from the address, so the linked
report opens with them and runs. The link shows only to people who may run the linked report; for anyone else the
cell is plain. An unknown report or filter name fails when the application is built. In an app, name the report as
`/reports/` does (`sales.AccountLines`).

### Reports over a ledger model

A report whose `model` is a [ledger model](ledger.md) has `"source_kind": "ledger"` in the
catalog, so the browser can list ledger reports together. Its `model` is still null, since the
catalog never names a ledger model. Any other `model` gives `"model"`, and no `model` gives null.
Ledger models stay without routes, schema entries or screens.

## Routes

| Route | Does |
| --- | --- |
| `GET /api/_reports` | The reports this person can run: filters, columns, `group`, `model`, `source_kind`, `sortable`, `chart`, `export` (also in `/api/schema` as `reports`) |
| `POST /api/_reports/<name>/evaluate` | `{filters, revision}`: settles the filters without running. Returns `values`, `errors`, `states` and `rules` |
| `POST /api/_reports/<name>` | `{filters, limit (1 to 100), offset, sort}`: one page. Returns `rows`, `total`, `totals`, `groups` (with `group_by`), `filters`, `sort` |
| `POST /api/_reports/<name>/export.csv` | `{filters, sort}`: every row as CSV, up to 5,000 |
| `POST /api/_reports/<name>/prints/<design>` | `{filters}`: the report's PDF in a print design ([Print designs](printing.md), when installed) |

Every route checks the report's roles. `sort` must name a sortable column the person can read
(otherwise 422). The CSV is UTF-8 with a byte order mark, so spreadsheets read Arabic and other
scripts. Text that a spreadsheet would read as a formula (`=`, `+`, `-`, `@`) starts with an
apostrophe. When more than 5,000 rows match, a last line says how many were left out. It is sent
as an attachment with `nosniff` and no caching.

## In the browser

- **Reports** in the sidebar lists each report under its `group`; `/reports` shows them all as
  cards, and the command palette finds them. A model's list shows a **Reports** menu for reports
  with `model` set.
- The filter bar shows the report's fields. **Run** runs it; an `autorun` report runs as you
  change a filter. After a run, chips show the filters it ran with, and a note says when the
  filters changed since.
- The table pins the first column, sorts on the server by the sortable columns, and keeps 50 rows a
  page. **Columns** hides columns and the chart; drag a header to move a column. Both are kept per
  person on the device.
- The address holds the filters a report ran with, its sort and page:
  `/reports/sales.InvoiceRegister?status=sent&sort=-total&page=2`. Opening it runs the report again, as
  the person opening it, so they see only their own rows. **Copy link** copies it.
- With `group_by`, each group gets a heading (its value and row count) and a subtotal row.
- **Save view** keeps the filters a report ran with and its sort under a name. Saved views show as
  chips above the filters; choosing one runs it again. They are kept per person on the device,
  up to 20 per report.
- **Export** downloads the CSV, with the filters the report ran with and its sort.
- **Print** shows when the person may print the report with a print design and the server has the
  print extra. The preview is the PDF from the filters the report ran with, never unsent edits.

## Eva and MCP

`list_reports` lists the reports a person can run, with their filters and columns. `run_report`
runs one page and adds `view`, the address that opens the same report in the browser
([The Tool Engine](../reference/tools.md)).

