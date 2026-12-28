"""The operation log: one append-only row when a lifecycle operation starts and one when it ends.

A Log lives in the credentials-and-log database of a level that operates the level below it
(docs/concepts/levels.md): project.db of a project endpoint, or agent.sqlite3 of the server agent.
The module functions that take a project root are the project's log. Only a project with an endpoint has
project.db (.evlet/project.sqlite3, docs/operations/project-endpoint.md); without it nothing is written.
"""

from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
import functools
import inspect
import json
from pathlib import Path
import sys

from .. import qb
from ..fields import Integer, Text
from ..models import Model, Registry
from ..permissions import Rule

DATABASE = Path('.evlet/project.sqlite3')
ORIGINS = ('cli', 'portal', 'mcp', 'cloud')
# Arguments that are callables or test doubles, never written to the log.
UNLOGGED = frozenset(('root', 'confirm', 'ask', 'out', 'run', 'which', 'fetch', 'sleep', 'clock', 'unit_dir', 'capture'))
OUTPUT_LIMIT = 400_000


class Operation(Model):
    """One row when an operation starts (result 'started', ends 0) and one when it ends (ends: the start row's id)."""
    kind = Text(max_length=64, required=True)
    instance = Text(max_length=48, default='')
    arguments = Text(max_length=20_000, default='{}')
    origin = Text(max_length=16, required=True)
    result = Text(max_length=16, required=True)
    started = Text(max_length=32, required=True)
    finished = Text(max_length=32, default='')
    output = Text(max_length=OUTPUT_LIMIT + 100, default='')
    lock_before = Text(max_length=20_000, default='')  # apps.lock before the operation
    error = Text(max_length=4_000, default='')
    ends = Integer(default=0)

    class Meta:
        ledger = True
        append_only = True
        indexes = [('ends',)]


class Project(Model):
    """The permission every project service names: the owner (admin role) reads it.

    It holds no rows; ledger models have no public surface, so services cannot name the log itself."""
    permissions = {'admin': Rule(('read',))}

    class Meta:
        api = 'read'


def registry():
    return Registry(Operation, Project)


def database_path(root):
    return Path(root) / DATABASE


def exists(root):
    path = database_path(root)
    return path.is_file() and not path.is_symlink()


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _text(value, limit):
    value = '' if value is None else value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return value if len(value) <= limit else value[:limit - 40] + f'\n[cut: {len(value) - limit + 40} more characters]'


class Log:
    """The operation log in one database file. registry makes the file's models; it must hold Operation.

    subject is what the log's `instance` column names at this level: an instance for a project, a project for the agent."""

    def __init__(self, path, registry_factory=None):
        self.path = Path(path)
        self.registry_factory = registry_factory or registry

    def exists(self):
        return self.path.is_file() and not self.path.is_symlink()

    def _insert(self, row, tx=None):
        if tx is not None:
            return tx.insert_many(Operation, [row])[0]
        from ..database import Database
        database = Database(self.path, self.registry_factory())
        try:
            with database.transaction() as tx:
                return tx.insert_many(Operation, [row])[0]
        finally:
            database.close()

    def begin(self, kind, subject, arguments, origin, started, tx=None):
        """Append an operation's start row and return its id. tx: the caller's open transaction on the file, if any."""
        if origin not in ORIGINS:
            raise ValueError('origin is ' + ', '.join(ORIGINS[:-1]) + ' or ' + ORIGINS[-1])
        return self._insert({'kind': kind, 'instance': subject or '', 'arguments': _text(arguments, 20_000), 'origin': origin,
                             'result': 'started', 'started': started}, tx)

    def end(self, start, *, kind, subject, origin, started, ok, output=(), before=None, error='', tx=None):
        """Append the end row of the operation whose start row is start."""
        return self._insert({'kind': kind, 'instance': subject or '', 'origin': origin, 'result': 'ok' if ok else 'failed',
                             'started': started, 'finished': now(), 'output': _text('\n'.join(output), OUTPUT_LIMIT),
                             'lock_before': _text(before, 20_000), 'error': _text(error, 4_000), 'ends': start}, tx)

    def operations(self, *, limit=50, before=0):
        """The newest operations first, each start row merged with its end row.

        One with no end row reads 'started': still running, or interrupted."""
        from ..writes import read_file
        if not self.exists():
            return []
        with closing(read_file(self.path)) as connection:
            query = qb.select('operation', *COLUMNS).where(qb.eq('ends', 0))
            if before:
                query = query.where(qb.lt('id', before))
            starts = [dict(row) for row in connection.run(query.order_by(qb.desc('id')).limit(limit)).all()]
            ids = [row['id'] for row in starts]
            ends = {row['ends']: dict(row) for row in connection.run(qb.select('operation', *COLUMNS).where(qb.in_('ends', ids))).all()} if ids else {}
        return [merged(row, ends.get(row['id'])) for row in starts]

    def operation(self, start):
        """One operation by the id of its start row, or None."""
        from ..writes import read_file
        if not self.exists():
            return None
        with closing(read_file(self.path)) as connection:
            row = connection.run(qb.select('operation', *COLUMNS).where(qb.eq('id', start), qb.eq('ends', 0))).one()
            if row is None:
                return None
            finish = connection.run(qb.select('operation', *COLUMNS).where(qb.eq('ends', start))).one()
        return merged(dict(row), dict(finish) if finish else None)


def project_log(root):
    """The operation log of the project at root (project.db)."""
    return Log(database_path(root))


def begin(root, kind, instance, arguments, origin, started, tx=None):
    """Append an operation's start row to the project's log and return its id."""
    return project_log(root).begin(kind, instance, arguments, origin, started, tx)


def end(root, start, *, kind, instance, origin, started, ok, output=(), before=None, error='', tx=None):
    """Append the end row of the operation whose start row is start."""
    return project_log(root).end(start, kind=kind, subject=instance, origin=origin, started=started, ok=ok, output=output,
                                 before=before, error=error, tx=tx)


COLUMNS = ('id', 'kind', 'instance', 'arguments', 'origin', 'result', 'started', 'finished', 'output', 'lock_before', 'error', 'ends')


def operations(root, *, limit=50, before=0):
    """The project's newest operations first (Log.operations)."""
    return project_log(root).operations(limit=limit, before=before)


def operation(root, start):
    """One of the project's operations by the id of its start row, or None."""
    return project_log(root).operation(start)


def merged(start, finish):
    result = {'id': start['id'], 'kind': start['kind'], 'instance': start['instance'], 'origin': start['origin'],
              'arguments': json.loads(start['arguments'] or '{}'), 'started': start['started'],
              'result': 'started', 'finished': None, 'output': [], 'before': None, 'error': ''}
    if finish:
        result.update(result=finish['result'], finished=finish['finished'], output=finish['output'].split('\n') if finish['output'] else [],
                      before=json.loads(finish['lock_before']) if finish['lock_before'] else None, error=finish['error'])
    return result


@dataclass
class Running:
    """The operation this thread runs, set by whoever logged its start (the endpoint, or @logged for the CLI).

    Passed as `out` to the functions it runs; lifecycle functions called inside it do not log again."""
    origin: str = 'cli'
    id: int | None = None
    lines: list = field(default_factory=list)
    sink: object = None

    def __call__(self, line):
        self.lines.append(str(line))
        if self.sink is not None:
            self.sink(str(line))


CURRENT = ContextVar('evlet_operation', default=None)


def logged(kind, *, instance='instance'):
    """Log each call of a lifecycle function of evlet/cli/core.py when the project has an endpoint.

    instance names the argument holding the instance (None: the whole project). The function's out lines become
    the operation's output, and its Outcome.before the before state."""
    def decorate(function):
        signature = inspect.signature(function)

        @functools.wraps(function)
        def call(*args, **kwargs):
            values = signature.bind(*args, **kwargs).arguments
            if CURRENT.get() is not None:
                # Already inside an operation (app_update runs migrate): it logs once, its lines arrive through out.
                return function(*args, **kwargs)
            root = values['root']
            if not exists(root):
                return function(*args, **kwargs)
            arguments = {key: value for key, value in values.items() if key not in UNLOGGED}
            name = values.get(instance) if instance else ''
            running, started = Running(origin='cli'), now()
            try:
                running.id = begin(root, kind, name, arguments, 'cli', started)
            except Exception as exc:  # The log must never stop a lifecycle command.
                print(f'Note: the operation log in {database_path(root)} could not be written: {exc}', file=sys.stderr)
                return function(*args, **kwargs)
            token = CURRENT.set(running)
            try:
                running.sink = values.get('out')
                outcome = function(*args, **{**kwargs, 'out': running})
            except BaseException as exc:
                _end(root, running, kind, name, started, False, None, str(exc) or type(exc).__name__)
                raise
            finally:
                CURRENT.reset(token)
            _end(root, running, kind, name, started, outcome.ok, outcome.before, '')
            return outcome
        call.__logged__ = kind
        return call
    return decorate


def _end(root, running, kind, instance, started, ok, before, error):
    try:
        end(root, running.id, kind=kind, instance=instance, origin=running.origin, started=started, ok=ok,
            output=running.lines, before=before, error=error)
    except Exception as exc:
        print(f'Note: the operation log in {database_path(root)} could not be written: {exc}', file=sys.stderr)
