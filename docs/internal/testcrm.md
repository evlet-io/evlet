# testCRM

testCRM is a small CRM declared only in Python models: `examples/testcrm/models.py`. It has no
frontend code and no custom views. Every screen comes from the generated UI at the site root (`/app/<model>`). It is the
working tester for the model engine and the UI framework ([owner decision 4](architecture.md#owner-decisions)). The data is fictional. It is not a production CRM.

## Run it

```sh
bash scripts/testcrm.sh
```

The launcher needs the Playground's setup (`bash scripts/playground.sh --setup`). It:

1. creates a disposable project in a new temporary directory,
2. copies `examples/testcrm` into its `apps/`, creates the instance `crm` (timezone
   Asia/Dubai) and installs the app, exactly like `evlet install`,
3. seeds fictional UAE data (`scripts/testcrm.py`) and prints the users and their password,
4. starts the backend on `127.0.0.1:8010` and the UI development server on `127.0.0.1:5180`,
   then prints the address: `http://127.0.0.1:5180/`.

Control-C stops both servers and deletes the project. `EVLET_KEEP_DATA=1` keeps it.
`EVLET_BACKEND_PORT` and `EVLET_FRONTEND_PORT` change the ports, and `EVLET_TESTCRM_PASSWORD`
sets the password instead of a random one. Nothing touches `examples/playground/.data`.

Users: `admin` (admin), `sara`, `omar` and `rahul` (sales people, the editor role) and `vera`
(viewer). The seed has 10 organizations, 12 contacts, 8 products, 17 deals in every stage
(three won, one lost, one with 150 lines), 8 leads and tasks.

testCRM runs as an instance with a secret key, so the admin role needs two-step sign-in
(`security.two_step_roles`, see [Settings](../guides/settings.md)) when the `cryptography` package is
installed: admin's first sign-in sets it up with an authenticator app. The HTTP tests and the
fixture recorder finish it with the set-up secret, then one backup code per sign-in
(`scripts.testcrm.finish_sign_in`).

To build a project without serving it: `.venv/bin/python -m scripts.testcrm build DIRECTORY`.

## The app package

A flat app needs only `__init__.py`, `pyproject.toml`, `setup.py` and `models.py`. Before this
phase only a `models/` package was discovered; a single `models.py` module now counts too.

## What each model shows

| Model | Engine features |
|---|---|
| Organization | `Select`, `URL`, `Phone`, `Tags`, bounds, `Meta.layout`, `key_fields`, `relations` with order and labels, per-record measures over deals (`Count`, `Sum` with `where`), a model measure, `Attachments` |
| Contact | `Link` with an index, `Email`, a stored calculation through a Link path (`F("organization.emirate")`), `Meta.activity = Activity()` and `Meta.mail = Mail(match=("email",), kind="contact")`, so emails with the person from a salesperson's own mailbox show in its Activity |
| Product | `unique` field, `Boolean`, read only for sales |
| Booking | Posted by the deal's `@release` / `@release.exit` hooks (`source = Reference(index=True)`, `reversal`), `Meta.api = "read"`, a measure |
| Deal | `Sequence` (`DL-{year}-{n:04}`), `State` with steps and guarded rules (`when=`), admin-only rules (Reopen, Void with a required remark), locked, release and final steps, a `@state("won")` hook, `@action` with `inputs` and `available_when`, `applies_when` and `versioned=False`, `initial=` through a Link, a calculated `Percent` through nested `when()`, `round()`, `days()`, `coalesce()`, `today()` in a virtual result, a `Table` of up to 1,000 lines, `sum`, `count` and `where(row.recurring == True)` aggregates, `@release` and `@release.exit` posting and reversing a booking, model and per-record measures (won this month through `month_start()`), `key_fields`, `relations`, `Attachments`, a row scope with `default=CurrentUser` on the owner, and field lists per role |
| Deal line | `initial=` from the product (description, rate, taxable), a discount `Percent`, an auto-rounded amount, VAT through `when()` and `parent.vat_rate` |
| Task | `Time`, `Duration` with `applies_when`, a virtual `Boolean` from `today()`, Links to Deal and Contact |
| Lead | `State` with a guard on the score, `applies_when` with `required_when` on a reason that Mark lost asks for, an action that creates other records, `Meta.mail = Mail(match=("email",), kind="lead")` |

### Permissions

- admin: everything, plus the admin-only rules on deals: Reopen a won deal (back to
  negotiation, with a remark; it cancels the booking) and Void it (with a remark).
- Sales people (editor): read and write organizations, contacts, leads and tasks; read products
  and bookings; on deals a row scope (`owner` is their username) and field lists without
  `internal_notes`. A deal they create is theirs: the owner fills in with their username.
- Viewer: reads everything except a deal's internal notes and the fields only sales use.

### Interconnected work

- **Winning a deal** (the `won` rule and `@state("won")` on `on_won`) sets `won_on` and the next step, makes the
  organization a customer through `context.update`, creates a kick-off task through
  `context.create`, and posts one booking in `@release`, all in the move's transaction.
  Reopening or voiding a won deal writes the reversing booking.
- **Schedule follow up** (an action with a date and a note) sets the next step and creates a call
  task for the owner.
- **Convert to deal** on a qualified lead creates the organization, the contact and a deal, moves
  the deal to qualified with `context.move` and links it to the lead.

## Tests

| Where | How | What |
|---|---|---|
| `tests/web/test_testcrm.py` | The installed app, real SQLite, authenticated ASGI requests | Sign in; schema per role; list sort, search, filter, paging and measures; field edits; line change sets (add from a product, edit, reorder, remove) and totals; 150 lines with paging; the lost reason that Mark lost asks for; guarded moves and their reasons; win: task, customer, booking, reopen and its reversal; actions; the row scope and hidden fields for sales and viewers; two sessions editing one deal; the activity of a won deal, notes and follow ups |
| `frontend/src/evlet/tests/testcrm-*.test.ts` | The real screens in jsdom over responses recorded from testCRM (`testcrm-fixture.json`) | Sign in and the sidebar; list search, saved views per stage, sorting; the board moved with the keyboard; the command palette; lines edited, added from a product, reordered, saved and removed with instant totals; moves to won with the lock, the posting and the created task; a blocked move; Mark lost with its reason dialog, then the reason edited in place; the lead's reason checked in the dialog; 150 lines paged in and one edit saved as a change set; a conflict and Reload; another person's deal; a viewer and an admin; the Activity tab and a note |
| `npm run bench:ui` | jsdom | The 100-deal list, the 1,000-line deal and one line edit ([Performance and limits](../operations/performance.md)) |

Regenerate the recordings with `.venv/bin/python -m scripts.generate_testcrm_fixtures` and
review the diff. Each scenario is a list of phases: the reads the screens make, one write, then
the reads after it. The replay stub (`testcrm-helpers.ts`) answers a read from the latest phase
reached and moves on at each write; a request the recording lacks fails the test with its key.
Dates set from today (`won_on`, the kick-off task) follow the day of recording.

The same flows were driven by hand in a real browser against `scripts/testcrm.sh` (sign in,
sidebar, search, lines, product suggestions, reorder, save, moves, win, lost reason, lead
conversion, board drag and keyboard, palette, 150 lines, scope, viewer, conflict).

The activity is checked on both sides. `test_activity_activity_records_moves_the_win_and_what_people_add`
reads a won deal's history over HTTP: the moves, the win with the kick-off next step and its date,
the earlier edits, the number and the create, then a note, a
follow up and its completion, a viewer's partial view and another sales person's refusal. The
screen test opens the same deal on its Activity tab and adds a note through the activity route.

## Gaps found

Fixed in `ui-final/06-testcrm-findings`: a move now carries the values its target state needs
(`asks` in `_moves`, a dialog on the record), `default=CurrentUser` fills the owner, a measure's
`where=` compares dates with `today()`, `days()` and `month_start()`, and declaration errors name
the field (a layout leaves the rest for Other).

- **A Child at module level.** Discovery registers every `Model` subclass in `models.py`. A `Child`
  there is now refused with `Line is a Child row model. Declare row models inside their document
  with Table(...)`, instead of becoming a root model.
- **Screens.** Fixed here: the child table footer took a filtered sum (`recurring_total`) for the
  Amount column; the lines lock note kept the state the page opened with; the Related side block
  did not count again after a move or action. Fixed in `ui-final/06`: the measures strip and stage
  counts follow the search box; link titles are read once per model per page and cached; typing in
  a grid Link cell opens its search; the lock banner offers only the corrections the user can make;
  Undo after a board move only when a move back exists; a dialog commits the field being typed in
  when it is submitted (Convert to deal kept its date).
- **Performance.** Opening a 1,000-line deal took about 160 ms in jsdom, over the 100 ms budget. It
  takes about 80 ms now, and a line edit about 5 ms ([Performance and limits](../operations/performance.md)).

