# Search and Link options

Link dropdowns, record pickers (a filter's `in` list) and the search bar find records through one
route, `GET /api/{model}/search`. Three declarations shape what they find and show.

## Search fields

`Meta.search_fields` names up to eight fields to search besides the title. It is checked when the
class is defined (each name must be a field of the model; the schema check later requires visible
short text fields):

```python
class Item(Model):
    class Meta:
        search_fields = ("item_code", "barcode")
```

A model that declares it is searched fuzzily in its title **and** those fields. "bx" finds
"Box 40 x 40"; the code or barcode finds its item. Results are ranked:

1. the whole value equals the text;
2. a value starts with it;
3. a word in a value starts with it;
4. the text appears inside a word;
5. the characters appear in order, the tightest span first.

Within a tier the title comes before the other fields, then shorter values, then the title in
alphabetical order. When the best match is in a field other than the title and the option has no
declared subtext, that value shows as the subtext (the barcode that matched). Case is ignored.
Spaces in the text are ignored for the in-order match, so "red box" also finds "Red large box".

The model's own text fields the option shows with `F("field")` (a Select, Email or other short text,
not a Link path or an aggregate) are searched too, so whatever a dropdown shows can be typed. With
`Option(subtext=(F("code"), " · ", F("valuation")))`, typing "fifo" finds the items valued FIFO.
Those matches rank after every match in the title and `Meta.search_fields`.

A model **without** `Meta.search_fields` is searched as before: the typed text must appear in one of
its default search fields (the list's search box) or the option's fields, in the list's default order.

Permissions apply as everywhere: the role's row scope (and tenant) on the model, and a search field
the role cannot read is neither searched nor shown. A model the role cannot read answers 403.

## Link filters with form values

A Link's `filters` ([Link filters](#link-filters)) already take
values from the form with `Ref`: `Ref("item")` reads a field of the same row, `Ref("parent.customer")`
the parent of a Table row. Plain strings stay literal values (`{"status": "active"}`), so existing
filters keep their meaning:

```python
class Order(Model):
    customer = Link(Customer)
    warehouse = Link(Warehouse)

    class Line(Child):
        item = Link(Item)
        uom = Link(ItemUnit, filters={"item": Ref("item"), "active": True})
        project = Link(Project, filters={"customer": Ref("parent.customer")})
```

When the dropdown opens, the browser sends the Link's name (`link=order_line.uom`) and only the form
values its filters and its option read, by path (`values={"item": "…"}`). The server applies the
filters as declared: each literal as written, each `Ref` with the value sent for its path. It accepts
only those paths, each readable by the role on that form; values are checked as values of the filtered
field and bound as SQL parameters. A `Ref` the form left empty matches nothing (the dropdown says
"Choose Item first."). A `Ref` to a field the role cannot read is skipped, as before, and the save
still checks the Link.

### Any of several groups, Table columns and Refs through a Link

`filters` may be a list of dicts: each dict is a group whose conditions must all hold, and a record fits
when any one group does. A single dict keeps working as one group. Two more kinds of `Ref` path read the
form:

- `Ref("packs.unit")` reads a column of one of the form's own Tables: the values of its rows, unsaved rows
  included, without blanks or repeats. It holds several values, so compare it with `__in` (or `__nin`).
- `Ref("item.unit")` reads through a Link on the form: the field of the linked record. `Ref("item.packs.unit")`
  reads a column of a Table of the linked record. The browser sends only the Link's value
  (`values={"item": "…"}`); the server reads the rest as the person choosing, with their row scope and
  field permissions, so a record, Table, row or field they cannot read gives nothing to match and its
  values never leave the server.

The target's `id` may be filtered like any stored field. "The item's own units" (its base unit or the unit
of one of its packs) on the item itself and on every document line:

```python
class Item(Model):
    unit = Link(Unit)                       # the base unit

    class Pack(Child):
        unit = Link(Unit)

    packs = Table(Pack)
    sale_unit = Link(Unit, filters=[{"id": Ref("unit")}, {"id__in": Ref("packs.unit")}])

class Order(Model):
    class Line(Child):
        item = Link(Item)
        unit = Link(Unit, filters=[{"id": Ref("item.unit")}, {"id__in": Ref("item.packs.unit")}])

    lines = Table(Line)
```

The picker (`GET /api/unit/search?link=order_lines.unit&values={"item": "…"}`) offers only the units of
any group that fits, and every save and every move checks the selected record with the same groups, so the
picker and the server agree. A group whose `Ref` is empty, or reads nothing the person may read, matches
nothing; when every group waits on an empty field of the form, the dropdown asks for it ("Choose Item
first."). The browser applies only one group of plain field `Ref`s itself: with several groups, a Table
column or a `Ref` through a Link, it leaves a chosen value in place when the form changes and the save
checks it. A Table that shows only part of its saved rows sends the column of the rows it holds; the save
reads every row. The registry refuses a path through a Link that names no stored field of the linked record
(or of a Table of it), and a Table column compared without `__in` or `__nin`.

## What each option shows

`Option` declares an option's title and a muted line below it, the subtext, without Python. Declare it
on a Link (`option=`), or on the target's `Meta.option` for every Link to it; a Link's own wins.

```python
from evlet import Option, Ref, Sum
from evlet.calc import F

class Customer(Model):
    class Meta:
        option = Option(subtext=F("email"))

class Line(Child):
    item = Link(Item, option=Option(subtext=(
        "In stock: ", Sum("qty", model=StockMove, link="item", where={"warehouse": Ref("parent.warehouse")}),
        " ", F("stock_uom"))))
```

`title=` and `subtext=` take one part or a tuple of up to eight, joined as text:

| Part | Shows |
|---|---|
| `"text"` | Literal text, up to 200 characters. |
| `F("field")` | A field of the option's record. A Link field shows the linked record's title. |
| `F("link.field")` | A field of the record a Link points to (one hop). |
| `Count(Model, link=...)`, `Sum("field", model=..., link=...)`, `Min`, `Max` | An aggregate over the related records whose `link` points to the option. `where=` is `{field: value or Ref("path")}`; a `Ref` reads the form, so it is allowed only in a Link's `option=`. A sum or count of no records shows 0. |

The parts compile to parameterized queries through the query builder: one query for the options' own
columns, one per `F("link.field")` hop and one grouped query per aggregate, each keyed by the options'
ids and each with the role's row scope on its model. Python joins the parts, so an exact decimal keeps
its value ("12", "12.5"; trailing zeros are dropped). Field names are checked when the registry is
built. When a part reads a field or model the role cannot read, or a form value that is empty, the
option shows no subtext rather than part of one. Literal text alone never shows: without a value
there is no subtext.

`hook=` is trusted app code for what the parts cannot say. It runs after the parts with a read-only
context, the options (dicts with `id`, `title`, `subtext` and the `record`) and the Link's form values,
and returns them with `title` or `subtext` changed:

```python
def with_reorder(context, options, values):
    for option in options:
        if option["record"].reorder_level:
            option["subtext"] = f"Reorder at {option['record'].reorder_level}"
    return options

item = Link(Item, option=Option(hook=with_reorder))
```

Like actions, a hook is trusted code: it decides what it shows, so keep it to fields the people who
use the Link may see.

## The search route

`GET /api/{model}/search?q=<text>&link=<model>.<field>&values=<json>&limit=<1-20>` answers
`{"items": [{"id", "title", "subtext"?}]}`, at most `limit` (default 8). `q` has at most 100
characters. `link` names a Link to `{model}` on a model or a Table's row model (`order_lines.item`)
that the role can read; `values` are allowed only with it. An unknown parameter, Link or path is a
422. The search bar calls it without `link` for each model with search fields, five options each.
Limits are in [Record search](../operations/performance.md#record-search).

## Link filters

`filters` on a Link limit which records it may hold. A value is a literal or `Ref` to another
field of the same form; a row of a Table reads its parent with `Ref("parent.<field>")`:

```python
class Visit(Model):
    company = Link(Company)
    branch = Link(Branch, filters={"company": Ref("company")})
    floor = Link(Floor, filters={"branch": Ref("branch")})      # a chain: company, branch, floor

    class Stop(Child):
        branch = Link(Branch, filters={"company": Ref("parent.company")})
```

A key may add an operator of the list route (`__ne`, `__in`, `__nin`, `__gt`, `__gte`, `__lt`,
`__lte`, `__contains` and the rest the field's type takes), so a Link can leave out records by
the target's own fields: `Link(Location, filters={"kind__ne": "transit"})` or
`filters={"direction__in": ["out", "both"]}`. The picker searches with them, and the server
checks them on the selected record on every save and every move, like an equality filter. An
unknown field or operator fails when the registry is built.

A list of dicts matches a record that fits any one of them, and a `Ref` may read a column of one of
the form's Tables (`Ref("packs.unit")`, unsaved rows included, with `__in`) or read through a Link
(`Ref("item.unit")`, `Ref("item.packs.unit")`) on the server, with the role's read permissions:
`Link(Unit, filters=[{"id": Ref("item.unit")}, {"id__in": Ref("item.packs.unit")}])` offers a line
only its item's units ([Any of several groups, Table columns and Refs through a Link](#any-of-several-groups-table-columns-and-refs-through-a-link)).
With several groups the error is general.

The server checks the selected record on every preview and save, and reading it applies the
role's row scope. A record that does not fit gives a field error that names the mismatch in
plain words: "Port office is not in Summit Services." when the Link has one filter, that filter
compares a Link of the target with a Link on the form, and the role may read both titles. An
empty referenced field gives "Choose Company first.". Otherwise, with several filters, a
literal filter, or a title the role cannot read, the error is general: "This Branch doesn't fit
the other values on this form." The message never shows a title or field the role cannot read.

The schema sends each Link's filters in `behavior.<field>.filters` (`{"$expr": "ref", "args":
["company"]}` for a `Ref`), also for models with no other rules. When the filters read a field
the role cannot read, it sends `filters_blocked: true` instead and only the server applies them.
The browser form uses the filters as [Link filters](#link-filters) describes. The Link dropdown sends
only the form values the filters read, and the search route applies the filters on the server
([Link filters with form values](#link-filters-with-form-values)).

A scope on the signed-in user pairs with `default=CurrentUser`, which fills a field from that
user when a record is created without a value: the username in a `Text` field, the account id
in an `Integer` field. Other field types refuse it. A value the caller sends wins and still has
to fit the scope. Updates never apply the default again. The schema marks the field
`default_kind: "user"` and the record view fills it in on a new record.

`CurrentUser` is only a default. A role that may write the field can still change it, on create
or later. For ownership, declare the field `read_only=True` (it is still filled on create), leave
it out of the role's `write_fields`, or rely on a row scope, which refuses a value outside it.

A `business.context()` needs a `User`: its reads and writes are checked against that user's
role, so a context opened with `None` refuses them with a plain `ValueError`.

```python
class Deal(Model):
    permissions = {'editor': Rule(('read', 'create', 'update'), scope=lambda user: {'owner': user.username})}
    owner = Text(required=True, default=CurrentUser)
```

Schema permissions guide the UI. Backend checks remain authoritative. Hidden fields
and grouped layouts are presentation options, not access controls. A stale screen
cannot bypass a changed role; the next request ends the revoked session.

## Link filters in the browser

A Link with `filters` ([Link filters](#link-filters)) is
handled in the form with the values the person has entered, saved or not:

- The picker lists only records that fit: it names the Link and sends the form values its filters
  read to the search route, which applies the filters on the server
  ([Link filters with form values](#link-filters-with-form-values)). While a field the filters read
  is empty, it lists nothing and says "Choose Company first.".
- When a field changes, every Link whose filters read it is checked again: on the same row, and
  `Ref("parent.<field>")` Links on the rows of its tables. A value that still fits is kept. One that
  no longer fits is cleared, with a note under the field (a tooltip in a table cell) such as
  "Cleared because Company changed". Clearing a Link checks the Links that read it in turn, so a
  chain such as company, branch, floor clears together. The browser decides from a record it
  already holds; otherwise it asks the list route (`id__in` and the filters), so the role's row and
  field permissions apply. When it cannot tell, the value stays and the save reports it.
- Filters with several groups, a Table column (`Ref("packs.unit")`: the picker sends the values of the
  rows, unsaved ones included) or a `Ref` through a Link (`Ref("item.unit")`: it sends the Link's value)
  are applied by the server only. The picker still lists only what fits and asks "Choose Item first."
  when every group waits on an empty field; a chosen value stays when the form changes, and the save
  reports it if it no longer fits.

The server still checks every Link on preview and save; the form only avoids keeping a stale value.

## Link dropdown

A Link's dropdown is a search box over a list of options, from `GET /api/{model}/search`:

- **Matching.** A target with `Meta.search_fields` is matched in its title and those fields, fuzzily
  and ranked on the server: whole value, then start, then a word's start, then inside a word, then the
  characters in order. Other targets match the text as the list's search box does.
- **Each option** shows the record's mark and title, and below it, smaller and muted, its subtext when
  it has one: what the Link's `option=` or the target's `Meta.option` declares ("In stock: 12 box"),
  or the search field that matched (a barcode). Long lines end with an ellipsis.
- **Create new.** When the person may create the target (its `permissions.create`, not read-only, not
  a child table), the last option is **Create new <field> "<typed text>"** (without text, **Create new
  <field>**). The arrow keys reach it after the results and Enter or a click opens it. It opens a small
  form for the target in a dialog, **New <model>**: its title field filled with the typed text, the
  fields the Link's filters name filled with the form's values (a new project for the invoice's
  customer), and its required fields without a default; at most eight fields. **Create <model>** saves
  through the usual create route, with every check, and the Link selects the new record. Cancel, Esc or
  the close button leaves the Link as it was. Errors show under the fields as on the record page.

The search bar (the palette's **Records**) uses the same route for each model with search fields,
five options each, with the subtext under each title.

