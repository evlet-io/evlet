# Model actions

```python
@action("Record payment", inputs={"amount": Currency(required=True)}, available_when=F("docstate") == "issued")
def record_payment(self, amount): ...
```

* `@action`, `@action("Label")` and `@action(label=..., roles=..., inputs=...,
  available_when=...)` are all accepted. Roles default to admin and editor.
* One rule decides how inputs are read. With `inputs`, each input is a Field instance
  (no calculations, rules or fetches). The values are cleaned by their fields and passed as
  keyword arguments; missing required inputs, wrong types, failed bounds and unknown names
  are field errors (422), reported before the method runs. A Link or AnyLink input must
  name a record the caller can read. The method must take exactly those names, and `name`,
  `model`, `record_id` and `self` are reserved because `context.action()` uses them. Each
  input field is copied, so one Field instance may be shared. Without
  `inputs`, the method's annotated scalar parameters (`str`, `int`, `bool`, `float`, `RecordId`) are its
  inputs, as before.
* An input declared `read_only=True` is supplied by the server from its field default.
  Callers must omit it: even an unchanged value or `null` is refused with a field error
  (422) before the action runs. The browser displays it read only and omits it from the
  request. Trusted Python application code may supply it through `context.action()`.
* `available_when` is a [condition](../reference/conditions.md) decided on the saved record before
  the inputs are read. When it is not true the server answers 409, for example
  `Record payment is not available: the condition for this action is not met`. 409 is used
  because the record's current state, not the caller's role, is what blocks it; a role the
  action does not list still gets 403.
* An action may queue a background job with `self.context.enqueue(task, payload)` and return
  its receipt. The job is queued only if the action commits and runs right after it; the detail
  carries it as `_job` (`{"id", "state"}`)
  ([Queue a job from an action](jobs.md#queue-a-job-from-an-action)).
* `POST /api/{model}/{id}/actions/{name}` takes the inputs as its JSON body and requires
  `If-Match`. `context.action(Model, id, "name", **inputs)` does the same from Python.
* An action changes Table rows through the draft: `self.lines[0].qty = 3` edits a row, and
  assigning a list replaces the rows, so `self.lines = [*self.lines, {"qty": "1", "rate": "2"}]`
  adds one. Rows already in the list keep their IDs; a dict is a new row, cleaned and
  calculated like submitted rows; rows left out are deleted.
* An action may return a `Prompt` (the form it opens) or an `Outcome`. The answer carries it as
  `_outcome`; an action that returns a prompt writes nothing, and the prompt's `submit()` writes. In Python,
  `context.get(...)` returns a bound record whose actions and rules are methods. See [Prompts and bound records](prompts.md).
* A hook or action that raises something other than a validation error rolls everything back
  and answers 500 `Internal server error`, without its message.

## An example

```python
from evlet import Model, ValidationError, action

class Project(Model):
    ...
    @action("Start project")
    def start(self):
        if self.status != "planned":
            raise ValidationError({"_form": "Only a planned project can be started"})
        self.status = "active"
```

`POST /api/project/{id}/actions/start` runs it, with `If-Match`. Roles default to Admin
and Editor; the caller also needs update access to the record within its row scope. The
method changes the record through `self` and may write other rows through
`self.context.session`; all of it commits together or rolls back. The response is a fresh,
permission-filtered detail. Actions are trusted application code: they must implement the
business rules and any additional permissions for other records they touch, and must not call
external services inside the transaction (queue a job with `self.context.enqueue(...)`).

Model actions may also take validated `inputs`
and declare `available_when`. A `State` field with steps and rules changes a
document's state through `POST /api/{model}/{id}/moves/{key}` and can lock it against
ordinary writes. See [States and moves](states-and-moves.md). The record page shows the
State as a header badge by default; declare `show="bar"` on a pipeline (draft, submitted,
approved) for the stage bar, or `show="none"`. `Meta.status = "<field>"` shows a Select the
system sets, such as a calculated payment status, as a badge that is never edited from the
header ([How a state and a status show](states-and-moves.md#how-a-state-and-a-status-show)). The list offers a
board, one column per state, only when `Meta.board` names the State field, such as
`board = "docstate"` (a State field is always named `docstate`); any other field fails registration. A move only the application makes,
such as one a background job takes, is declared `State.Move(..., by=())`: it has no roles, no
caller can make it, and trusted Python makes it with `context.move()`
([System moves](states-and-moves.md#system-moves)). A job gets that context with
`job.business(tx, ...)`, and an action queues a job with `self.context.enqueue(...)`
([A job's business context](jobs.md#a-jobs-business-context)).

The Playground's invoice shows this: `payment_status` is calculated from `amount_paid` against
`total` (Unpaid, Partly paid, Paid), named by `Meta.status` and coloured by `colors`. Nobody
writes it; migration `0012_invoice_payment_status` adds both columns and calculates it for
existing invoices.

The Playground's Start action moves a planned Project to active. Complete requires
an active Project with at least one task and every task done, then writes status
`done` and progress `100` together. Status is read-only in ordinary HTTP writes.
This is a project workflow, not accounting posting. Completion checks the task
snapshot in that transaction; it does not freeze later Project or task edits.

## The transaction session in hooks and actions

A `@state` or `@state.exit` hook and an `@action` handler change the record through `self`.
When they must also write other rows in the same transaction, such as ledger rows, they use
`self.context.session`. It is the transaction session (`evlet.Session`, the `tx` of
`database.transaction()`) of the move or action itself, with `tx.lock`, `tx.insert_many`,
`tx.reserve_ids`, `tx.aggregate`, `tx.create` and the rest ([Write to a ledger](ledger.md)).

```python
class Transfer(Model):
    item = Text(required=True)
    origin = Text(default="store")
    destination = Text(default="site")
    quantity = Integer(default=1)
    number = Sequence("TR{n:04}", assign_on="sent")
    docstate = State(State.Step("draft"), State.Step("sent", lock=True),
                     rules=(State.Move("draft", "sent", "Send", key="send"),))

    @state("sent")
    def post_movements(self):
        tx = self.context.session
        tx.lock(("place", self.item, self.origin))
        held = tx.aggregate(Movement, measures={"quantity": Sum("quantity")},
                            filters={"item": self.item, "place": self.origin})
        if ((held[0]["quantity"] if held else None) or 0) < self.quantity:
            raise ValidationError({"quantity": "Not enough on hand"})
        tx.insert_many(Movement, [
            {"transfer": self.id, "item": self.item, "place": self.origin, "quantity": -self.quantity},
            {"transfer": self.id, "item": self.item, "place": self.destination, "quantity": self.quantity},
        ])
```

* **One transaction.** The State change, the hooks or action, the Sequence number, the record's
  own changes and every row written through the session commit together. A failure anywhere
  rolls all of it back, and no Sequence number is used up. This holds when trusted code catches
  the failure of `context.move()` or `context.action()` and its own transaction carries on.
* **Trusted code.** Writes through the session bypass row and field permissions and Controls,
  like any Python session ([AGENTS.md](../../AGENTS.md): Python sessions and action handlers are
  trusted code). The checks that decide whether the move or action may run at all are
  unchanged: update permission and row scope, the rule's `by` or the action's roles, guards and
  `If-Match`.
* **Only while the method runs.** The session is open only on the context the hook or action
  handler gets as `self.context`, and only until it returns. A context kept past that refuses
  it, and so do the rows' own `context` and `context.read_context()`.
* **Nowhere else.** Every other context refuses it with `AccessError` (403):
  `business.context()`, business services (`@api`), reports, cron functions, `@validate`, and
  everything Eva, assistants, tools, MCP and the connector reach. Those callers may still run
  an action or move they are allowed to: the app's own hook then gets the session, never the
  caller.
* Change the record being moved through `self`, not through the session. The session cannot
  change the State either, outside `tx.maintenance()` for audited repairs.
* `derive()` gets the session read only, for lookups
  ([Derived values](derived-values.md)).
* A session write to another record whose model declares `derive()`, or to one of its rows,
  settles that record too, so its derived values are stored with it.

## What the caller may do now

Detail responses of a model with a State, or with an action that declares `available_when`,
include keys that are not part of the ETag:

```json
{
  "_locked": false,
  "_moves": [
    {"key": "issue", "to": "issued", "label": "Issue", "allowed": false, "primary": true,
     "reason": "The condition for this move needs values that are not filled in yet"},
    {"key": "void", "to": "void", "label": "Void", "allowed": false, "reason": "Your role cannot use this move",
     "remark": {"mode": "required", "label": null, "required": true}}
  ],
  "_actions": [
    {"name": "record_payment", "label": "Record payment", "allowed": false,
     "reason": "The condition for this action is not met"}
  ]
}
```

* `_moves` lists every rule out of the current state, except system moves, for every role that
  can read the State, with the reason it is blocked: the rule's `by` (`Your role cannot use
  this move`), missing update access (`You cannot change this record`, also on a
  `Meta.api = "read"` model), a record dated in a closed period (`This record is in a closed
  period`), or the guard (not met, waiting for values, could not be checked). Of several rules
  to one state, the first this person may use now is listed.
* `primary` marks a rule declared `primary=True`; `asks` and `remark` appear when they apply,
  `remark.required` decided on this record.
* `_actions` lists the model actions this role may run.
* When a guard reads a value the role cannot read, the reason is always
  `This move is not available now` (or `action`), so it does not tell whether a hidden
  value is empty.
* A role that cannot read the State field gets no `_moves`, no `_locked` and no `state`
  schema. It still gets `_actions`, because actions are not part of the State.

## Schema metadata

`/api/schema` model entries carry, for roles that can read the State:

```json
"state": {"field": "docstate", "default": "draft", "show": "bar",
          "steps": [{"key": "draft", "label": "Draft", "color": null, "lock": false, "release": false, "final": false}],
          "rules": [{"key": "void", "from": ["issued"], "to": "void", "label": "Void", "by": ["admin"],
                     "guarded": false, "when": null, "primary": false, "reject": false,
                     "remark": {"mode": "required", "label": null}}]}
```

* System moves are left out. `by` lists role names. `when` is the serialized
  expression when the role can read every value it reads, otherwise `null`. `asks` appears when
  the rule asks for fields.
* Each model action has `roles`, `inputs` (field schemas, as in `fields`), `available_when`
  (the same readability rule), `guarded`, and `arguments` in the scalar form the current form
  renders.
* Field entries carry `versioned: false` where declared, and the State field has `state: true`.

