# API stability

An Evlet app is a separate package that imports Evlet. This page says which Evlet names an
app may rely on, how they change, and what stays internal. Evlet is pre-1.0 and not
production ready, but the rules below hold from 0.3 on.

## Version plan

- **0.4.x: finishing (done).** Releases fixed bugs and added the pending features. Breaking
  changes happened, each with an upgrade note in the changelog.
- **0.5: feature freeze (done).** 0.5.0 froze Evlet's features and its app-facing list, the snapshot in
  `tests/fixtures/public-api.json`:
  - 0.5.x releases are fixes, polish, performance and documentation only. No new feature areas.
  - The snapshot changes only for a fix, or for a gap an app is actually blocked on. Each such
    change needs the owner's approval first, and gets a `CHANGELOG.md` entry.
- **0.6: the server agent and headless Evlet.** 0.6.0 ends the freeze with the owner's approval. A minor release
  may change the snapshot again, each change with an upgrade note in the changelog.
- **1.0: first real users.** Evlet moves to 1.0 when it has its first real users.

## The public surface

Each item below is public. The page it links to documents it; this page does not repeat the
details.

| Surface | Where it is documented |
| --- | --- |
| Every name in `evlet.__all__`, with its arguments | [Root exports](exports.md), and the page each row links to |
| The keywords every field takes (`required`, `default`, `label`, `help_text`, `visible_if` and the rest), `copy=`, `remember=`, `standard_filter=`, `derived=True` | [Fields](fields.md), [derived values](../guides/derived-values.md) |
| Every model `Meta` option | [Model Meta options](model-meta.md) |
| Record identity (`id`, `name`, `title`), `_audit` and the reserved `evlet_*` record columns | [Models and records](models.md) |
| `Session` and `Context` methods the guides document, such as `insert_many`, `lock`, `reserve_ids`, `aggregate`, `unlocked_periods` and `move` | [Queries](queries.md), [write to a ledger](../guides/ledger.md), [measures](../guides/measures.md), [closed periods](../guides/closed-periods.md) |
| `self.context.session` in hooks and action handlers | [Model actions](../guides/actions.md#the-transaction-session-in-hooks-and-actions) |
| States, moves, their routes and answers, and how a state shows | [States and moves](../guides/states-and-moves.md) |
| Prompts, `Outcome` and bound records | [Prompts](../guides/prompts.md) |
| The Activity, its routes and `evlet activity verify` | [Activity](../guides/activity.md) |
| Record layouts and compact record pages, with their schema keys | [Record layouts](../guides/record-layouts.md) |
| Section rows | [Section rows](../guides/section-rows.md) |
| Measures, their trends and colours, and the aggregate routes | [Measures](../guides/measures.md) |
| Image fields and their routes | [Attachments and images](../guides/attachments-and-images.md#image-fields) |
| Currency storage, decimals and display | [Currencies](../guides/currencies.md) |
| Workspaces, their schema entry and override routes | [Workspaces](../guides/workspaces.md) |
| Site collections, templates and site tools | [Instance sites](../guides/sites.md) |
| Job progress, resumable tasks and a job's business context | [Background jobs](../guides/jobs.md) |
| The model script API: `Js`, the field hooks, `Meta.script`, `Meta.on_open` and the browser `evlet` global | [Model scripts](../guides/model-scripts.md) |
| The browser client of hand-written pages: `/assets/evlet-client.js`, its exports and the calls its guide lists | [Custom pages](../guides/custom-pages.md) |
| The stored `RichText` HTML subset | [Rich text](../internal/rich-text.md) |
| `evlet.testing`: `TestApp`, `Client`, `TestResponse` | [Testing an app](../guides/testing-an-app.md) |
| The `evlet` command names and their subcommands | [CLI](cli.md) |
| The migration operation names | [Migrations](migrations.md) |

The contract covers each name and the arguments it takes: their names, order, whether they are
keyword-only, and their defaults. The behaviour each guide documents is public too.
`tests/guards/test_public_api.py` pins the names and signatures, the `evlet` command names with their
subcommands, and the migration operation names (`evlet.migrations.OPERATIONS`), so the tests fail on any
change that was not made on purpose.

`State.Level` and `self_approve=` are declared but not public until approval levels land.

## How a public name or argument changes

During the 0.5 freeze, every change below also needs the owner's approval first (see the version plan).

- **Adding** a name, or an optional argument, is allowed in any release.
- **Removing or renaming** a name or argument, or changing what an argument means, needs a
  deprecation first. The old form keeps working and raises a `DeprecationWarning` that names
  the replacement. It stays for at least one minor release (deprecated in 0.3, removed in 0.4
  at the earliest).
- Every change to the surface, additions included, gets a `CHANGELOG.md` entry that says what
  an app must change, and a snapshot update in the same pull request.

Before 0.5, some removals went without a deprecation release by owner decision, since Evlet has
no users yet. Each removed name fails with a message naming its replacement, and
[CHANGELOG.md](../../CHANGELOG.md) lists them.

A deprecation is a plain warning at the call site:

```python
import warnings

warnings.warn("Foo(bar=...) is deprecated; use Foo(baz=...)", DeprecationWarning, stacklevel=2)
```

Apps should pin Evlet to one minor series, such as `evlet>=0.6.0,<0.7`, and run their tests
with `-W error::DeprecationWarning` before they move to the next series.

## Deprecated names

These old names return the same object as the new one (so `isinstance` and existing migrations
keep working) and raise a `DeprecationWarning` once per process. They stay through 0.4.x and are
removed in 0.5 at the earliest.

| Old name | New name | Why |
| --- | --- | --- |
| `evlet.App` | `evlet.DevApp` | It is the local development shortcut, not the ASGI `Application` or an app package. |
| `State.Rule` | `State.Move` | It is one move between two steps, not a permission `Rule`. `State(rules=...)` keeps its keyword. |
| `evlet.Reference` | `evlet.AnyLink` | It is a link to a record of any model, not a `Ref` path. Its stored columns, schema kind `"reference"` and API values are unchanged. |

Names that look alike but were kept, because each one's page tells them apart:

- `Rule` (permissions), used in every model's `permissions`.
- `Application` and `AppDefinition`; `AppDefinition` belongs to the nested layout only.
- `Table`, `ChildTable` and `TableSection`; `ChildTable` belongs to the nested layout only.
- `Ref`, a path for defaults and filters.
- `Query`; the module `evlet.query` is internal.

`makemigration` and the Controls export write the new names. Run your tests with
`-W error::DeprecationWarning` to find the old ones.

## Changing the surface

1. Make the change, with a deprecation if it removes or changes anything.
2. Regenerate the snapshot:

   ```bash
   .venv/bin/python tests/guards/test_public_api.py
   ```

3. Review the diff of `tests/fixtures/public-api.json`, and add a `CHANGELOG.md` entry.

## Internal

Apps must not depend on these. They can change in any release without a deprecation:

- Modules and names that are not listed above, even when they can be imported, such as
  `evlet.statemanager`, `evlet.guards`, `evlet.measures`, `evlet.database` helpers, `evlet.cli`,
  `evlet.controls_*`, `evlet.sqlite` and `evlet.ui.metadata`.
- The query builder (`evlet.qb`) and the database adapter interface (`evlet.adapter`, the
  connection methods and the `Database` methods listed in
  [database adapters](../operations/database-adapters.md)). They are documented for framework work
  and for people who write a dialect, and are provisional: they may change in a minor release,
  with a `CHANGELOG.md` note.
- Names that start with an underscore, and dunder attributes such as `__fields__`.
- Methods of exported classes that the guides do not document, such as `Policy.scope` or
  `Registry.plan_for`.
- The stored layout of tables Evlet manages (`evlet_*`), and the browser framework in
  `frontend/` beyond the model script API.

HTTP routes and `/api/schema` are described on their own pages ([HTTP API](http-api.md)). Their
changes are noted in `CHANGELOG.md`, but the snapshot test covers only the Python surface.
