# Hooks and releases

Hooks are model methods Evlet calls when a document is saved, enters or leaves a state, or
enters or leaves its released set. A release keeps a version of the document.

## Hooks

Five decorators run code on a document. Hooks of one kind run in class order; a subclass
replaces a base's hook by defining a method of the same name. Each is a method that takes only
`self`.

| Hook | Runs | `self` |
| --- | --- | --- |
| `@validate` | every save (create, update, move), once per save, before `@release`, and every draft preview, on documents, `Table` rows and forms (Prompt, Report filters) | read only; assigning raises |
| `@state("a", "b")` | when a move enters one of the states | the draft; `self.context.session` is open |
| `@state.exit("a")` | when a move leaves one of the states | the draft; `self.context.session` is open |
| `@release` | on every move into the released set: from a step that is not `release=True` to one that is ([Releases](#releases-and-versions)) | the draft, with `self.release.number` and `self.release.previous`; the session is open |
| `@release.exit` | on every move out of the released set: from a `release=True` step to one that is not | the draft; the session is open |

* Inside a hook, `self.is_new` is true on create, and `self.before` is the document as last
  saved, read only (`None` on create). `self.context` is the operation's context.
* `@validate` checks; it does not change values. Raise `ValidationError({"field": "message"})`;
  a plain `ValueError` becomes a `_form` error. A row's errors are keyed under its row. It runs
  last in the settle, after calculations, so it sees the final values. It runs once per save,
  before `@release`, so a check that reads what `@release` posts (an invoice's outstanding before a
  payment settles it) sees the state before the posting. A record built outside
  the document pipeline (a `Session` write) runs its `@validate` checks too.
* `@validate` has no `self.context.session`, so a check moved back from the ledger (or from `@release`)
  into `@validate` reads stored values: what is already saved, never the rows this save is about to post.
* `@state` and `@state.exit` are trusted code, like an action: they change the record through
  `self` and may write other rows through `self.context.session`
  ([Model actions](actions.md#the-transaction-session-in-hooks-and-actions)). A `ValidationError` or `ValueError`
  refuses the move with 422 and rolls everything back. A new record starting in the default
  state runs no `@state` hook.
* `@release` and `@release.exit` are the posting hooks, like `on_submit` and `on_cancel`: post
  ledger, stock or other documents in `@release` through `self.context.session`, and reverse them in
  `@release.exit`. A model that declares `@release` without `@release.exit` fails when the class is
  created, unless no rule leaves the released set. `@state` and `@state.exit` need no pair.
  This is how a document posts:

  ```python
  class Booking(Model):  # an ordinary model; people only read it
      class Meta:
          api = "read"
      amount = Currency(required=True)
      source = AnyLink(index=True)
      reversal = Boolean(default=False)

  class Deal(Model):
      ...
      @release
      def book(self):
          self.context.session.create(Booking, amount=self.total, source=("deal", self.id))

      @release.exit
      def unbook(self):
          self.context.session.create(Booking, amount=-self.total, source=("deal", self.id), reversal=True)
  ```

  A posted row is validated like any `Session` write and refused in a closed period of its own
  model (the error is keyed by its period field). Use `Meta.api = "read"` or `Meta.ledger = True`
  for posting tables, and `AnyLink(index=True)` where you look rows up by source.
* A model that still declares `before_close`, `changed`, `check_lifecycle` or an undecorated
  `validate()`, or sets `confirmable` or `track_changes`, fails when the class is created with a
  message pointing here.

The steps a State declares `release=True` are its **released set**. A move whose source and
target are both in it is a **move within the release** (an invoice going unpaid, overdue, paid);
a move from a step in it to a step outside it is a **release exit** (reopen, cancel).

The order of a move:

1. The rule is checked on the saved record (below).
2. On a release exit, the latest release is kept as a snapshot if it has none yet.
3. `@state.exit(old)` hooks run.
4. On a release exit, `@release.exit` hooks run.
5. The state changes.
6. `@state(new)` hooks run.
7. The document settles: calculations, then `@validate`. A move within the release keeps its
   saved results instead, and is refused if it changed versioned content
   ([Moves within the release](#moves-within-the-release)).
8. Document numbers due in the new state are assigned.
9. On entering the released set: `@release` runs, then calculations and field checks again
    (required, locks, Links, `min_rows`; not `@validate`, which already passed). A
    new version is stored when the versioned content changed since the last one.
10. A closed period is checked, unless the move stays within the release.
11. The record is written, and the Activity gets its `moved`
    entry with the rule key and the remark; a move that made a new version names it in
    `data.release`.

`@state` and `@state.exit` run on every move, moves within the release included; `@release`
runs only on an entry into the released set and `@release.exit` only on a release exit.

Everything commits in one transaction. A failure anywhere rolls all of it back, and no
Sequence number is used up.

| Removed | Use |
| --- | --- |
| `Move(..., run="m")` | `@state("to")` on `m` |
| `before_close(self, to)` | `@state.exit(...)` or `@validate` |
| `changed(self, change)` | `@state(...)`, or a job queued from a hook |
| `Model.validate()` | `@validate` |
| `check_lifecycle`, `@validate.confirm/.cancel` | `@validate` reading `self.docstate` and `self.before` |
| `@action.confirm/.cancel` | `@state("confirmed")`, `@state.exit("confirmed")` |

## Releases and versions

A version is a numbered state of a document's content: v0, v1, v2. Versions come only from moves by
rules: every move into the released set may record one. There is no manual Release. A version
changes no number of the document and is never edited or deleted.

* **`@release` runs on every entry.** Every move from a step outside the released set into it runs
  `@release`, whether or not the content changed since the last version, so an unchanged reopen and
  re-issue posts again what its `@release.exit` reversed.
* **Nothing changed, no new version.** A version stores a SHA-256 hash of the document's versioned
  content: every stored field and row except the State, `versioned=False` fields and
  `tracking="exclude"` fields. Entering the set again with the same content records no new version;
  `@release` still runs, with the same number again.
* **Inside the released set the content stays.** A move within the released set, an action or a
  hook there may change only `versioned=False` fields; any other change is refused with 409, for
  example `due_date is part of the issued document; reopen it to change it`. Ordinary writes are
  refused by the step's lock, and Restore needs an unlocked step. So what `@release` posted always
  matches the document.
* **Lazy snapshots.** A version keeps its number, state, hash, actor, time, approvals and remark,
  not a copy of the document: while nothing changes, the record is the version. The copy (a
  snapshot) is saved once, in the same transaction, just before the record first diverges: when
  a rule leaves the released set, and before a Recompute migration changes the stored values of a
  released record. A record released and never reopened has no snapshot.
* **Drift.** On taking a snapshot, its hash is compared with the version's. A mismatch means the
  row changed outside the engine; the snapshot is kept, marked `drifted`, logged, and its
  `snapshot` activity entry says so.
* `@release` gets `self.release.number` and `self.release.previous` (the previous version's
  content, or `None` for v0). It posts what the document releases and may set `versioned=False`
  fields, such as a posting reference.
* A document with a version cannot be deleted; move it to a final state such as void.
* The detail carries `_version: {"number": 2, "released": false, "state": "issued"}`. `number`
  is `null` before v0. `released` is false once the activity has an entry that changed versioned
  content since v2: every such entry carries `base` 2 ("changes after v2"), so this is one indexed
  read, and the content is hashed only to release, snapshot and check for drift.
* `GET /api/{model}/{id}/versions` lists the versions, newest first; `.../versions/{n}` returns
  one version's document, and `.../versions/{a}/diff/{b}` (or `/diff/current`) compares two.
  Today's field, Link and row permissions apply to old versions too. An API key needs the
  `versions` extra.
* Versions live in `evlet_releases`, append only. Framework step `0011_state_manager` turns
  confirmable revisions into releases with their snapshots and gives every record already in a
  release step a v0 release.

### Restore

`POST /api/{model}/{id}/restore` with `{"version": 1, "remark": "..."}` (If-Match;
`context.restore(model, id, version=1, remark=...)`) writes version 1's content onto the
document as a new change, then recalculates, so values read from linked records stay current. It
moves forward: nothing in the history or the releases changes, the activity gets a `restored`
entry (`data.number`, the remark), and the next release takes the next number.

* It needs the `restore` permission (admin by default) and a remark, and the record must be in an
  unlocked step; otherwise it answers 409 "Move back to an editable state first".
* It is refused while another record links to this one (a Link or an AnyLink, from it or its
  rows), naming them.
* Table rows come back as the version had them: rows deleted since are created again under their
  original ids (with the row model's create permission, the fields the role may write and readable
  Links, as any create), and rows added since are removed.
* `versioned=False` fields keep their current values. A field the model no longer has is dropped,
  and one added since takes its default. A unique value another record took since keeps the
  current value. The detail's `_restore` lists them: `{"version", "dropped", "kept"}`.
* Sequence numbers, the name and calculated values are not restored; calculations run again.
* Attachments are not versioned.

### Moves within the release

A move within the release changes the process, not the document:

* It runs neither `@release` nor `@release.exit`, records no version and takes no snapshot.
  `@state` and `@state.exit` run as on every move.
* Its values and hooks may change only `versioned=False` fields; a change to versioned content is
  refused with 409 naming the field. Reopen the document to change what it says.
* It keeps the saved results: nothing recalculates and the formula version is not checked,
  exactly as an ordinary write on a locked record. `"_calculation": {"recalculate": true}` sent
  with it is refused with 409.
* A closed period does not refuse it: a closed period protects content, not process. Every other
  write to a record in a closed period is refused as before.

Versioned content is what a version hashes: every stored field and row except the State,
`versioned=False` fields and `tracking="exclude"` fields.

