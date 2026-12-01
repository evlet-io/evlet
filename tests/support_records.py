"""Helpers for the records tests: permission rules, ETag writes, a statement-counting database and unsaved-changes routes."""

from contextlib import contextmanager

from evlet import Application, Database, LocalAuth, Rule, User

ORIGINS = ('http://127.0.0.1:8000',)
FULL = Rule(('read', 'create', 'update', 'delete'))
ALL = {'admin': FULL, 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
ADMIN = User(1, 'admin', 'admin')
EDITOR = User(2, 'editor', 'editor')
VIEWER = User(3, 'viewer', 'viewer')


def build(database, **options):
    """An initialized Application with local sign-in over database (no accounts added)."""
    auth = LocalAuth(database, origins=ORIGINS, secure_cookies=False, allow_setup=True)
    app = Application(database, auth=auth, **options)
    app.initialize()
    return app


def etag(call, url):
    return {b'if-match': call('GET', url)[2][b'etag']}


def patch(call, url, body):
    """PATCH with the record's current ETag."""
    return call('PATCH', url, body, headers=etag(call, url))


def post(call, url, operation, body=None):
    """POST to a record's action or move with its current ETag."""
    return call('POST', f'{url}/{operation}', body or {}, headers=etag(call, url))


def schema_entry(call, name):
    return next(model for model in call('GET', '/api/schema')[1]['models'] if model['name'] == name)


def child_model(registry, name):
    return next(child.model for child in registry.children if child.name == name)


class Counting(Database):
    """Real SQLite that counts the statements its connections run."""
    statements = 0
    draft_clock_writes = 0

    @contextmanager
    def _connection(self):
        with super()._connection() as connection:
            connection.set_trace_callback(self._count)
            yield connection

    def _count(self, statement):
        type(self).statements += 1
        if statement.startswith('INSERT') and '"evlet_unsaved_versions"' in statement:
            type(self).draft_clock_writes += 1


def counted(call, *args, **kwargs):
    """Run one request and return (its result, the statements it ran)."""
    Counting.statements = 0
    Counting.draft_clock_writes = 0
    result = call(*args, **kwargs)
    return result, Counting.statements


# Unsaved changes on Playground records

REVISION = '"' + 'a' * 64 + '"'


def project(app, **values):
    """A Playground project with one task, written by trusted code."""
    from examples.playground.models import Project, ProjectTask
    with app.database.transaction() as tx:
        record = tx.create(Project, title='Plan', **values)
        task = tx.create(ProjectTask, project=record.id, title='First')
    return record, task


def path(record, model='project'):
    """The unsaved-changes route of a record."""
    return f'/api/_unsaved/{model}/{record.id}'


def opened(call, record, model='project'):
    """Read a record as a person opening it and return its revision."""
    status, _, headers = call('GET', f'/api/{model}/{record.id}')
    assert status == 200
    return headers[b'etag'].decode()
