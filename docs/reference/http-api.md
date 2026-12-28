# HTTP API

The browser, MCP clients, Eva and scripts all use the same authenticated routes. Every route
checks the account, tenant, model, field, row and action permissions on the server.

## Record routes

- `GET /health`: runs a database probe and returns `{"status":"ok"}`.
- `GET /api/schema`: schema version 1 and the registered model metadata.
- `GET /api/{model}?limit=50&offset=0`: `items`, `limit` and `offset`.
- `POST /api/{model}`: validates fields and creates a record (201).
- `GET /api/{model}/{id}`: one record, or 404.
- `PATCH /api/{model}/{id}`: accepts a partial JSON object and returns the saved
  record (200). Unknown fields and invalid values return 422.
- `DELETE /api/{model}/{id}`: 204 with an empty body. A missing record
  returns 404; a linked-record constraint returns 409.

Model names are lowercase class names (such as `customer`). Ids are made by the server.
Writes accept JSON objects only. Validation errors return 422, uniqueness and foreign-key
conflicts 409, unsupported methods 405, and unknown routes and records 404. Account and session
routes are in [accounts and sessions](../concepts/accounts-and-sessions.md#http-access).

## Lists and owned rows

- `{id}` in these routes is the record's text id ([record ids](models.md#record-ids)); a decimal
  id is not a route.
- `GET /api/{model}` accepts `limit`, `offset`, `filters` (a URL-encoded JSON
  object or list, see [queries](queries.md)), and `order_by` (comma-separated fields). The aggregate and
  measures routes take the same `filters`. The result has
  `items`, `limit` and `offset`. Query strings are limited to 8 KiB.
- Document POST and PATCH accept owned rows as full lists or as change sets
  (`{"create": [...], "update": [...], "delete": [...], "order": [...]}`). A detail embeds
  at most 100 rows per collection and reports larger ones in `children_pages`.
  `GET /api/{model}/{id}/lines/{name}?limit=&offset=` pages one collection. See
  [owned tables](../guides/owned-tables.md).

## The schema

`GET /api/schema` is version 1, with the UI contract described in
[the generated UI](../concepts/generated-ui.md#metadata-contract).

**Record layout, for MCP, Eva and other clients.** Every model entry of `/api/schema` has
`record_layout`: `{"blocks": [...]}`, every block of the record page in drawing order, each with
its `kind` (`section`, `table`, `related`, `html`, `chart`), its stable `name` and `"main": true`
or `false`. Several blocks may be main, and they come first; the rest are "more information" rows.
A section's fields are in the entry's `layout` under the same name (`label`). A client that ignores
`name` and `main` still gets a usable order. The layout is display only: permissions, writes and
the tool schemas never read it ([Record layouts](../guides/record-layouts.md)).

## How much of a model callers reach

`Meta.api` says which surfaces a model gets. Callers are every HTTP route, MCP clients, Eva
and the connector. Trusted Python is everything else: database sessions, `Context` in
scripts, model actions and moves, `changed` reactions, prompts,
`@api` services, jobs and migrations.

| `Meta.api` | Callers | Trusted Python |
|---|---|---|
| `"full"` (default) | Read and write, by role | Everything |
| `"read"` | Read, by role. No write of any kind, for any role, admin included | Everything |
| `None` | Nothing. Every route answers 404 and no list names the model | Everything |

```python
class LedgerEntry(Model):
    class Meta:
        ledger = True          # lean rows, no public surface (Meta.api is None)
        append_only = True     # the database refuses UPDATE and DELETE

    invoice = Link(Invoice, required=True)
    posting_date = Date(required=True)
    amount = Currency(required=True)

class Receipt(Model):
    class Meta:
        api = "read"           # callers read receipts; only the posting code below writes them

    invoice = Link(Invoice, required=True)
    amount = Currency(required=True)

class Invoice(Model):
    ...
    @action("Post to ledger")
    def post(self):
        tx = self.context.session
        tx.create(LedgerEntry, invoice=self.id, posting_date=self.posting_date, amount=self.total)
        tx.create(Receipt, invoice=self.id, amount=self.total)
```

A table that only trusted code writes, at high volume, is usually a [ledger model](../guides/ledger.md):
`Meta.ledger = True` gives it an integer id and its declared columns only, and no surface at all.

**`api = "read"`.** Every write route answers 403 "Receipt records are read only here. The
application changes them.": create, update, delete, drafts, actions, moves, activity entries, attachments and filing a print. So
do the MCP and Eva write tools, which call the same routes. The schema carries `"api": "read"`
and every write permission as false, so screens show no New, Edit, Delete, actions or moves.
Controls overrides cannot grant a write back: the rule is checked before any `Rule`. Use it for
rows that documents post in `@release` hooks, such as a ledger.

**`api = None`.** `/api/<model>` and every route under it answer 404, as for a model that does
not exist. The model is left out of the schema, the sidebar, generated screens, Discovery,
search, measures, Controls, the print catalog and the tool lists. It stays a full model for
migrations, validation, transactions and Python queries. A Python report may read it: its
`run()` is trusted code, and the report's own `roles` decide who sees the columns and totals it
returns ([Models callers cannot reach](../guides/reports.md#models-callers-cannot-reach)). A Link from a model callers
reach to an `api = None` model must be `hidden=True`, and registration fails otherwise, naming
the model and field. A caller cannot write an AnyLink that names such a model.

`Meta.api` is checked at registration: `"full"`, `"read"` or `None`. Owned rows follow their
document.

Evlet checks protected inputs and permissions on the server. An unchanged `name`,
`title` or State value may be echoed only when the caller can read it. Submitting
an unreadable value is refused regardless of whether it matches the stored value;
draft previews follow the same rule. Trusted Python handlers retain their existing
authority to update server-owned values.

`Context.list`, `Context.count` and measures use their current read transaction to
check equality and `in` filters on a row-scoped Link. Every supplied linked id must
be readable. Sorting and inequality filters on that scoped relationship remain
unavailable. The HTTP query and Context contracts agree.

## Retrying a create

Clients may send `Idempotency-Key` on `POST /api/{model}`. Use a distinct key for
each intended record, with 1–128 letters, digits, dots, underscores, colons or
hyphens. A UUID is suitable. Keep the key and the same JSON body when retrying
after an interrupted response. Requests without the header keep their existing
behavior. Actions, moves, updates and service endpoints do not gain retry handling.

A successful create and its receipt commit together in the business database.
Within 24 hours, the same key, account, credential and model identify the same
record. Different values with that key return 409. Validation failures do not
reserve the key. Concurrent requests with the same key cannot create two records.
Instances have separate databases and therefore separate key namespaces.

A replay returns 201 with `Idempotency-Replayed: true`, the record's Location and
current ETag. Its body is the **current readable record**, including current
children and action availability, rather than a cached original response. It does
not rerun creation hooks, defaults or effects, and does not repeat transient
`_row_ids` mappings. Current model and row permissions are checked again, fields
are filtered again, and a deleted or now-inaccessible record is not recreated.
A first create and its replay are built the same way: both carry the ETag and
action availability, and a create of a model that is not declarative also carries
its Location.
After 24 hours the key may create a new record; callers must not depend on a longer
retry window. Expired receipts are removed on keyed creates. The receipt stores a
key hash, request hash and record reference, not request or response contents.

## Previewing a draft

`POST /api/_draft/{model}` works out a record that is not saved and saves nothing. A form sends what has been typed so
far and shows the totals and errors that come back, so the arithmetic lives only in the model
([Derived values](../guides/derived-values.md)). It needs the same permissions as the save.

```json
{"id": null, "values": {"discount_percent": "10", "children": {"lines": [{"_key": "a", "qty": "3", "rate": "100.50"}]}}}
```

`id` is the record being edited, or `null` for a new one, and `values` is what a create or an update takes. The answer is 200 even while the form is
incomplete:

| Key | Holds |
|---|---|
| `values` | Every field the person may read, calculated, and `children` with each row under its `id` or the `_key` it was sent with. A value its field refuses is `null` |
| `errors` | Messages by path, such as `lines.a.qty` |
| `states` | Why a value is still empty, by path: `required-input` for a required field nobody has filled in |

A field nobody may write (calculated, derived, the State) is refused here as on a save.

## Login and revocation

Password verification and session admission use the sessions database, so an
ordinary sign-in can finish while a business writer holds the main database.
The account, role, realm and credential generation are rechecked after password
hashing. A revocation racing with admission leaves any stale session unusable.
The attempt is counted (per username and per client network) before the hash, and the
hashing slot is held for the hash only, never across a database write. A busy slot is
waited for briefly; a refusal still counts against the network, not the username. A finished
sign-in, including its two-step code, clears the username's failures and gives the network
its attempt back.
See [production operations](../operations/production.md#sign-in-limits-and-password-hashing).

Account-wide revocation advances a generation in the main database. A cookie
session or pending two-step ticket must match it. Recovering older sessions-file
contents after a committed password reset therefore cannot restore those sessions
or tickets. A password-changing device is retained only by explicitly moving its
session to the new generation. Existing databases gain the generation columns
additively at startup; existing sessions begin at generation zero.

The two-step completion transaction still owns the main write lock: TOTP replay
counters and backup-code consumption must remain atomic. Login independence does
not move those security writes into the sessions file.

## Large releases and discovery

Release restore uses a complete server-owned snapshot, including nested rows.
It can restore collections larger than the 100 rows embedded by a record detail,
while retaining field, scope, row-count and state checks. A normal client sending
a full list for a paginated collection is still refused; clients use child change
sets to preserve rows they have not loaded. Recreated descendant rows and the
restored document commit together or roll back together.

Discovery follows readable children to every declared depth. Read and write JSON
schemas include nested collections, section headings and bounded change sets;
hidden descendants and fields remain omitted. The existing array `items` contract
is retained while a declared collection with change sets also accepts an object.

