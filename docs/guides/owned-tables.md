# Owned tables

```python
lines = Table(InvoiceItem, min_rows=1, max_rows=500)
```

* `max_rows` (default 100) bounds one collection, up to 1,000. Values above 1,000, below 1,
  or below `min_rows` are rejected when the model is declared. Tables under a legacy (non
  finite-v1) root keep at most 100 rows; a larger `max_rows` there is rejected at registration.
* `min_rows` (default 0) is checked on every save: "Add at least one row" or "Add at least N
  rows". `required=True` still works and means `min_rows=1`; `required=True` with
  `min_rows=0` is rejected.
* The plan records `min_rows` and `max_rows` on each table entry. The Python and browser
  engines refuse a collection above its `max_rows` with `CALCULATION_LIMIT_EXCEEDED`.
* Rows keep an explicit, stable order in the framework column `evlet_position`. New rows
  without a place append. Reordering is a row change (below).
* `/api/schema` lists `min_rows` and `max_rows` with each child collection. A legacy
  `ChildTable` reports 0 and 100.

## Row changes

POST and PATCH accept each collection either as the full list of rows (rows left out are
removed, as before) or as a change set that names only what changed:

```json
{"children": {"lines": {
  "create": [{"_key": "n1", "qty": "2"}],
  "update": [{"id": "01hc1sd9vc1ye", "qty": "3", "children": {"parts": {"delete": ["01hc1sdb0j8m4"]}}}],
  "delete": ["01hc1sd9vc1yf"],
  "order": ["n1", "01hc1sd9vc1yg", "01hc1sd9vc1ye"]
}}}
```

* Rows the change set does not mention keep their values and their place.
* `create` rows take no `id`. A `_key` works as before: unique in the document, mapped to the
  new ID in `_row_ids`, and used to address errors (`lines.n1.qty`).
* `update` rows carry the `id` of a saved row of this collection. `delete` lists saved IDs.
  An ID may appear once across `update` and `delete`.
* `order` lists saved IDs and the `_key` of rows created in the same request. The listed
  rows take that order within the places they already hold; rows not listed stay where they
  are. Sending every visible row always gives exactly that order. A created row that is not
  listed appends.
* Rows inside `create` and `update` may carry their own `children` in either format, at
  every depth.
* Everything, including recalculated parent totals, commits in one transaction. Any row
  error rolls back the whole request; errors use the same keys as the full format.
* Permissions are the same as for the full format: rows hidden by a row scope are kept and
  cannot be updated, deleted or ordered (the request fails as if the ID did not belong to the
  collection); a delete needs delete permission on the whole subtree; changed rows need
  update permission and must stay inside the row scope; created rows need create permission.
  Rows a request places with `order` (or by a full list) need update permission when their
  position changes. Positions of other rows shift without a check.
* A legacy `ChildTable` registered on `Application` accepts `create`, `update` and `delete`
  on document models. It has no stored order, so `order` is rejected there.
* Request bodies are limited to 64 KiB. Clients that build large collections send rows in
  several change sets.
* A full list is refused with 422 when the collection holds more than 100 rows the user can
  read, because a detail embeds only the first 100 and a list built from it would remove the
  rest. Use a change set for such collections; full lists keep working up to 100 rows.
* Rows hidden by a row scope keep their places and their stored positions, for full lists and
  change sets alike. A full list fills the places of the visible rows in order; extra rows
  append. Other rows keep their stored position when it still fits the new order. Only rows
  saved with equal positions can force a renumbering of the whole collection.

## Reading large tables

A detail response embeds at most 100 rows per collection, at every depth. Collections with
at most 100 readable rows look exactly as before. A larger collection embeds its first 100
rows, and the record gains `children_pages`:

```json
"children_pages": {"lines": {"total": 1000, "limit": 100, "partial": true}}
```

`GET /api/{model}/{id}/lines/{name}?limit=&offset=` returns one page of a collection in
position order: `{"items": [...], "total": n, "limit": l, "offset": o}`. `limit` is 1 to
100 (default 100). Nested collections alternate names and row IDs:
`/api/project/01hc1sd9vc1ye/lines/phases/01hc1sdb0j8m4/tasks`. Every row on the path must be readable and belong
to the row before it. Items have the same shape as embedded rows (readable fields only,
no `evlet_owner` or `evlet_position`), embed their own collections and carry their
virtual (`stored=False`) results, calculated over the whole saved document. `total` counts the
rows this user can read. `Context.get` in Python returns every readable row.

The ETag of a document covers every row the user can read, not only the embedded page, so a
change to row 101 or later (its values or its place) makes an older `If-Match` fail with 409.
Write responses carry the new ETag.

Loading a document costs one statement per table level and chunk of 500 owners for the
rows, plus one per Link target model for permission checks, whatever the row count. See
[Owned tables](../operations/performance.md#owned-tables).

## Server writes

All ordinary writes settle the document in the existing transaction:

* Routes, `@action`, prompts and services write through `Context`, which loads the whole
  tree, merges permitted source changes, settles, validates and persists parent before
  child. Any failure rolls back everything.
* Nested rows use the same `children` envelope at every depth, as full lists or change sets
  (see [Row changes](#row-changes)). `_key` values must be unique across the document;
  `_row_ids` maps them to new IDs.
* Clients send source fields only. A submitted calculated value, even an equal one, is
  `COMPUTED_FIELD_WRITE`. Actions cannot assign calculated fields either.
* A document's `derive()` runs on every write and preview after the formulas that read nothing it
  sets and before those that do, so it reads final line amounts and formulas read the values and
  rows it builds; reading a formula that depends on them inside `derive()` is an error. Its
  `derived=True` fields and Tables are refused to clients with `DERIVED_FIELD_WRITE`
  ([Derived values](derived-values.md)).
* Removing a row removes its subtree and needs delete permission on every descendant.
* A client may pin the plan it previewed with `"_calculation": {"model_schema_hash": ...}`
  in POST/PATCH bodies (or `"calculation"` in `/api/_draft`). A different active plan is
  a 409 `SCHEMA_VERSION_MISMATCH`. Responses include the active `_calculation`.
* Legacy `Action` handlers cannot be registered on finite-v1 roots.
* `Session.create/update/delete` refuse finite-v1 models unless wrapped in
  `with tx.maintenance():` for an audited repair. The caller must restore calculated
  values afterwards; maintenance does not recompute them.

Reading a saved record never recalculates or rewrites it. Each saved finite-v1 document
records the formula version it was calculated with (`evlet_calculation_versions`, created at
startup for apps with finite plans; a document with no recorded version adopts the active one
on its next write). The formula version covers only the formulas and the fields they read or
write (type, scale, bounds). It also covers `applies_when`, which can clear a value
calculations read, but not `initial`, `required_when` or `locked_when`, which never change
a saved result. Adding an unrelated field or changing a default, label or text
limit does not change it. Writing a document saved under other formulas is a 409
`SCHEMA_VERSION_MISMATCH` until the client resubmits with
`"_calculation": {"model_schema_hash": <active>, "recalculate": true}`. Actions, prompts
and services that write such a document get the same 409; recalculate it through the
route first. Formula changes never backfill stored totals on their own; use the `Recompute`
migration operation ([Recalculating stored values](../reference/migrations.md#recalculating-stored-values)) to
recalculate them explicitly.

Locked records and records in their released set (a `release=True` step) are the exception. A
record in a locked step keeps its saved results on ordinary writes. The draft preview and the
record's detail follow the same rule, so they show the values a save would keep. A trusted Session
write to a `derive()` model is the one difference: only the released set keeps its results, because
hooks and app code write to a locked document and its derived values must follow. A record in its
released set keeps them on every write, moves and actions included, and needs no recalculation
request; asking for one is refused with 409 (`This record is released, so it keeps its saved
results. To change its totals, move it out of the released set.`). Inside the set only
`versioned=False` fields change ([Releases and versions](hooks-and-releases.md#releases-and-versions)).
`Recompute` skips records in their released set and reports how many it kept, so what their
`@release` posted always matches their saved totals; every other record is recalculated. An admin
may include released records for one migration run with `evlet migrate <instance>
--recompute-posted`; each changed one is recorded in Activity with `"posted": true`
([Recalculating stored values](../reference/migrations.md#recalculating-stored-values)). A rule out of the released set
runs `@release.exit`, after which the record can be corrected and released again. Draft previews of
a locked or released record show the values a save keeps.

## Child tables and transactions

A child is an ordinary registered model with a required Link to its parent:

```python
from evlet import Boolean, ChildTable, Link, Model, Text

class ProjectTask(Model):
    project = Link(Project, required=True, index=True)
    title = Text(required=True, max_length=160)
    done = Boolean(required=True, default=False)

app = Application(database, auth=auth, children=(
    ChildTable(Project, 'tasks', ProjectTask, 'project', 'Tasks'),
))
```

Register ProjectTask with the same Registry and create its table through an explicit
migration. Child models do not have standalone HTTP CRUD routes or navigation.
Parent details include `children: {tasks: [...]}`. Parent POST/PATCH accepts that
same structure. Omit children to preserve them; include a collection to replace its
rows. Existing rows carry their IDs, new rows omit IDs, and omitted existing IDs
are deleted. An existing row containing only its ID is retained with read access and is not
updated. This lets create-only or delete-only users preserve other rows in the
collection. Sending changes to an existing row still requires update access.
Clients cannot set the parent Link, move rows between parents, or repeat a row ID. A collection contains at most 100 rows. Nested child collections
are not supported. Declarative document models also accept change sets
(`create`, `update`, `delete`) for these collections. Each schema `children` entry says
which with `row_changes` (true on document models, false here); see
owned tables. The form checks create permission for new-row inputs, update
permission for existing-row inputs, and delete permission for removing saved rows.
An unsaved row can be discarded without delete permission.

Parent and child changes commit in one SQLite transaction. Validation, permission,
or foreign-key errors roll back all changes. Child model/field/row permissions also
apply. Parent deletion removes owned children only when the user can delete each
row. Ordinary Links outside the collection still restrict deletion. Concurrent
collection replacements use the last successful write; there is no optimistic
version conflict UI.


## Hidden rows

Replacing a collection applies to the rows the user can see. Hidden rows are kept, and
submitting a hidden child id is rejected. Deleting a parent still requires permission to delete
every owned child.
