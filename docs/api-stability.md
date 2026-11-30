# API stability for apps

An Evlet app is a separate package that imports Evlet. This page says which Evlet names an
app may rely on, how they change, and what stays internal. Evlet is pre-1.0 and not
production ready, but the rules below hold from 0.3 on.

## Version plan

- **0.4.x: finishing.** Releases keep fixing bugs and adding the pending features. Breaking
  changes still happen, each with an upgrade note in the changelog; renames and removals fail
  with a message naming the replacement.
- **0.5: semi-stable.** Evlet moves to 0.5 only once most known bugs are fixed and the pending
  features are in. From 0.5 on, releases only perfect what exists: fixes, polish, performance and
  documentation, with no new feature areas.
- **1.0: first users.** Once Evlet has actual users, it moves straight to 1.0, skipping any
  further 0.x minors.

## The app-facing surface

- **Root exports.** Every name in `evlet.__all__`: fields, `Model`, `Child`, `Registry`,
  migrations, permissions (`Policy`, `Rule`, `own_customer`, `SCOPES`), the state manager
  (`State` with `State.Step`, `State.Move` and `State.Remark`, the hooks `validate`, `state`,
  `state.exit` and `release`, and `action`), form sections and record layouts (`Section`,
  `Main`, `TableSection`, `Html`, and `Related` and `Chart` as layout blocks), prompts (`Prompt`, `Outcome`), measures, settings, connectors,
  storage, jobs, routing and the application classes. Import them from `evlet`, not from the
  module that defines them. `AppDefinition(views=())` stays accepted for apps scaffolded
  before 0.4; a non-empty `views` or a `ui` registry is refused.
- **Model scripts.** `Js`, the field keywords `on_change`, `tooltip=Js(...)`, `look` and
  `control`, `Meta.script`, `Meta.on_open`, `Main(custom=)` and `Section(..., custom=)`, and the
  browser API a script gets: the `evlet` global, `evlet.Model` with `model`, `id`, `is_new`,
  `state`, `field`, `table`, `call`, `move`, `save`, `reload`, `api` and `ui`, the field, table
  and row views, and the hook arguments ([model-scripts.md](model-scripts.md)). This is the only
  public part of `frontend/`. `Extend` with `Meta.model`, `script`, `on_change` and `on_open`, and
  `AppDefinition(extensions=)`, add checks and script hooks to another app's model.
- **Field keywords.** The keywords every field takes (`required`, `default`, `label`,
  `help_text`, `visible_if` and the rest), which are defined once on the field base class.
- **States and moves.** `State(*steps, rules=(), default=, show=)`, `State.Step(key, label,
  color=, lock=, release=, final=)` and `State.Move(from_, to, label, key=, by=, when=, remark=,
  ask=, primary=, reject=)` with rule keys, `POST /api/{model}/{id}/moves/{key}` with its body,
  checks and answers, `context.move(model, id, key, *, remark=None, **values)`, `_moves`,
  `_locked`, the schema's `state` entry, the Activity's `rule` and `remark`, `versioned=False`,
  and `by=()` for rules only the application makes, with its 403 `<label> is made by the
  application only` ([states-actions.md](states-actions.md)). `State.Level` and `self_approve=`
  are declared but not public until approval levels land (0.4.6, PR 2). The State field is always
  named `docstate` and shows as "Status" unless it declares a `label`; any other name, and a
  `docstate` that is not a State, fails when the class is defined. The rename came without an
  alias or a deprecation release, by owner decision. 0.4.6 removed `Move`,
  `confirmable`, `track_changes`, `Meta.revisable`, void, revise, unpost and repost,
  `before_close`, `changed`, `Model.validate()` and the lifecycle decorators without a
  deprecation release, by owner decision ([CHANGELOG.md](../CHANGELOG.md)).
- **Records.** `Model.to_dict`.
- **Activity.** `Activity(tamper_evident=)` as `Meta.activity`, the `activity` Rule operation,
  `GET` and `POST /api/{model}/{id}/activity`, `_activity` and the schema's `activity` entry, and
  `evlet activity verify` ([activity.md](activity.md)). They replaced the Journal names (`Journal`,
  `Meta.journal`, `journal`, `/journal`, `_journal`, `evlet journal verify`) without a deprecation
  release, by owner decision; each old name fails with a message naming its replacement
  ([CHANGELOG.md](../CHANGELOG.md)).
- **No `evlet.ui` page names.** The Python page API was removed in 0.4 without a
  deprecation release, by owner decision, since the browser never rendered it
  ([CHANGELOG.md](../CHANGELOG.md)). `evlet.ui.metadata` stays internal.
- **Removed in 0.4.11.** `Effect`, `Swap`, `Negate` and `Meta.effects` (post in `@release`, reverse in
  `@release.exit`), `Slip`, `Dialog` and their `/api/_slips` and `/api/_dialogs` routes (use `Prompt`), the
  manual Release (`POST /api/{model}/{id}/release`, `Context.release()`, the `release` operation), legacy
  `Action(...)` and `actions=`, and `Meta.derives` (`derived=True` on the field) went without a deprecation
  release, by owner decision, since Evlet has no users yet ([CHANGELOG.md](../CHANGELOG.md)).

- **Record times.** Record details carry `_audit` (`created_at`, `created_by`, `modified_at`,
  `modified_by`), and the column names `evlet_created_at`, `evlet_created_by`, `evlet_modified_at`
  and `evlet_modified_by` are reserved on every model ([model-engine.md](model-engine.md#record-times)).

- **Record identity.** Every record has `id`, `name` and `title`. `id` is a 13-character text id in
  JSON and URLs and a `RecordId` in Python; `name` and `title` are reserved field names on record
  models ([model-engine.md](model-engine.md#record-ids)). Evlet makes every id; a caller-supplied `id`
  on any create or update path is refused with a `ValidationError` on `id` (HTTP 422), and the
  database refuses a raw id `UPDATE` ([model-engine.md](model-engine.md#only-evlet-makes-ids)).

- **Rich text storage.** `RichText` values are the HTML subset in
  [internal/rich-text.md](internal/rich-text.md): the allowed tags and attributes, and the canonical
  form the server writes, are public, so other clients and stored records keep working. Adding a
  node type (images, then mentions) widens the subset; nothing is removed without a deprecation.
  Images are `<figure class="rt-sm|rt-md|rt-full"><img data-attachment="<id>" alt="...">` with an
  optional `<figcaption>`. Activity notes and messages also keep mentions, `<span data-mention="<user id>">`. The
  `<name>_text` column is internal.

- **Model `Meta` options.** `tests/test_public_api.py` pins the option names, among them `api`
  (`"full"`, `"read"` or `None`), `period`, `period_scope` and `status` (the Select or State shown
  as the status badge, [states-actions.md](states-actions.md#meta-status)), `list_tabs` and `list_tab`
  (the list's tabs and the one it opens on, [ui.md](ui.md#list-tabs)). `Session.unlocked_periods(reason)`
  and `Context.unlocked_periods(reason)` are public for trusted code
  ([model-engine.md](model-engine.md#closed-periods)). From 0.4.22, `evlet.periods.lock_date(context, model,
  scope_id=None)` and `evlet.periods.set_lock(context, model, scope_id, date, reason)`, `evlet.trusted()`,
  `Report.trusted`, `Column(unit=Ref(...) or a callable, report=, filters=)`, `Field(remember=)` and
  `Meta.importable` with the `/api/<model>/import`, `/api/<model>/import/check` and `/api/<model>/remembered`
  routes are public too ([model-engine.md](model-engine.md#reading-and-setting-locks-from-code),
  [reports.md](reports.md#trusted-reads)).

- **Compact record pages.** `Meta.cards` (zero to five derived fields, including those `derive()` sets, or per-record measures),
  `Main(fields, title=None)` and `Main('table')` for the main zone (the 0.4.9 form `Main(fields, *tables)` still
  reads as one Main per part), `Section(..., collapsed=True, description=None)`, `TableSection(name, *,
  collapsible=True, collapsed=True, panel=True)`, and the schema keys they add: `cards` on a model entry,
  `record_layout` on every model entry with `name` and `"main"` on each block (and `collapsible` and `collapsed` on a
  TableSection), `"main": true` and `"heading": true` on layout sections, and `description` on a layout section
  ([ui.md](ui.md#record-layouts)). A wrong layout item is ignored with a warning (`Registry.layout_warnings`)
  rather than failing.

- **Ledger models and transaction locks.** The `Meta` options `ledger`, `append_only`, `timestamps`
  (`None`, `"created"`, `"modified"` or `"both"`) and `indexes`, the `created_at` and `modified_at`
  fields that timestamps add, integer ledger row ids, `Session.insert_many(model, rows)`,
  `Session.lock(*keys, timeout=None)` with `LockTimeout`, the `SetAppendOnly` migration, `AddIndex` and `DropIndex`
  with a tuple of fields, and `evlet ledger list`. A key's lock number (BLAKE2b of its canonical
  JSON) never changes between releases ([ledger.md](ledger.md)).

- **Indexes, id reservation and append-only errors.** `Meta.indexes` on normal models, with the
  same entry form as ledger models, and the saved schema's `indexes` list on a normal model's
  entry (left out when there are none). A broken unique entry raises `ValidationError` with the
  entry's fields as keys (HTTP 422). Ledger entries may name `id`. `Session.reserve_ids(model,
  count)` and an `id` in `insert_many` rows for reserved ids. A raw update or delete that an
  append-only table refuses raises `ConflictError`
  ([model-engine.md](model-engine.md#composite-and-unique-indexes), [ledger.md](ledger.md)).

- **Aggregates in a transaction.** `Session.aggregate(model, *, measures, group_by=(), filters=None,
  limit=None, after=None)` (`tx.aggregate`), with the arguments, limits and result of
  `Database.aggregate` ([measures.md](measures.md#ad-hoc-aggregates-in-python)). `evlet.measures`
  itself stays internal.

- **Trusted set-based queries.** `limit` (1 to 10,000) and `after` on `Session.aggregate` and
  `Database.aggregate` page through any number of groups in a stable order
  ([measures.md](measures.md#paging-through-many-groups)). `Session.list`, `Session.count`,
  `Session.aggregate` and their `Database` forms take `in` and `nin` lists of up to 30,000
  values in all per query
  ([model-engine.md](model-engine.md#long-in-lists-in-trusted-code)). HTTP, `Context`, Eva,
  tools, MCP and Connector keep 100 values per `in` and 500 groups per aggregate.

- **The transaction session in handlers.** `self.context.session` in a `@state` or `@state.exit`
  hook or an `@action` handler: the move or action's own `evlet.Session`, open only while the
  method runs and refused (`AccessError`, 403) on every other context
  ([states-actions.md](states-actions.md#the-transaction-session-in-hooks-and-actions)).

- **Derived values.** `derived=True` on a field, a Table or a row field of an edited Table, with
  `derive(self)`: when it runs (between the formulas that do not read derived values and those that
  do; reading one of those in `derive()` raises `AttributeError`), the read-only
  `self.context.session` it gets (`get`, `list`, `count`, `related`, `aggregate`), the
  `DERIVED_FIELD_WRITE` refusal (keyed `table.field` for a row field), the `read_only` flag on
  a derived field, a derived row field and a derived `children` entry in `/api/schema`, `self.model`
  (the model class) on the drafts it gets, and trusted `session.create`, `update` and
  `delete` of a model with `derive()` or of its rows settling the saved document, with
  `children=` on its create and update (a bare
  `Database` refuses them; `maintenance()` skips it) ([model-engine.md](model-engine.md#derived-values)).

- **Measure trends and colours.** `trend=` and `color=` on `Count`, `CountDistinct`, `Sum`, `Min` and
  `Max` in `Meta.measures`: a trend is a Date field name or `(field, grain, points)` with grain `day`,
  `month` or `year` and 2 to 24 points, on model-level measures only, and a colour is one of the Select
  `COLORS`. The defaults (`month`, 6 points), the `ValueError` at registry build, and the `trend`
  (`field`, `grain`, `points`) and `color` keys in a schema measure entry, present only when declared
  ([measures.md](measures.md#trends-and-colours)).

- **Image fields.** `Image()` and `Meta.image`
  ([model-engine.md](model-engine.md#image-fields)): the field type `"image"` in `/api/schema`, its
  value as the text id of a private image attachment in JSON (`int` in Python), the model-level
  `image` key (left out when unset or unreadable for the role), the upload body
  `{"name", "content", "purpose": "image"}` on `/api/{model}/{id}/attachments` and
  `/api/{model}/_images`, the image routes `GET /api/{model}/{id}/attachments/{image id}` and
  `GET /api/{model}/_images/{image id}`, PNG, JPEG, GIF and WebP only, `copy=` fixed at `False`, and the
  `ValueError` for a `Meta.image` that names no Image field.

- **Form focus.** `Meta.focus` on a model or a `Prompt`: one visible, writable, stored field (not
  calculated, hidden, read only, a `Table` or a `Sequence`), checked with a `ValueError` at registration,
  application start or when a prompt is first shown. The `focus` key on a model's `/api/schema` entry
  (left out when unset or unreadable for the role) and on a prompt's model (left out when unset). It is
  display only ([ui.md](ui.md#where-the-cursor-starts), [prompts.md](prompts.md)).

- **Prompts and bound records.** `Prompt` (`Meta.title`, `primary`, `layout`, `focus`, `load()`,
  `submit()`), `Outcome(message, open=, new=, data=)`, the `_outcome` key of an action's answer
  (`{"prompt": {...}}` with a ticket), `/api/_prompts/{ticket}/check` and `/submit`, and the bound records
  `Context.get`, `create` and `list` return, with their action, rule, `save`, `delete`, `move`, `reload`
  and `get` methods ([prompts.md](prompts.md)).

- **Section rows.** `Table(..., sections=True)` (a boolean, `ValueError` otherwise, and when the row
  model has a field named `section` or `derive()` builds the Table); `self.lines.sections()` as
  `(label, rows)` pairs with a leading `None` group; iteration yielding real rows only; section
  rows written as `{"section": label}` or `{"id", "section"}` from Python, `children=` and HTTP
  change sets and full lists; the `{"id", "section"}` entries in a record's `children` and in
  `lines/` pages; `sections` and `section_sums` on a schema `children` entry; the Activity's
  `sections` change; and the `sections` template variable on print designs
  ([model-engine.md](model-engine.md#section-rows)). The `evlet_sections` table is internal.

- **Duplicate options.** `Meta.duplicate` on a model (default `True`) and `copy=` on every field
  and on `Table` (default `True`), each checked as a boolean with a `ValueError` (`Meta.duplicate`
  when the registry is built, `copy=` when the field or table is defined). The `duplicate: false` key
  on a model's `/api/schema` entry and `copy: false` on a field or `children` entry, present only
  when off. Display only: they are not part of the stored schema or migration checksums
  ([ui.md](ui.md#duplicate)).

- **Job progress.** `JobContext.progress(done, total=None, message='')`, `JobContext.checkpoint`,
  `Task(..., resumable=True)` with its return-value contract (a JSON checkpoint, or `None` when
  done), `progress` in `GET /api/_jobs/<id>`, and `evlet jobs list`
  ([jobs-realtime.md](jobs-realtime.md#progress-and-long-jobs)).

- **Jobs that act.** `JobContext.business(tx, *, user=None, system=None, role=None)` with the identities and checks
  in [jobs-realtime.md](jobs-realtime.md#a-jobs-business-context), `User.system`, the Activity's
  `via` for a system name, `Context.enqueue(task, payload, *, key=None, target=None)` queuing after
  commit, `_job` on an action's detail, and `JobQueue.wake()` and `JobQueue.wait(timeout)`
  ([jobs-realtime.md](jobs-realtime.md#queue-a-job-from-an-action)).

- **Workspaces.** `Workspace` (with `home`), `NavSection`, `NavGroup` (with `color`) and `Shortcut` (with
  `icon`, `color`, `badge` and `new_tab`) with their arguments, the reserved `home`, `GET /api/_nav/badges`
  and its bounds, discovery of an app
  package's `workspaces.py`, `Application(workspaces=...)` and `AppDefinition(workspaces=...)`, the
  key scheme, and the `workspaces` entry of `/api/schema` with its item kinds (`model`, `report`,
  `api`, `url`, and `home` for Home), its group `section`, `color` and `link`, and `source` values. The report catalog's `source_kind` (`"ledger"`, `"model"` or
  null) is public too ([ui.md](ui.md#workspaces), [reports.md](reports.md)). So are the workspace
  override routes (`/api/_controls/workspaces`), their value format, the `custom` source and the
  role flag `customize_workspaces`, with their answers to people without access: 404, or 403 for
  someone who opens Controls without the flag ([controls.md](controls.md#workspaces)).
- **Site collections and tools.** The `_site/collections.json` format, the template tags of
  `evlet.templates`, the `evlet_site_render` job and its debounce, the `/api/_sites` routes, the site
  tools (`site_list`, `site_files_list`, `site_file_read`, `site_files_write`, `site_publish`,
  `site_rollback`) and the role flag `manage_sites` ([sites.md](sites.md#collections)).

- **How a state shows.** `State(..., show=...)` takes `"badge"` (the default), `"bar"` or `"none"`,
  and `State.Step(color=...)` and `Select(..., colors=...)` take the badge colours `blue`, `green`,
  `amber`, `rose`, `violet`, `teal` and `slate`. The values and the default are public
  ([states-actions.md](states-actions.md#how-a-state-and-a-status-show)).

- **Currency display.** `set_currency_display(application, value, *, actor='cli')`, the setting
  `display.currencies` with its entry form (`symbol`, `image`, `position`, `space`, `tint`,
  `decimals`) and its limits, and `currency_display` in `/api/schema` ([controls.md](controls.md#currencies)).
- **Currency decimals.** `currency_decimals(code, displays=None)`, `currency_unit(code, displays=None)`,
  `round_money(value, code, rounding='half_up', displays=None)`, `set_currency_decimals(application,
  decimals, *, actor='cli')`, `round_stored_money(application, code, decimals, *, actor='cli')`, `currency_decimals` in `/api/schema`, the 409 refusal when lowering a code's
  decimals, Currency storage at 6 places with values serialized with at least 2, and the
  `currency` entry of a finite plan's Currency targets ([model-engine.md](model-engine.md#decimal-places-per-currency)).
- **App tests.** `evlet.testing`: `TestApp(path, *, apps=None, instance=None, directory=None)` with
  `client(user=None, *, role=None)`, `as_admin()`, `user(username=None, *, role='admin', password=None)`,
  `context(user=None, *, role='admin')`, `model(name)`, `close()` and its use as a context manager;
  `Client` with `get`, `post`, `put`, `patch`, `delete`, `request` and `sign_in(username, password)`;
  and `TestResponse` (`status`, `data`, `headers`, `body`) ([testing.md](testing.md)). Import them from
  `evlet.testing`; they are not root exports.

For each of these, the contract covers the name and the arguments it takes: their names,
order, whether they are keyword-only, and their defaults. Model `Meta` options and the
behaviour each guide documents are public too. `tests/test_public_api.py` pins the names and
signatures, so CI fails on any change to them that was not made on purpose.

## How a public name or argument changes

- **Adding** a name, or an optional argument, is allowed in any release.
- **Removing or renaming** a name or argument, or changing what an argument means, needs a
  deprecation first. The old form keeps working and raises a `DeprecationWarning` that names
  the replacement. It stays for at least one minor release (deprecated in 0.3, removed in 0.4
  at the earliest).
- Every change to the surface, additions included, gets a `CHANGELOG.md` entry that says what
  an app must change, and a snapshot update in the same pull request.

A deprecation is a plain warning at the call site:

```python
warnings.warn("Foo(bar=...) is deprecated; use Foo(baz=...)", DeprecationWarning, stacklevel=2)
```

Apps should pin Evlet to one minor series, such as `evlet>=0.4.0,<0.5`, and run their tests
with `-W error::DeprecationWarning` before they move to the next series.

## Renamed in 0.4.x (old names deprecated)

A few root names read like other names from a different part of Evlet. Each now has a name that
says what it is. The new name is the class itself; the old name returns the same object (so
`isinstance` and existing migrations keep working) and raises a `DeprecationWarning` once per
process. The old names stay through 0.4.x and are removed in 0.5 at the earliest.

| Old name | New name | Why |
| --- | --- | --- |
| `evlet.App` | `evlet.DevApp` | Sat next to `Application` (the ASGI app) and `AppDefinition` (the nested-layout registration), and "app" also means an app package in the CLI. It is the local development shortcut: a `.data/` SQLite file and loopback sign-in. |
| `State.Rule` | `State.Move` | Read like `evlet.Rule`, the permission rule. It is one move between two steps, and the guides, routes (`/moves/{key}`) and `context.move` already call it a move. `State(rules=...)` keeps its keyword. |
| `evlet.Reference` | `evlet.AnyLink` | Looked like `evlet.Ref`, a path for defaults and filters that is not a field. It is a link to a record of any model, beside `Link` (one model). Its stored columns, schema kind `"reference"` and API values do not change. |

Names that look alike but were kept, because each one's guide already tells them apart and a rename
would touch most apps:

- `Rule` (permissions), used in every model's `permissions`.
- `Application` and `AppDefinition`; `AppDefinition` belongs to the nested layout only.
- `Table`, `ChildTable` and `TableSection`; `ChildTable` belongs to the nested layout only.
- `Ref`; once `Reference` is `AnyLink` it has no look-alike.
- `Query`; the module `evlet.query` is internal.

`makemigration` and the Controls export write the new names. Run your tests with
`-W error::DeprecationWarning` to find the old ones.

## Changing the surface

1. Make the change, with a deprecation if it removes or changes anything.
2. Regenerate the snapshot:

   ```bash
   .venv/bin/python tests/test_public_api.py
   ```

3. Review the diff of `tests/fixtures/public-api.json`, and add a `CHANGELOG.md` entry.

## Internal

Apps must not depend on these. They can change in any release without a deprecation:

- Modules and names that are not listed above, even when they can be imported, such as
  `evlet.statemanager` and `evlet.guards` (import from `evlet`), `evlet.database` helpers, `evlet.cli`, `evlet.controls_*`, `evlet.sqlite`
  and `evlet.ui.metadata`.
- The query builder (`evlet.qb`) and the database adapter interface (`evlet.adapter`, the
  connection methods and the `Database` methods listed in [database-adapters.md](database-adapters.md)).
  They are documented for framework work and for people who write a dialect, and are provisional:
  they may change in a minor release, with a `CHANGELOG.md` note.
- Names that start with an underscore, and dunder attributes such as `__fields__`.
- Methods of exported classes that the app guides do not document, such as `Policy.scope`
  or `Registry.plan_for`.
- The stored layout of tables Evlet manages (`evlet_*`), and the browser framework in
  `frontend/` beyond the model script API above.

HTTP routes and `/api/schema` are described in their own guides. Their changes are noted in
`CHANGELOG.md`, but the snapshot test covers only the Python surface.
