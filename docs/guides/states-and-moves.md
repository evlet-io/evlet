# States and moves

A `State` field holds a document's steps and the moves between them.
[Documents and states](../concepts/documents-and-states.md) introduces the idea.

## Declaring a State

```python
from evlet import Child, Currency, Date, Decimal, Model, State, Table, Text, ValidationError, action, state, validate
from evlet.calc import F

class Invoice(Model):
    class Line(Child):
        qty = Decimal(default=1)
        rate = Currency(default=0)
        amount = Currency(compute=F("qty") * F("rate"))
        note = Text(default="", versioned=False)

    lines = Table(Line)
    total = Currency(compute=lines.sum("amount"))
    remarks = Text(default="", versioned=False)
    docstate = State(
        State.Step("draft", "Draft"),
        State.Step("issued", "Issued", color="blue", lock=True, release=True),
        State.Step("paid", "Paid", color="green", lock=True, final=True),
        State.Step("void", "Void", color="rose", lock=True, final=True),
        rules=(
            State.Move("draft", "issued", "Issue", key="issue", when=F("total") > 0, primary=True),
            State.Move("issued", "paid", "Mark paid", key="pay", by=("admin",)),
            State.Move("issued", "void", "Void", key="void", by=("admin",), remark="required"),
        ),
        show="bar",
    )

    @validate
    def has_lines(self):
        if self.docstate != "draft" and not self.lines:
            raise ValidationError({"lines": "Add a line"})

    @state("issued")
    def on_issue(self):
        self.remarks = "Issued"

    @action("Record payment", inputs={"amount": Currency(required=True), "paid_on": Date(required=True)},
            available_when=F("docstate") == "issued")
    def record_payment(self, amount, paid_on):
        self.remarks = f"Paid {amount} on {paid_on}"
```

`State(*steps, rules=(), default=..., show="badge")`:

* The State field is always named `docstate`. Any other name fails when the class is defined
  (`Invoice.status is a State: name the State field docstate (rename it with a migration;
  docs/guides/states-and-moves.md)`), and so does a field named `docstate` that is not a State. Every
  document reads it the same way: `F("docstate")`, `self.docstate`, `Meta.board = "docstate"`,
  `Meta.list_tabs = "docstate"`, `{"docstate": "issued"}` in filters and `docstate` in API records.
  An app that named it otherwise renames it with `RenameField("invoice", "status", "docstate")`
  in an app migration ([Migrations](../reference/migrations.md)); there is no alias.
* Its label is "Status" unless it declares one: `State(..., label="Stage")`.
* It is a `Select` over the step keys. Its schema type is `select`, it is read only in forms,
  and finite expressions read it like any other Select (`F("docstate") == "issued"`).
* `default` is the first step when left out. A new record always starts in it. It cannot be
  final.
* A model has at most one State, and only root documents have one (not `Table` rows).
* It also takes `label`, `help_text`, `tooltip`, `placeholder`, `hidden`, `index`,
  `max_length`, `panel`, `copy` and `column`. It takes no rules of the field kind,
  calculations or validators.
* `show` is how the record page draws it: `"badge"`, `"bar"` or `"none"`
  ([below](#how-a-state-and-a-status-show)).

`State.Step(key, label=None, *, color=None, lock=False, release=False, final=False)`:

* `key` is a lowercase name (`draft`, `in_review`). `label` defaults to the key, humanized.
* `color` is one of `blue`, `green`, `amber`, `rose`, `violet`, `teal` and `slate`. A step
  without one is neutral; the UI never guesses a colour from the name.
* `lock=True` makes the document read only to ordinary writes in this step, except fields
  declared `versioned=False` ([below](#ordinary-writes-and-locks)).
* `release=True` puts the step in the **released set**: entering the set runs `@release`, leaving it
  runs `@release.exit`, and inside it the document's versioned content does not change
  ([Releases and versions](hooks-and-releases.md#releases-and-versions)).
* `final=True` means no rule leaves the step.
* `release=True` and `final=True` imply `lock=True`. Writing `lock=True` with them is allowed;
  `lock=False` with them fails at declaration.

`State.Move(from_, to, label=None, *, key=None, by=None, when=None, remark=None, ask=(), primary=False, reject=False)`:

* Write the states positionally: `State.Move("draft", "issued", "Issue")`. `from_` is one
  state or a tuple of states. `label` defaults to the target, humanized.
* `key` is the rule's stable id, used in the route, the Activity and the schema. It defaults to
  `<from>_to_<to>`, with tuple sources joined by `_` (`draft_issued_to_void`). Two rules with
  the same key fail at declaration; give one its own `key=`.
* `by` names who may use the rule: role names, built-in or custom, and `F("field")` user fields
  that hold a user id or username on the saved record (`by=("manager", F("approver"))`). It
  defaults to `("admin", "editor")`. The caller also needs update permission on the record
  within its row scope. `by=()` makes a rule only the application uses
  ([System moves](#system-moves)).
* `when` is a finite-v1 Boolean expression, the same language as `locked_when`, decided on
  the record as saved, before the move. A guard that is pending (an input is empty) or fails
  blocks the move.
* `remark` is `None` (the move takes no remark), `"optional"`, `"required"`, or
  `State.Remark("optional", label="Why?", required_when=F("total") > 1000)`. `label` is what
  the move dialog asks; `required_when` is a finite Boolean on the saved record that makes an
  optional remark required.
* `ask` adds fields the move dialog asks for to those it asks for anyway
  ([Values a move asks for](#values-a-move-asks-for)).
* `primary=True` marks the main button. Without one, screens use the first allowed rule.
* `levels` makes the rule an approval, and `reject=True` marks a rule back from one
  ([Approvals](#approvals)).

`State.Move`, `State.Step`, `State.Level` and `State.Remark` live on `State`. The old name
`State.Rule` still works and warns ([API stability](../reference/api-stability.md#deprecated-names)). A State's moves are still passed as `rules=(...)`, and messages and the Activity call them rules.

### Approvals

A rule with `levels` moves when its last level that applies is approved. Each level names who
approves, an optional condition and the text the record shows while it waits:

```python
Level = State.Level

State.Move("review", "approved", "Approve", key="approve", remark="optional",
           levels=(Level(by=("manager",), pending="Pending manager approval"),
                   Level(by=("cfo",), when=F("total") >= 10000, pending="Pending CFO approval"),
                   Level(by=("director",), when=F("total") >= 50000, pending="Pending director approval"))),
State.Move("review", "draft", "Reject", key="reject", reject=True, remark="required"),
```

* Levels run top to bottom; only the waiting level's approvers can approve. For a total of
  20,000 this runs manager, then CFO, then the move; the director level is skipped.
* Conditions are decided when the record enters the state and logged with that entry, so a later
  change outside the engine does not add or drop a level.
* Approving a level that is not the last writes an `approved` activity entry (with `rule`, `level`
  and the remark) and changes nothing else; the last one is the `moved` entry, with its `level`.
  Values the move asks for are taken with the last approval only.
* Someone who approved a level cannot approve a later level of the same rule. The record's creator
  cannot approve unless the rule says `self_approve=True`.
* Approvals belong to one stay in the state: leaving it (a reject, a withdraw) clears them, and a
  resubmit starts at level 1. A change to versioned content while the record waits (an edit, an
  action, a restore, a Recompute) clears them too, and the levels are decided again from the new
  values: approvers always approve what the record says now. Changes to `versioned=False` fields
  keep them.
* A `reject=True` rule is offered only to the waiting level's approvers. Any other rule out of
  the state (such as a Withdraw by the submitter) follows its own `by`.
* A rule whose levels all do not apply is an ordinary move for whoever may change the record.
* There is no admin override; declare one as its own rule (for example `Force approve`, by admin,
  with a required remark).
* `_moves` shows, for an approval, `level` (1 for the first), `pending` and `can_approve`; the
  schema's rule lists `levels` (`by`, `pending`, `guarded`) and `self_approve`.
* `GET /api/{model}?awaiting=me` lists the records whose waiting level this user may approve now,
  when the rule's `when` holds and the user may change the record
  ("Awaiting my approval"). It is computed from the rules and the activity, so approvals need the
  activity: `Meta.activity = None` with `levels` is refused.

Eva's write confirmations (Eva asking before it changes a record) are a different feature: an
approval level is part of the record's rules and applies to every caller.

Declaration fails when a rule names an unknown state, leaves a final state, or does not change
the state, and when a hook or `ask` names an unknown state or field.

### System moves

Some state changes are made by the application, never by a person: a background job starts
and finishes a build, or an action on one record closes another. Declare them with `by=()`:

```python
class PriceList(Model):
    docstate = State(
        State.Step("draft"), State.Step("building"), State.Step("ready"), State.Step("failed"),
        rules=(
            State.Move("draft", "building", "Start", key="building", by=()),
            State.Move("building", "ready", "Finish", key="ready", by=()),
            State.Move("building", "failed", "Fail", key="failed", by=()),
            State.Move(("ready", "failed"), "draft", "Reopen", key="draft"),
        ), show="bar")
```

* It is never offered: it is left out of `_moves`, of the schema's `state.rules` and of the
  list's bulk Move, so no button, badge menu or stage bar step offers it.
* Every HTTP caller is refused it with 403 `Start is made by the application only`: a signed
  in person (an admin too), an API key, an AI assistant through MCP, the local connector and
  Eva. A role that cannot read the State gets the usual 409 `This record has no such move now`.
* Trusted Python makes it with `context.move(Model, id, key)`: a job through
  [`job.business(tx)`](jobs.md#a-jobs-business-context), an `@action` handler or a
  hook through `self.context.move(...)` on another record, and `business.context(user)` in a
  script. Only the `by` check is left out. Everything else applies: update permission and row
  scope of the context's user, the guard, the hooks, calculations, validation, a closed period,
  the Activity's `moved` entry and the one transaction.
* Code may give it a remark, `context.move(Delivery, id, "undo", remark="Receipt entered twice")`,
  whether or not the rule declares one; the `moved` entry keeps it as it keeps a person's. A
  rule with `remark="required"` refuses the move without one, as it does for a person.

The [Background Playground](jobs.md#background-playground) declares these rules.

## How a state and a status show

Not every State is a pipeline, and not every status is set by hand. `show` and `Meta.status`
say how the record page and lists draw them.

* `show="badge"` (the default) draws the state as a coloured badge in the record header, with
  the key facts. The moves stay as buttons in the header actions.
* `show="bar"` draws the stage bar under the header, every step in order, for pipelines such
  as draft, submitted, approved.
* `show="none"` draws neither, for an app that places the state itself. The moves stay as
  header buttons.
* Lists and headers read a step's look from the step alone: a final step coloured `rose` reads
  as cancelled (struck-through title), any other final or locked step shows a lock (on its
  coloured pill when the step declares a colour, in grey when it does not), and the default step
  shows as a draft.

Display never implies that a person can change the state:

* Clicking the badge opens a menu of the moves this person may take now, and only those. A
  step of the bar is a button only when this person may move to that state now. Everything else
  is plain text: states only the system reaches, moves for other roles, and moves whose
  condition is not met. The header buttons still list those moves and say why each is blocked.
* "May take now" is `allowed` in `_moves` ([what the caller may do now](actions.md#what-the-caller-may-do-now)), so the server decides it: the rule's `by`,
  update permission and the row scope, the rule's condition, `Meta.api = "read"` and a closed
  period (`Meta.period`).
* The badge's accessible name is `Status: Active` (and `Status: Draft. Change status` while it
  offers moves). The bar is a list named after the model (`Invoice status`); the current step
  has `aria-current="step"`.

After sign-in, Docs, State display (`/docs/states`) shows each of these live: the badge, the stage
bar, `show="none"`, step colours and final steps, the lock banners, the `_version` marker, an
approval waiting at a level, the primary move against the others and a move's dialog. They are
the record page's own pieces on sample schemas, next to the Python that declares them;
`tests/test_docs_state_snippets.py` runs that Python. Records do not draw `_version` or an
approval's `pending` text yet, so those two are drawn as status badges for judging.

### Meta.status

`Meta.status` names a Select or a State to show as the record's status badge. Use it for a
status the system sets, such as an invoice's payment status calculated from what was paid:

```python
class Invoice(Model):
    class Meta:
        status = "payment_status"

    total = Currency(required=True)
    amount_paid = Currency(default="0.00")
    payment_status = Select(["unpaid", "partly_paid", "paid"], label="Payment status",
                            colors={"unpaid": "rose", "partly_paid": "amber", "paid": "green"},
                            compute="'paid' if amount_paid >= total else ('partly_paid' if amount_paid > 0 else 'unpaid')")
```

* The field must be a visible Select or State of a root model; anything else fails at
  registration (`Meta.status names a visible Select or State field of the model`). The schema
  carries `status` (the field name) only for roles that can read the field.
* The badge is never a button. A calculated or read-only Select cannot be edited anywhere. A
  Select people may write still shows as a badge; they change it in the form, not from the badge.
* When `Meta.status` names the model's State, the State's badge shows in the header whatever its
  `show`, with its moves. When it names another field, both badges show, the State's first (if
  its `show` is `"badge"`).
* Lists draw the State's column and the `Meta.status` column as the same badges.
* `Select(..., colors={...})` maps some choices to a badge colour from the same list as steps.
  Unknown choices or colours fail when the field is declared. The schema carries `colors` on the
  field.

## Moves

`POST /api/{model}/{id}/moves/{key}` makes a move by its rule key. The body is a JSON object:
`{}`, or the remark and the values the move asks for. From Python,
`context.move(Invoice, record_id, "void", remark="Entered twice")` does the same.

```
POST /api/invoice/01hc1sd9vc1ye/moves/void   {"remark": "Entered twice"}
```

* It requires `If-Match` with the record's current ETag: 428 without it, 409 when stale.
* The checks run in this order. Update permission and row scope come first, as for any
  update (403 or 404). Then: an unknown key, 404 `Move not found`. A final current state: 409
  `This record is paid, which is final; it has no moves`. A rule that does not start from the
  current state: 409 `This record cannot move from draft to paid`. A caller `by` does not name:
  403 `Your role cannot use Mark paid`. A [system move](#system-moves): 403 `Start is made by
  the application only`. A guard that is not true: 409, for example `Issue is not available:
  the condition for this move is not met`. Then the remark: missing when required, 422
  `{"remark": "Void needs a remark"}`; sent to a rule without one, 422 `{"remark": "Issue takes
  no remark"}`. A remark is trimmed and has at most 1,000 characters.
* A role that cannot read the State field gets 409 `This record has no such move now` for
  every refused move, so it cannot tell which states and rules exist.
* The response is the permission-filtered detail with a new ETag.
* Moves and actions are declared, checked code. They may change a record in a locked state,
  but each field's `locked_when`, `applies_when`, `required_when`, validation and the
  permissions on what is returned still apply.

### Values a move asks for

A move may carry values for the fields its target state brings in. A move *asks* for a root
field when the field's `applies_when` or `required_when` reads the State, is false in a source
state of the rule, and is true (or depends on other values) in the target state, and for every
field the rule lists in `ask`. Only fields the role may write are asked for.

```python
lost_reason = Text(applies_when=F("docstate") == "lost", required_when=F("docstate") == "lost", versioned=False)
# POST /api/deal/01hc1sd9vc1ye/moves/lost  {"lost_reason": "Chose another vendor"}
context.move(Deal, deal_id, "lost", lost_reason="Chose another vendor")
```

* The values are applied with the move and checked by the same rules, validation and
  permissions in its transaction. A required value that is missing fails the move with a field
  error (422) and nothing changes.
* Any other key is refused with `This move does not take this value`: as a field error when the
  role can read the field, and as a form error (`_form`) for an unknown key or a field the role
  cannot read, so the answer never confirms a hidden field.
* The rule is checked first, so values never reveal which rules exist: an unknown key is 404
  with or without values.
* `_moves` and the schema's `state.rules` list the asked fields as `asks`. `_moves` also leaves
  out a field whose `locked_when` holds on the record.

## Ordinary writes and locks

Ordinary writes are HTTP create, update and delete, `Context.create`, `Context.update`,
`Context.delete`, bound records' `save()` and `delete()`, and prompts and services that write through `Context`.

* Create may leave the State out or send its default. Any other value is a field error:
  `A new record starts as draft; use its rules to change it`.
* Update may not set the State: `This changes only through its rules`. Sending the saved
  value back is not a change and is accepted.
* Python code cannot assign the State on a document draft either, inside actions or hooks.
* While the saved state is a `lock=True` step, an ordinary write may not change the record or
  any of its Table rows at any depth. Adding, removing or reordering rows is a change. Each
  changed field gets the error `This record is issued, so it is locked`; a row collection that
  gained, lost or reordered rows gets it under the collection name.
* A field declared `versioned=False` stays editable by ordinary writes, on the record and on its
  rows: it says where the document is in its process, not what it says. Its own `locked_when`
  still applies. Calculated fields cannot be `versioned=False`.
* A Table declared `append_when_released=True` is a log of what follows the release, such as
  the arrivals on a sent stock transfer. Trusted code (an action, a hook, a job, a script through
  `context`) may append rows at its end while the record is locked; the saved rows stay as they
  are, and no request (browser, API, MCP, Eva) may add a row. Its rows are not part of the
  released content, so appending one makes no new version.
* A locked record keeps its saved results. An ordinary write changes only the `versioned=False`
  fields; every calculated value, at every depth, keeps the value it had when the record was
  locked, even if a linked record or today's date changed since. Moves and actions settle
  normally and recalculate, unless the record is in its released set ([releases](hooks-and-releases.md#releases-and-versions)). So that this stays
  consistent, a stored result (at any depth) may not read a `versioned=False` field;
  registration fails with a message naming the field. This covers finite formulas, legacy
  string formulas, reads through virtual results, Query fields and `fetch="customer.name"`
  copies whose Link is `versioned=False`. A virtual result may read such a field.
* Rules and validation on such a write read the saved results too: `required_when`,
  `applies_when`, `locked_when`, `required_if` and validators see the values the record keeps.
  Fetched copies are not refreshed.
* `"_calculation": {"recalculate": true}` on a locked record is refused with 409.
* An ordinary write on a locked record does not recalculate, so it does not need the active
  formula version. A move or action on such a record recalculates, so it answers 409
  `SCHEMA_VERSION_MISMATCH`; send `{"_calculation": {"model_schema_hash": "<active hash>",
  "recalculate": true}}` with the move (or the action) to recalculate with the active formulas.
* A record in its released set keeps its stored calculated values for every writer, moves and
  actions included, even after a linked record or a formula changed. `"recalculate": true` on it
  is refused with 409 `This record is released, so it keeps its saved results. To change its
  totals, move it out of the released set.` Actions, hooks and moves within the set may change
  only `versioned=False` fields ([Releases and versions](hooks-and-releases.md#releases-and-versions)). The values and
  hooks of a move out of the set may not change anything a stored result reads (a source field,
  or the rows of a Table that feeds a stored result); such a change is refused with 409, for
  example `Quantity feeds released totals. To change it, move the record out of the released set
  first.`
* The `Recompute` migration operation keeps the saved results of records in their released set,
  unless an admin migrates with `evlet migrate <instance> --recompute-posted`
  ([Calculations](../concepts/calculations.md)).
* Deleting a record in a locked state is refused with 409, and so is deleting a record that has
  a version: `This record has a release, so it cannot be deleted. Move it to a final state
  instead.`
* Uploading or removing an attachment is an ordinary write: on a locked record it is refused
  with 409. Downloads still work.
* A role that cannot read the State field gets `This record is locked` (and `This record is
  locked and cannot be deleted`) without the state's name.
* Raw database writes (`Session.create` and `Session.update`) may create a record in the default state and may send the saved state back, but
  any other State change raises an error unless it runs inside `tx.maintenance()` for an
  audited repair. Use `context.move()` or a model action instead.

## Rules changed on an instance

States stay as the model declares them; an instance may change a step's label and colour, change
or turn off code rules by key, and add rules between existing steps. Changes are Controls
overrides (`POST /api/_controls/overrides`, audited under "Approval Rules"), kinds:

| Kind | Key | Value |
| --- | --- | --- |
| `state` | `Model.step` | `{"label": "Posted", "color": "green"}` |
| `rule` | `Model.rule_key` of a code rule | any of `label`, `by`, `when`, `remark`, `levels`, `ask`, `primary`, `reject`, `self_approve`; or `{"off": true}` |
| `rule` | a new key | the same, with `from` (a list of steps) and `to` |

* `by` is a list of role names (custom roles included) and `{"field": "approver"}` user fields.
* `when`, a level's `when` and a remark's `required_when` are condition text in the expression
  language (`total >= 10000 and customer_group == "Export"`), parsed and checked against the
  model's fields on save; no Python runs. `levels` is a list of `{"by", "when", "pending"}`.
* A value of `null` resets the item to the code. A code rule cannot be deleted, only turned off,
  because an upgrade would bring it back.
* **Saving is checked** for the whole rule set of the model, with every change of the request: an
  unknown step, a rule out of a final step, an unknown role or field, a level without approver or
  pending text, or a step that is not final and that no rule leaves (where the code had one) is
  refused with 422. A step no rule reaches is reported as a problem.
* **Orphans.** An override whose code rule no longer exists (after an upgrade) is kept, ignored
  and listed in the overrides' `problems`; it does not block other saves.
* The rule set is compiled once per config version (`evlet_config.version`), which every process
  checks once per request, so all processes follow a change from their next request. Every move
  and approval logs the rule key and the rule set version (`rules_version`) it used.
* Changes take effect when saved; the Approval Rule document with its own versions, and the
  Controls page for it, come later.

## Not yet

* Draft previews (`/api/_draft`) do not report the State lock; the save does. A preview of a
  locked or posted record shows the calculated values it keeps, like the save.

