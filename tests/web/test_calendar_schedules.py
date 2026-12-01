"""Calendar schedules: cron expressions across DST and month ends, and reconciling declared schedules with stored ones."""

from datetime import datetime, timezone
from types import SimpleNamespace
import sqlite3
import time

import pytest

from evlet import Database, JobQueue, Registry, Task
from evlet.instances import register_schedules
from evlet.services import Calendar, CalendarSchedule


def test_calendar_dst_and_calendar_month():
    def stamp(value): return int(datetime.fromisoformat(value).timestamp())
    assert Calendar('0 2 1 * *', 'UTC').next(stamp('2026-01-31T23:00:00+00:00')) == stamp('2026-02-01T02:00:00+00:00')
    # New York's spring gap skips 02:30; fall repetition fires at fold=0 only.
    assert Calendar('30 2 * * *', 'America/New_York').next(stamp('2026-03-08T00:00:00-05:00')) == stamp('2026-03-09T02:30:00-04:00')
    calendar = Calendar('30 1 * * *', 'America/New_York')
    first = calendar.next(stamp('2026-11-01T00:00:00-04:00'))
    assert first == stamp('2026-11-01T01:30:00-04:00')
    assert calendar.next(first) == stamp('2026-11-02T01:30:00-05:00')
    for expression in ('* * * *', '70 * * * *', '0 0 * JAN *', '*/0 * * * *'):
        with pytest.raises(ValueError): Calendar(expression)


def test_calendar_reconciliation_preserves_disabled_state_history_and_instance_scope(tmp_path, monkeypatch):
    now = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(time, 'time', lambda: now)
    instances = []
    for name in ('first', 'second'):
        database = Database(tmp_path / (name + '.sqlite3'), Registry())
        database.initialize()
        queue = JobQueue(database, [Task('calendar_test', lambda tx, context, payload: None)], tenant=name)
        queue.initialize()
        instances.append(SimpleNamespace(database=database, business=SimpleNamespace(jobs=queue, timezone='UTC')))
    app, other = instances
    schedule = CalendarSchedule('calendar_test', 'calendar_test', '0 2 * * *')
    register_schedules(app, [schedule])
    register_schedules(app, [schedule])
    queue = app.business.jobs
    assert queue.recent() == other.business.jobs.recent() == []
    due = Calendar(schedule.expression).next(now)
    assert queue.run_one(now=due)
    assert queue.recent()[0]['state'] == 'succeeded'
    queue.set_schedule_active('calendar_test', False)
    with app.database._connection() as connection:
        before = dict(connection.execute('SELECT * FROM evlet_schedules').fetchone())
    register_schedules(app, [schedule])
    with app.database._connection() as connection:
        assert dict(connection.execute('SELECT * FROM evlet_schedules').fetchone()) == before
    changed = CalendarSchedule('calendar_test', 'calendar_test', '0 4 * * *')
    register_schedules(app, [changed])
    with app.database._connection() as connection:
        row = connection.execute('SELECT * FROM evlet_schedules').fetchone()
        assert row['enabled'] == 0 and row['next_run'] == Calendar(changed.expression).next(now)
    register_schedules(app, [])
    queue.tick(now=now + 86400 * 3)
    assert len(queue.recent()) == 1 and queue.recent()[0]['state'] == 'succeeded'
    with other.database._connection() as connection:
        assert connection.execute('SELECT count(*) FROM evlet_schedules').fetchone()[0] == 0


def test_calendar_schedule_rows_are_written_together(tmp_path):
    database = Database(tmp_path / 'db.sqlite3', Registry())
    database.initialize()
    queue = JobQueue(database, [Task('calendar_test', lambda tx, context, payload: None)])
    queue.initialize()
    # A failing calendar row (NOT NULL expression) must not leave an interval schedule behind.
    with pytest.raises(Exception):
        queue.schedule('nightly', 'calendar_test', {}, every=60, calendar=(None, 'UTC'))
    with database._connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM evlet_schedules').fetchone()[0] == 0
    queue.schedule('nightly', 'calendar_test', {}, every=60, calendar=('0 2 * * *', 'UTC'))
    with database._connection() as connection:
        assert connection.execute('SELECT expression FROM evlet_calendar_schedules WHERE name=?', ('nightly',)).fetchone()[0] == '0 2 * * *'


def test_restored_calendar_schedule_is_enabled_and_task_changes_apply(tmp_path, monkeypatch):
    now = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(time, 'time', lambda: now)
    path = tmp_path / 'cron.sqlite3'
    database = Database(path, Registry())
    database.initialize()
    with sqlite3.connect(path) as connection:
        # A database created before the retired column existed.
        connection.execute('CREATE TABLE evlet_calendar_schedules (name TEXT PRIMARY KEY, expression TEXT NOT NULL, timezone TEXT NOT NULL)')
    noop = lambda tx, context, payload: None
    queue = JobQueue(database, [Task('nightly', noop), Task('other', noop), Task('paused', noop)])
    queue.initialize()
    queue.initialize()
    app = SimpleNamespace(database=database, business=SimpleNamespace(jobs=queue, timezone='UTC'))
    nightly, paused = CalendarSchedule('nightly', 'nightly', '0 2 * * *'), CalendarSchedule('paused', 'paused', '0 3 * * *')
    register_schedules(app, [nightly, paused])
    queue.set_schedule_active('paused', False)
    register_schedules(app, [])
    later = now + 86400 * 2
    monkeypatch.setattr(time, 'time', lambda: later)
    register_schedules(app, [CalendarSchedule('nightly', 'other', '0 2 * * *'), paused])
    def rows():
        with database._connection() as connection:
            return {row['name']: dict(row) for row in connection.execute('SELECT name,task,enabled,next_run FROM evlet_schedules')}
    assert rows()['nightly'] == {'name': 'nightly', 'task': 'other', 'enabled': 1, 'next_run': Calendar('0 2 * * *').next(later)}
    assert rows()['paused']['enabled'] == 0
    assert queue.tick(now=later + 86400) == 1 and queue.recent()[0]['task'] == 'other'
    # An operator cannot keep an undeclared schedule running: each release disables it again.
    register_schedules(app, [paused])
    queue.set_schedule_active('nightly', True)
    register_schedules(app, [paused])
    assert rows()['nightly']['enabled'] == 0
