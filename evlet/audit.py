"""Record times: evlet_created_at/by and evlet_modified_at/by on every model table.

Times are UTC text, users are ids (NULL for the engine). See docs/reference/models.md#record-times.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import itertools

from .identity import EPOCH_MS, RANDOM_BITS
from . import qb

COLUMNS = ('evlet_created_at', 'evlet_created_by', 'evlet_modified_at', 'evlet_modified_by')
MODIFIED = COLUMNS[2:]
# Activity kinds that change the record itself; notes, messages and files do not.
CHANGES = ('created', 'changed', 'moved', 'voided', 'revised', 'unposted', 'reposted', 'number', 'recomputed')
ENGINE = 'engine'


_clock = None


def now():
    moment = datetime.now(timezone.utc) if _clock is None else next(_clock)
    return moment.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


@contextmanager
def fixed_times(start=datetime(2026, 11, 4, 6, 0, tzinfo=timezone.utc), step=timedelta(minutes=1)):
    """Stamp writes from a fixed clock (start, plus step per stamp). Process-wide; tests and fixtures only."""
    global _clock
    previous, _clock = _clock, (start + step * index for index in itertools.count())
    try:
        yield
    finally:
        _clock = previous


def actor_id(user):
    """The user id a write is recorded under, or None for the engine."""
    value = getattr(user, 'id', None)
    return int(value) if type(value) is int and value > 0 else None


def created(actor):
    """Column names and values of a new row."""
    at = now()
    return list(COLUMNS), [at, actor, at, actor]


def modified(actor):
    return list(MODIFIED), [now(), actor]


def touch(connection, table, record_id, actor):
    """Mark a record changed by a write that sets its columns directly."""
    connection.run(qb.update(table, evlet_modified_at=now(), evlet_modified_by=actor).where(id=record_id))


def id_time(record_id):
    """The creation time an id carries, or None for an id made before time-ordered ids."""
    millis = int(record_id) >> RANDOM_BITS
    if millis <= 0:
        return None
    return datetime.fromtimestamp((EPOCH_MS + millis) / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def columns():
    """The four columns, as adapter Columns for CREATE TABLE and ADD COLUMN: times as text, users as integers."""
    from .adapter import Column
    return [Column(name, 'TEXT' if name.endswith('_at') else 'INTEGER') for name in COLUMNS]


def add_columns(connection, table):
    """Give an existing table the four columns and fill them, once. Idempotent; returns whether it added them."""
    present = set(connection.columns(table))
    if set(COLUMNS) <= present:
        return False
    for column in columns():
        if column.name not in present:
            connection.add_column(table, column)
    backfill(connection, table)
    return True


def backfill(connection, table):
    """Fill missing times from the record's Activity, else from the time in its id. Old ids stay empty."""
    found = {}
    # Step 0004 runs before 0016_activity renames evlet_journal.
    stored = next((name for name in ('evlet_journal', 'evlet_activity') if connection.table_exists(name)), None)
    if stored is not None:
        entries = qb.select(stored, 'record_id', 'actor', 'at').where(qb.in_('kind', CHANGES), model=table).order_by('id')
        for row in connection.run(entries):
            actor = None if row[1] == ENGINE else int(row[1])
            first = found.get(row[0])
            found[row[0]] = (first[0], first[1], row[2], actor) if first else (row[2], actor, row[2], actor)
    last = 0
    while True:
        ids = [row[0] for row in connection.run(
            qb.select(table, 'id').where(qb.is_null('evlet_created_at'), qb.gt('id', last)).order_by('id').limit(500))]
        if not ids:
            return
        last = ids[-1]
        updates = []
        for record_id in ids:
            values = found.get(record_id)
            if values is None:
                at = id_time(record_id)
                values = None if at is None else (at, None, at, None)
            if values is not None:
                updates.append((*values, record_id))
        for created_at, created_by, modified_at, modified_by, record_id in updates:
            connection.run(qb.update(table, evlet_created_at=created_at, evlet_created_by=created_by, evlet_modified_at=modified_at,
                                     evlet_modified_by=modified_by).where(id=record_id))


def detail(business, tx, user, record):
    """`_audit` of a record detail. Only desk roles see who ({"id", "name"}); portal roles get times only."""
    stored = getattr(record, '_audit', None)
    if stored is None:
        return None
    created_at, created_by, modified_at, modified_by = stored
    result = {'created_at': created_at, 'created_by': None, 'modified_at': modified_at, 'modified_by': None}
    role = business.controls.roles.get(user.role) or {} if getattr(business, 'controls', None) is not None else {}
    if role.get('realm', 'desk') != 'desk' or created_by is None and modified_by is None:
        return result
    # Names are cached per transaction; a write reads its detail more than once.
    names = tx.__dict__.setdefault('_audit_names', {})
    ids = sorted({value for value in (created_by, modified_by) if value is not None} - names.keys())
    if ids:
        people = (qb.select(qb.table('evlet_users', 'u'), 'u.id', qb.coalesce(qb.nullif('p.short_name', ''), qb.nullif('p.full_name', '')),
                            'u.username')
                  .join(qb.table('evlet_user_profile', 'p'), qb.eq('p.user_id', qb.col('u.id')), left=True)
                  .where(qb.in_('u.id', ids)))
        names.update({row[0]: row[1] or row[2] for row in tx.connection.run(people)})
    for key, value in (('created_by', created_by), ('modified_by', modified_by)):
        if value in names:
            result[key] = {'id': value, 'name': names[value]}
    return result
