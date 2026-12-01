"""Framework tables whose rows are keyed by a model's storage name, for DeleteModel (evlet/migrations.py).

Each module that owns such a table registers it here with `register(...)` at import time, so deleting a model
clears every one of them and a new framework table cannot be forgotten (tests/guards/test_model_keyed.py).
`evlet/__init__.py` sets `LOAD` to import the owners that load lazily, before DeleteModel reads `ENTRIES`.
"""

from dataclasses import dataclass

from . import qb


@dataclass(frozen=True)
class Entry:
    """One framework table holding rows keyed by a model name.

    `store` is the SQLite file it lives in ('main', 'sessions', 'logs' or 'eva'). By default the rows whose `column`
    names a deleted model are deleted. `clear` names columns set to NULL instead, keeping the row (a chat or a log
    line outlives the model it mentioned). `append_only` is the message of the table's append-only triggers, lifted
    for the delete and put back. `remove(connection, names, labels)` replaces the plain delete for a table whose
    keys are built from the name (Controls overrides, preferences); `labels` are the deleted models' class names."""
    table: str
    column: str
    store: str = 'main'
    clear: tuple = ()
    append_only: str = None
    remove: object = None

    def apply(self, connection, names, labels):
        """Clear the rows of the deleted models (`names`, storage names) from this table, when it exists."""
        if not connection.table_exists(self.table):
            return
        if self.remove is not None:
            self.remove(connection, names, labels)
            return
        match = qb.in_(self.column, sorted(names))
        if self.clear:
            connection.run(qb.update(self.table, **{column: None for column in self.clear}).where(match))
            return
        if self.append_only is not None:
            connection.drop_append_only(self.table)
        connection.run(qb.delete(self.table).where(match))
        if self.append_only is not None:
            connection.make_append_only(self.table, self.append_only)


ENTRIES = []
# Set by evlet/__init__.py: imports the registering modules that load on first use (Controls, Eva, mailboxes, ...).
LOAD = None


def register(table, column, *, store='main', clear=(), append_only=None, remove=None):
    """Record that `table`.`column` holds model storage names. Idempotent per (table, column)."""
    entry = Entry(table, column, store, tuple(clear), append_only, remove)
    if all((item.table, item.column) != (table, column) for item in ENTRIES):
        ENTRIES.append(entry)
    return entry


def entries():
    """Every registered entry, after loading the lazily imported owners."""
    if LOAD is not None:
        LOAD()
    return tuple(ENTRIES)
