"""A list page shorter than its limit is its own total, so GET /api/{model} and Context.list skip the count."""

from contextlib import contextmanager

import pytest

from evlet import Database, Model, Registry, Rule, Text, User
from support import client, start

ALL = ('read', 'create', 'update', 'delete')
ADMIN = User(1, 'admin', 'admin')


class Note(Model):
    permissions = {'admin': Rule(ALL)}
    title = Text(required=True)
    kind = Text()


@pytest.fixture
def app(tmp_path):
    app = start(Database(tmp_path / 'db.sqlite3', Registry(Note)))
    with app.business.context(ADMIN) as context:
        for number in range(7):
            context.create(Note, title=f'n{number}', kind='odd' if number % 2 else 'even')
    return app


def traced(database, statements):
    """Record the SELECT count(...) statements every connection of database runs, on real SQLite."""
    opened = database._connection

    @contextmanager
    def connection():
        with opened() as found:
            found.set_trace_callback(lambda sql: statements.append(sql) if 'count(' in sql.lower() else None)
            try:
                yield found
            finally:
                found.set_trace_callback(None)
    database._connection = connection


def test_context_list_counts_only_when_the_page_is_full(app):
    with app.business.context(ADMIN) as context:
        connection, counts = context._tx.connection, []
        connection.set_trace_callback(lambda sql: counts.append(sql) if 'count(' in sql.lower() else None)

        def page(**query):
            counts.clear()
            result = context.list(Note, **query)
            return len(result['rows']), result['total'], len(counts)
        assert page(limit=50) == (7, 7, 0)
        assert page(filters={'kind': 'odd'}, limit=5, offset=1) == (2, 3, 0)
        assert page(filters={'kind': 'none'}) == (0, 0, 0)
        # A full page, or an empty page past the end, still counts, so totals stay exact.
        assert page(limit=3) == (3, 7, 1)
        assert page(limit=3, offset=20) == (0, 7, 1)
        connection.set_trace_callback(None)


def test_http_list_counts_only_when_the_page_is_full(app):
    c, counts = client(app), []
    traced(app.database, counts)

    def page(query):
        counts.clear()
        status, body, _ = c('GET', '/api/note?' + query)
        assert status == 200, body
        return len(body['items']), body['total'], len(counts)
    assert page('q=n1') == (1, 1, 0)
    assert page('limit=50') == (7, 7, 0)
    assert page('limit=3') == (3, 7, 1)
    assert page('limit=3&offset=20') == (0, 7, 1)
