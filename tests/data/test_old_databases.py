"""A database written by Evlet 0.4.3 (tests/fixtures/sqlite-0.4.3) opens and upgrades with nothing else changed."""

from decimal import Decimal as D
import sqlite3

import pytest

from evlet import Database, Registry, ValidationError, qb
from evlet.database import ConflictError
from evlet.framework import STEPS, upgrade
from evlet.migrations import SchemaError
from support import FIXTURES
import upgrade_fixture

FIXTURE = FIXTURES / 'sqlite-0.4.3'


def restore(folder):
    """The fixture's four files, restored from their SQL dumps into folder."""
    for name in upgrade_fixture.FILES:
        with sqlite3.connect(folder / (name + '.sqlite3')) as connection:
            connection.executescript((FIXTURE / (name + '.sql')).read_text())
    return folder / 'database.sqlite3'


def contents(path):
    """Every file's schema text and stored rows, to compare before and after."""
    result = {}
    for name in upgrade_fixture.FILES:
        with sqlite3.connect(path.with_name(name + '.sqlite3')) as connection:
            schema = sorted(connection.execute('SELECT type, name, tbl_name, sql FROM sqlite_master').fetchall(), key=repr)
            rows = {table: sorted(connection.execute(f'SELECT * FROM "{table}"').fetchall(), key=repr)
                    for kind, table, _, _ in schema if kind == 'table'}
            result[name] = (schema, rows)
    return result


def open_fixture(path):
    return Database(path, upgrade_fixture.registry(), migrations=upgrade_fixture.MIGRATIONS)


def test_a_0_4_3_database_upgrades_then_opens_unchanged(tmp_path):
    path = restore(tmp_path)
    # 0.4.3 had run the framework steps up to 0010_split_files; the upgrade runs the ones after it.
    upgraded = open_fixture(path)
    names = [step.name for step in STEPS]
    assert upgrade(upgraded) == names[names.index('0011_state_manager'):]
    upgraded.close()
    before = contents(path)
    database = open_fixture(path)
    with database._connection() as connection:
        stored = connection.run(qb.select('evlet_migrations', 'name', 'checksum').order_by('position')).all()
    assert [tuple(row) for row in stored] == [(item.name, item.checksum()) for item in upgrade_fixture.MIGRATIONS]
    assert database.plan(upgrade_fixture.MIGRATIONS).pending == ()
    upgrade_fixture.application(database).initialize()
    assert database.migrate(upgrade_fixture.MIGRATIONS) == []
    customers = {record.full_name: record for record in database.list(upgrade_fixture.Customer, limit=10)}
    assert customers['Blue Dhow Foods'].phone == 'none'
    assert database.get(upgrade_fixture.Invoice, next(iter(database.list(upgrade_fixture.Invoice))).id).amount == D('1250.75')
    database.close()
    assert contents(path) == before


def test_a_0_4_3_database_keeps_its_guards(tmp_path):
    database = open_fixture(restore(tmp_path))
    database.initialize()
    with database._connection() as connection:
        assert connection.is_append_only('move') and connection.has_id_guard('customer')
        assert {c.name: c.required for c in connection.inspect('customer').columns}['phone'] is True
    move = next(iter(database.list(upgrade_fixture.Move)))
    with pytest.raises(ConflictError, match='append only'):
        with database.transaction() as tx:
            tx.connection.run(qb.delete('move').where(id=move.id))
    with pytest.raises((SchemaError, ValidationError, ValueError)):
        database.update(upgrade_fixture.Customer, next(iter(database.list(upgrade_fixture.Customer))).id, phone=None)
    database.close()


@pytest.mark.parametrize('dsn', ['postgresql://evlet@localhost/app', 'postgres://localhost/app', 'host=127.0.0.1 dbname=app'])
def test_a_postgresql_setup_is_told_which_version_still_supports_it(dsn):
    with pytest.raises(ValueError, match='0.4.4 is the last version that supports it'):
        Database(dsn, Registry())
    with pytest.raises(ImportError, match='removed in Evlet 0.4.5'):
        from evlet import PostgreSQLDatabase  # noqa: F401
