"""Migration plans and their operations: named differences, suggestions, AddTable, AlterField, RunData, retiring fields, indexes and seeds."""

from decimal import Decimal as D
import sqlite3

import pytest

from evlet import (Activity, AddField, AddIndex, AddTable, AlterField, Application, Child, CreateModel, Database, Decimal, DropField,
                   DropIndex, Integer, Link, LocalAuth, LongText, Migration, Model, Registry, RenameField, RetireField, Rule, RunData,
                   SchemaError, Select, State, Table, Text, User)
from evlet.activity import verify
from evlet.audit import COLUMNS as AUDIT_COLUMNS
from evlet.migrations import describe
from support_data import ORIGIN

ADMIN = User(1, 'admin', 'admin')
FULL = {'admin': Rule(('read', 'create', 'update', 'delete'))}
CURRENT = 'The migrations produce the current models.'


def model(name, **fields):
    return type(name, (Model,), {'__module__': __name__, **fields})


def maker(path):
    """make(registry, migrations, migrate=False, plan=False, **options): open the database at path, then initialize
    it, migrate it or return its plan."""
    def make(registry, migrations, migrate=False, plan=False, **options):
        database = Database(path, registry, migrations=migrations)
        if plan:
            return database.plan(migrations)
        database.migrate(migrations, **options) if migrate else database.initialize()
        return database
    return make


def raw(database, sql):
    with database.transaction() as tx:
        return [tuple(row) for row in tx.connection.execute(sql).fetchall()]


def suggested(plan):
    namespace = {}
    exec(plan.suggestion, namespace)
    return namespace['migration']


def hr_models(*, dependents=False, nationality=False, days=None, split=False):
    """Employees and leave applications confirmed through a State with a tamper-evident activity."""
    employee = {'permissions': FULL}
    employee.update({'first_name': Text(default=''), 'last_name': Text(default='')} if split else {'full_name': Text(required=True)})
    if nationality:
        employee['nationality'] = Text(default='AE')
    if dependents:
        employee['dependents'] = Table(type('Dependent', (Child,), {'__module__': __name__, 'full_name': Text(required=True), 'age': Integer()}))
    leave = {'permissions': FULL,
             'docstate': State(State.Step('draft'), State.Step('confirmed', lock=True, release=True),
                               rules=(State.Move('draft', 'confirmed', 'Confirm', key='confirm'),)),
             'employee': Text(required=True), 'days': days or Integer(default=0), 'reason': Text(),
             'Meta': type('Meta', (), {'activity': Activity(tamper_evident=True)})}
    return Registry(model('Employee', **employee), model('LeaveApplication', **leave))


def application(database):
    app = Application(database, auth=LocalAuth(database, origins=(ORIGIN,)))
    app.initialize()
    return app


def confirmed_leave(database):
    """An employee and a leave application confirmed once (hashed activity entries)."""
    app = application(database)
    leave_model = database.registry.models['leaveapplication']
    with app.business.context(ADMIN) as context:
        employee = context.create(database.registry.models['employee'], full_name='Mariam')['id']
        leave = context.create(leave_model, employee='Mariam', days=3, reason='Annual')['id']
        context.move(leave_model, leave, 'confirm')
        return employee, leave


def test_the_plan_names_each_difference_and_its_suggestion_migrates_confirmed_documents(tmp_path):
    make = maker(tmp_path / 'hr.sqlite3')
    database = make(hr_models(), [])
    employee, leave = confirmed_leave(database)
    target = hr_models(dependents=True, nationality=True)
    with pytest.raises(SchemaError) as error:
        make(target, [], migrate=True)
    assert 'employee.nationality: field is in the models but not in the migrations' in str(error.value)
    plan = make(target, [], plan=True)
    assert [text for _, _, text in plan.differences] == [
        'employee.nationality: field is in the models but not in the migrations',
        'employee_dependents: model is in the models but not in the migrations']
    migrations = [suggested(plan)]
    make(target, migrations, migrate=True)
    assert make(target, migrations, plan=True).text().endswith(CURRENT)
    database = make(target, migrations)
    employees, leaves = target.models['employee'], target.models['leaveapplication']
    with application(database).business.context(ADMIN) as context:
        assert context.get(employees, employee).nationality == 'AE'
        context.update(employees, employee, children={'dependents': [{'full_name': 'Omar', 'age': 7}]})
        saved = context.get(leaves, leave)
        assert (saved.docstate, saved.reason, saved.days) == ('confirmed', 'Annual', 3)
    assert raw(database, 'SELECT evlet_owner, full_name, age FROM employee_dependents') == [(employee, 'Omar', 7)]
    checked, breaks = verify(database)
    assert checked and not breaks


def split_names(session):
    """Move each employee's full name into first and last name (a RunData step)."""
    employees = session.registry.models['employee']
    for record_id, full_name in session.connection.execute('SELECT "id", "full_name" FROM "employee" ORDER BY "id"').fetchall():
        first, _, last = full_name.partition(' ')
        session.update(employees, record_id, first_name=first, last_name=last)


def broken_step(session):
    raise RuntimeError('stop here')


def test_alter_retire_run_data_and_drop_keep_confirmed_documents(tmp_path):
    make = maker(tmp_path / 'people.sqlite3')
    database = make(hr_models(), [])
    with application(database).business.context(ADMIN) as context:
        khan = context.create(database.registry.models['employee'], full_name='x')['id']
        context.update(database.registry.models['employee'], khan, full_name='Mariam Khan')
    employee, leave = confirmed_leave(database)

    # Integer to Decimal: a failing batch changes nothing.
    decimal_days = hr_models(days=Decimal(scale=1, default='0'))
    assert "AlterField('leaveapplication', 'days', Decimal(scale=1, default='0'))" in make(decimal_days, [], plan=True).suggestion
    alter = AlterField('leaveapplication', 'days', Decimal(scale=1, default='0'))
    with pytest.raises(SchemaError, match='RunData broken_step failed: stop here'):
        make(decimal_days, [Migration('0001_days', alter, RunData(broken_step))], migrate=True)
    assert raw(database, 'SELECT days FROM leaveapplication') == [(3,)]
    history = [Migration('0001_days', alter)]
    database = make(decimal_days, history, migrate=True)
    assert raw(database, 'SELECT days FROM leaveapplication') == [(30,)]
    database = make(decimal_days, history)
    leaves = decimal_days.models['leaveapplication']
    with application(database).business.context(ADMIN) as context:
        assert context.get(leaves, leave)['days'] == '3.0'
        assert (context.get(leaves, leave).docstate, context.get(leaves, leave).reason) == ('confirmed', 'Annual')
        assert context.get(leaves, context.create(leaves, employee='Mariam', days='1.5')['id'])['days'] == '1.5'

    # Split one field into two and retire the old one; its column and values stay.
    split = hr_models(days=Decimal(scale=1, default='0'), split=True)
    assert "RetireField('employee', 'full_name')" in make(split, history, plan=True).suggestion
    history = history + [Migration('0002_split_name', AddField('employee', 'first_name', Text(default='')),
                                   AddField('employee', 'last_name', Text(default='')),
                                   RetireField('employee', 'full_name'), RunData(split_names))]
    make(split, history, migrate=True)
    database = make(split, history)
    assert make(split, history, plan=True).text().endswith(CURRENT)
    employees = split.models['employee']
    with application(database).business.context(ADMIN) as context:
        record = context.get(employees, khan)
        assert (record.first_name, record.last_name) == ('Mariam', 'Khan') and not hasattr(record, 'full_name')
        added = context.create(employees, first_name='Omar')['id']
    assert raw(database, f'SELECT full_name FROM employee WHERE id IN ({int(khan)}, {int(added)}) ORDER BY id') == [('Mariam Khan',), (None,)]
    checked, breaks = verify(database)
    assert checked and not breaks

    # Dropping the retired field needs an explicit choice.
    later = history + [Migration('0003_drop_name', DropField('employee', 'full_name'))]
    with pytest.raises(SchemaError, match='allow_destructive'):
        make(split, later, migrate=True)
    assert raw(database, f'SELECT full_name FROM employee WHERE id = {int(khan)}') == [('Mariam Khan',)]
    make(split, later, migrate=True, allow_destructive=True)
    database = make(split, later)
    with pytest.raises(sqlite3.OperationalError):
        raw(database, 'SELECT full_name FROM employee')
    with application(database).business.context(ADMIN) as context:
        assert context.get(employees, khan).first_name == 'Mariam'


def test_retire_and_drop_rules(tmp_path):
    path = tmp_path / 'leave.sqlite3'
    Database(path, Registry(model('Leave', days=Integer())), migrations=[]).initialize()
    with pytest.raises(SchemaError, match='later migration'):
        Database(path, Registry(model('Leave', note=Text()))).migrate(
            [Migration('0001', AddField('leave', 'note', Text()), RetireField('leave', 'days'), DropField('leave', 'days'))],
            allow_destructive=True)
    with pytest.raises(SchemaError, match='retire the field with RetireField before DropField'):
        Database(path, Registry(model('Leave', days=Integer(), note=Text()))).migrate(
            [Migration('0001', AddField('leave', 'note', Text()), DropField('leave', 'days'))], allow_destructive=True)


def copy_phone(session):
    for record_id, phone in session.connection.execute('SELECT "id", "phone" FROM "contact" ORDER BY "id"').fetchall():
        session.update(session.registry.models['contact'], record_id, contact_phone=phone)


def test_run_data_runs_with_its_own_migration_before_a_later_drop(tmp_path):
    make = maker(tmp_path / 'contacts.sqlite3')
    database = make(Registry(model('Contact', full_name=Text(), phone=Text(required=True), manager=Link('contact'))), [])
    contacts = database.registry.models['contact']
    boss = database.create(contacts, full_name='Boss', phone='+971 4 000 0000').id
    database.create(contacts, full_name='Mariam', phone='+971 50 123 4567', manager=boss)
    release = [Migration('0001_contact_phone', AddField('contact', 'contact_phone', Text(default='')),
                         RetireField('contact', 'phone'), RetireField('contact', 'manager'), RunData(copy_phone)),
               Migration('0002_drop_phone', DropField('contact', 'phone'))]
    database = make(Registry(model('Contact', full_name=Text(), contact_phone=Text(default=''))), release, migrate=True, allow_destructive=True)
    contacts = database.registry.models['contact']
    assert sorted(record.contact_phone for record in database.list(contacts)) == ['+971 4 000 0000', '+971 50 123 4567']
    # The retired manager Link no longer guards the record it pointed at.
    database.delete(contacts, boss)
    assert raw(database, 'SELECT manager FROM contact') == [(boss,)]


def shorten_reason(session):
    leaves = session.registry.models['leaveapplication']
    for (record_id,) in session.connection.execute('SELECT "id" FROM "leaveapplication"').fetchall():
        session.update(leaves, record_id, reason='Annual leave')


def test_maintenance_data_steps_are_opt_in_and_audited(tmp_path):
    make = maker(tmp_path / 'hr.sqlite3')
    confirmed_leave(make(hr_models(), []))
    steps = [Migration('0001', AddField('employee', 'nationality', Text(default='AE')), RunData(shorten_reason, maintenance=True))]
    with pytest.raises(SchemaError, match='--allow-maintenance'):
        make(hr_models(nationality=True), steps, migrate=True)
    database = make(hr_models(nationality=True), steps, migrate=True, allow_maintenance=True)
    assert raw(database, 'SELECT reason FROM leaveapplication') == [('Annual leave',)]
    assert raw(database, "SELECT actor, area, target FROM evlet_audit WHERE detail LIKE 'Data step shorten_reason%'") == [('cli', 'Records', '0001')]


def test_run_data_checksum_follows_its_source():
    first, second = Migration('0001', RunData(split_names)), Migration('0001', RunData(broken_step))
    assert first.checksum() != second.checksum()
    assert first.checksum() == Migration('0001', RunData(split_names)).checksum()
    with pytest.raises(SchemaError, match='needs a function'):
        Migration('0001', RunData('split')).checksum()


# ---------- AddTable and CreateModel ----------

class Line(Child):
    item = Text(required=True)
    quantity = Integer(default=1)


class FrozenLine(Child):
    item = Text(required=True)
    quantity = Integer(default=1)


def orders(lines=False):
    return Registry(model('Order', title=Text(), **({'lines': Table(Line)} if lines else {})))


def test_add_table_matches_the_registry_and_keeps_rows(tmp_path):
    path = tmp_path / 'orders.sqlite3'
    old = Database(path, orders(), migrations=[])
    old.initialize()
    old.create(old.registry.models['order'], title='First')
    migration = Migration('0001_lines', AddTable('order', 'lines', FrozenLine))
    new = Database(path, orders(lines=True))
    assert new.plan([migration]).text().endswith(CURRENT)
    assert new.migrate([migration]) == ['0001_lines']
    with sqlite3.connect(path) as connection:
        columns = {row[1] for row in connection.execute('PRAGMA table_info(order_lines)')}
        links = connection.execute('PRAGMA foreign_key_list(order_lines)').fetchall()
    # Table rows get the record time columns too (evlet/audit.py).
    assert columns == {'id', 'item', 'quantity', 'evlet_owner', 'evlet_position', *AUDIT_COLUMNS}
    assert [(row[2], row[3]) for row in links] == [('order', 'evlet_owner')]
    Database(path, orders(lines=True), migrations=[migration]).initialize()


def test_add_table_refuses_framework_fields_and_unknown_parents(tmp_path):
    owned = type('Owned', (Child,), {'evlet_position': Integer()})
    with pytest.raises(SchemaError, match='framework-managed'):
        Migration('bad', AddTable('order', 'lines', owned)).checksum()
    with pytest.raises(SchemaError, match='Child subclass'):
        Migration('bad', AddTable('order', 'lines', model('Order', title=Text()))).checksum()
    path = tmp_path / 'orders.sqlite3'
    Database(path, orders(), migrations=[]).initialize()
    with pytest.raises(SchemaError, match='unknown parent model invoice'):
        Database(path, orders(lines=True)).migrate([Migration('0001', AddTable('invoice', 'lines', FrozenLine))])


def test_create_model_ignores_the_python_class_name(tmp_path):
    path = tmp_path / 'names.sqlite3'
    Database(path, orders(), migrations=[]).initialize()
    frozen = type('Frozen', (Model,), {'storage_name': 'note', 'body': Text()})
    registry = Registry(orders().models['order'], model('Note', body=Text()))
    migrations = [Migration('0001_note', CreateModel(frozen))]
    assert Database(path, registry).migrate(migrations) == ['0001_note']
    Database(path, registry, migrations=migrations).initialize()


# ---------- AlterField ----------

def leave_registry(days):
    return Registry(model('Leave', days=days))


def test_a_changed_field_names_each_property_and_suggests_alter_field(tmp_path):
    path = tmp_path / 'days.sqlite3'
    Database(path, leave_registry(Integer()), migrations=[]).initialize()
    changed = leave_registry(Decimal(scale=1))
    with pytest.raises(SchemaError) as error:
        Database(path, changed).migrate([])
    assert "leave.days: type is 'integer' after the migrations and 'decimal' in the models" in str(error.value)
    assert 'leave.days: scale is None after the migrations and 1 in the models' in str(error.value)
    plan = Database(path, changed).plan([])
    assert plan.state == 'upgrade' and plan.differences
    assert "AlterField('leave', 'days', Decimal(scale=1))" in plan.suggestion
    plan = Database(path, leave_registry(Integer(required=True))).plan([])
    assert "AlterField('leave', 'days', Integer(required=True))" in plan.suggestion
    assert '# leave.days becomes required: add fill=... to its AlterField if some records have no value' in plan.suggestion


@pytest.mark.parametrize('old,new,message', [
    (Integer(), Integer(minimum=1), None),
    (Text(max_length=20), Text(max_length=200), None),
    (Text(max_length=20), LongText(), None),
    (Select(('a', 'b')), Select(('a', 'b', 'c')), None),
    (Decimal(scale=1), Decimal(scale=3), None),
    (Integer(), Integer(required=True), None),
    (Integer(required=True), Integer(), None),
    (Decimal(scale=2), Integer(), 'cannot convert decimal to integer'),
    (Decimal(scale=3), Decimal(scale=1), 'not narrow it'),
    (Text(max_length=20), Text(max_length=10), 'not shorten it'),
    (Select(('a', 'b')), Select(('a',)), 'not remove them'),
    (Integer(), Integer(unique=True), 'cannot change unique'),
    (Text(), Select(('a',)), 'cannot convert text to select'),
])
def test_alter_field_allows_only_safe_conversions(tmp_path, old, new, message):
    path = tmp_path / 'leave.sqlite3'
    Database(path, leave_registry(old), migrations=[]).initialize()
    migration = Migration('0001_alter', AlterField('leave', 'days', new))
    target = Database(path, leave_registry(type(new)(*new.arguments[0], **new.arguments[1])))
    if message is None:
        assert target.migrate([migration]) == ['0001_alter']
    else:
        with pytest.raises(SchemaError, match=message):
            target.migrate([migration])


def test_alter_field_refuses_values_that_overflow_and_rows_that_fail(tmp_path):
    path = tmp_path / 'leave.sqlite3'
    database = Database(path, leave_registry(Integer()), migrations=[])
    database.initialize()
    record = database.create(database.registry.models['leave'], days=2**62)
    with pytest.raises(SchemaError, match=rf'leave #{record.id}.days: the value is too large'):
        Database(path, leave_registry(Decimal(scale=9))).migrate([Migration('0001', AlterField('leave', 'days', Decimal(scale=9)))])
    with pytest.raises(SchemaError, match='stored data fails validation'):
        Database(path, leave_registry(Integer(maximum=5))).migrate([Migration('0001', AlterField('leave', 'days', Integer(maximum=5)))])
    assert raw(database, 'SELECT days FROM leave') == [(2**62,)]


def test_a_defensive_sqlite_build_explains_why_constraints_cannot_change():
    from evlet.sqlite import SQLiteConnection
    if not hasattr(sqlite3, 'SQLITE_DBCONFIG_DEFENSIVE'):
        pytest.skip('This Python cannot switch SQLite to defensive mode')
    connection = sqlite3.connect(':memory:', factory=SQLiteConnection)
    connection.execute('CREATE TABLE "t" ("id" INTEGER PRIMARY KEY AUTOINCREMENT, "a" TEXT NOT NULL)')
    connection.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
    with pytest.raises(SchemaError, match='does not allow changing column constraints'):
        connection.set_required('t', 'a', False)
    connection.close()


# ---------- DropIndex ----------

def party(indexes=(), *, code=None, kind=True, **extra):
    """A Party model: `indexes` is its Meta.indexes, `code` the code field's flags."""
    attributes = {'code': Text(required=True, max_length=20, **(code or {})), 'title': Text(max_length=120)}
    if kind:
        attributes['kind'] = Text(max_length=20)
    attributes.update(extra)
    if indexes:
        attributes['Meta'] = type('Meta', (), {'indexes': list(indexes)})
    return model('Party', **attributes)


def finance_party(indexed, kind='kind', *fields):
    """Party as finance v1 has it: indexed is the fields of its unique index, or None."""
    attributes = {'title': Text(max_length=120), 'record_id': Integer(), kind: Text(max_length=20), **{name: Text(max_length=20) for name in fields}}
    if indexed:
        attributes['Meta'] = type('Meta', (), {'indexes': [(indexed, {'unique': True})]})
    return model('Party', **attributes)


def index_shape(database, table='party'):
    with database.transaction() as tx:
        # The standard name column's own unique index is left out.
        return sorted((found.columns, found.unique) for found in tx.connection.inspect(table).indexes
                      if not found.partial and found.columns != ('name',))


def created(path, party_model, migrations):
    Database(path, Registry(party_model), migrations=migrations).migrate(migrations)


def no_record_id_index(path):
    with sqlite3.connect(path) as connection:
        return not connection.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql LIKE '%record_id%'").fetchall()


def test_a_changed_unique_index_migrates_an_instance_that_ran_0001(tmp_path):
    path = tmp_path / 'finance.sqlite3'
    first = [Migration('0001_initial', CreateModel(party([(('kind', 'code'), {'unique': True})])))]
    created(path, party([(('kind', 'code'), {'unique': True})]), first)
    database = Database(path, Registry(party([(('kind', 'code'), {'unique': True})])))
    database.create(database.registry.models['party'], code='ACME', kind='customer')
    database.create(database.registry.models['party'], code='GULF', kind='customer')
    # The models now make the code unique on its own and index the kind separately.
    target = Registry(party([(('code',), {'unique': True}), ('kind',)]))
    plan = Database(path, target).plan(first)
    assert 'Meta.indexes differ' in plan.text()
    migration = suggested(plan)
    assert migration.operations[0] == DropIndex('party', ('kind', 'code'), unique=True)
    assert "DropIndex('party', ('kind', 'code'), unique=True)" in plan.suggestion
    assert plan.suggestion.index('DropIndex(') < plan.suggestion.index('AddIndex(')
    migrations = [*first, Migration('0002_changes', *migration.operations)]
    assert Database(path, target).migrate(migrations) == ['0002_changes']
    database = Database(path, target, migrations=migrations)
    database.initialize()
    assert index_shape(database) == [(('code',), True), (('kind',), False)]
    assert Database(path, target).plan(migrations).text().endswith(CURRENT)
    # Dropping it altogether lets duplicates in.
    other = tmp_path / 'parties.sqlite3'
    created(other, party([(('kind', 'code'), {'unique': True})]), first)
    bare = Registry(party())
    migrations = [*first, Migration('0002', *suggested(Database(other, bare).plan(first)).operations)]
    assert [describe(op) for op in migrations[1].operations] == ['drop unique index on party (kind, code)']
    database = Database(other, bare, migrations=migrations)
    database.migrate(migrations)
    assert index_shape(database) == []
    for _ in range(2):
        database.create(bare.models['party'], code='A', kind='x')


def test_changing_an_index_unique_flag_both_ways(tmp_path):
    path = tmp_path / 'flags.sqlite3'
    composite = [Migration('0001', CreateModel(party([('kind', 'code')], code={'index': True})))]
    created(path, party([('kind', 'code')], code={'index': True}), composite)
    # The composite entry and the field-level index both become unique.
    target = Registry(party([(('kind', 'code'), {'unique': True})], code={'unique': True}))
    migration = suggested(Database(path, target).plan(composite))
    assert set(migration.operations) == {DropIndex('party', ('kind', 'code')), AddIndex('party', ('kind', 'code'), unique=True),
                                         DropIndex('party', 'code'), AddIndex('party', 'code', unique=True)}
    kinds = [type(op).__name__ for op in migration.operations]
    assert kinds == sorted(kinds, key=lambda name: name != 'DropIndex')
    migrations = [*composite, Migration('0002', *migration.operations)]
    database = Database(path, target, migrations=migrations)
    database.migrate(migrations)
    database.initialize()
    assert index_shape(database) == [(('code',), True), (('kind', 'code'), True)]
    # And back: DropIndex(unique=True) clears the field's unique flag.
    back = Registry(party([('kind', 'code')]))
    migration = suggested(Database(path, back).plan(migrations))
    assert set(migration.operations) == {DropIndex('party', 'code', unique=True), DropIndex('party', ('kind', 'code'), unique=True),
                                         AddIndex('party', ('kind', 'code'))}
    migrations = [*migrations, Migration('0003', *migration.operations)]
    database = Database(path, back, migrations=migrations)
    database.migrate(migrations)
    database.initialize()
    assert index_shape(database) == [(('kind', 'code'), False)]


def test_drop_index_refuses_an_index_the_plan_does_not_have(tmp_path):
    path = tmp_path / 'missing.sqlite3'
    first = [Migration('0001', CreateModel(party()))]
    created(path, party(), first)
    for operation, message in ((DropIndex('party', ('kind', 'code')), r"party: there is no index \('kind', 'code'\) to drop"),
                               (DropIndex('party', 'code', unique=True), 'party.code: there is no unique index to drop')):
        with pytest.raises(SchemaError, match=message):
            Database(path, Registry(party())).migrate([*first, Migration('0002', operation)])
    with pytest.raises(SchemaError, match='DropIndex names distinct fields'):
        Migration('0002', DropIndex('party', ('code', 'code'))).checksum()


def test_drop_index_migrates_an_instance_created_after_the_index_left_the_models(tmp_path):
    """0001 made a unique (kind, code) index; the models dropped it without a migration, and an instance created
    from those models never had it. A later DropIndex migrates that instance and the one that ran 0001."""
    indexed = party([(('kind', 'code'), {'unique': True})], code={'index': True})
    first = [Migration('0001_initial', CreateModel(indexed)), Migration('0002_note', AddField('party', 'note', Text()))]
    target = Registry(party(note=Text()))
    migrations = [*first, Migration('0003_drop', DropIndex('party', ('kind', 'code'), unique=True), DropIndex('party', 'code'))]
    old = tmp_path / 'old.sqlite3'
    created(old, indexed, first[:1])
    with pytest.raises(SchemaError, match='Meta.indexes differ'):
        Database(old, target).migrate(first)
    assert Database(old, target).plan(migrations).text().endswith(CURRENT)
    assert Database(old, target).migrate(migrations) == ['0002_note', '0003_drop']
    fresh = tmp_path / 'fresh.sqlite3'
    Database(fresh, target, migrations=first).migrate(first)
    assert index_shape(Database(fresh, target)) == []
    assert Database(fresh, target).plan(migrations).text().endswith(CURRENT)
    assert Database(fresh, target).migrate(migrations) == ['0003_drop']
    for path in (old, fresh):
        database = Database(path, target, migrations=migrations)
        database.initialize()
        assert index_shape(database) == []
        for _ in range(2):
            database.create(target.models['party'], code='A', kind='x')
    # An index no applied migration ever made is still refused.
    with pytest.raises(SchemaError, match=r"party: there is no index \('kind', 'title'\) to drop"):
        Database(fresh, target).migrate([*migrations, Migration('0004', DropIndex('party', ('kind', 'title')))])
    # finance_v1's shipped 0009 DropIndex runs on an instance created at 0008 and on one that ran 0001.
    first = Migration('0001_initial', CreateModel(finance_party(('kind', 'record_id'))))
    upto = [first, *(Migration(f'{number:04d}_step', AddField('party', f'note_{number}', Text())) for number in range(2, 9))]
    target = Registry(model('Party', title=Text(max_length=120), kind=Text(max_length=20), record_id=Integer(),
                            **{f'note_{number}': Text() for number in range(2, 9)}))
    shipped = [*upto, Migration('0009_seed_and_index', DropIndex('party', ('kind', 'record_id'), unique=True))]
    at_0008, ran_0001 = tmp_path / 'created-0008.sqlite3', tmp_path / 'ran-0001.sqlite3'
    Database(at_0008, target, migrations=upto).migrate(upto)
    assert Database(at_0008, target).migrate(shipped) == ['0009_seed_and_index']
    created(ran_0001, finance_party(('kind', 'record_id')), [first])
    assert index_shape(Database(ran_0001, Registry(finance_party(('kind', 'record_id'))))) == [(('kind', 'record_id'), True)]
    assert Database(ran_0001, target).migrate(shipped) == [migration.name for migration in shipped[1:]]
    for path in (at_0008, ran_0001):
        database = Database(path, target, migrations=shipped)
        database.initialize()
        assert index_shape(database) == []


def test_drop_index_by_old_names_after_a_rename_drops_the_database_index(tmp_path):
    """0002 renamed kind to role_kind (SQLite renames the column inside the index, which keeps its old name). A
    DropIndex naming the old columns drops the database index too, whether 0002 ran earlier or runs with it."""
    first = Migration('0001_initial', CreateModel(finance_party(('kind', 'record_id'))))
    renamed = Migration('0002_rename', RenameField('party', 'kind', 'role_kind'))
    migrations = [first, renamed, Migration('0003_drop', DropIndex('party', ('kind', 'record_id'), unique=True))]
    target = Registry(finance_party(None, 'role_kind'))
    stepwise, together = tmp_path / 'stepwise.sqlite3', tmp_path / 'together.sqlite3'
    for path in (stepwise, together):
        created(path, finance_party(('kind', 'record_id')), [first])
    Database(stepwise, Registry(finance_party(('role_kind', 'record_id'), 'role_kind'))).migrate([first, renamed])
    with sqlite3.connect(stepwise) as connection:
        assert connection.execute("SELECT sql FROM sqlite_master WHERE name = 'evlet_party_kind_record_id_unique'").fetchone()[0] \
            .replace('"', '').endswith('(role_kind, record_id)')
    assert Database(stepwise, target).migrate(migrations) == ['0003_drop']
    assert Database(together, target).migrate(migrations) == ['0002_rename', '0003_drop']
    for path in (stepwise, together):
        database = Database(path, target, migrations=migrations)
        database.initialize()
        assert index_shape(database) == [] and no_record_id_index(path)
        assert Database(path, target).plan(migrations).text().endswith(CURRENT)
        for _ in range(2):
            database.create(target.models['party'], role_kind='customer', record_id=1)


def test_drop_index_by_its_first_names_after_a_rename_and_a_new_field_under_the_old_name(tmp_path):
    """0002 renamed kind to role_kind and added a new kind field; 0003 drops the index by the names it had when 0001
    made it. kind now names the new field, which no index covers, so the DropIndex matches the renamed entry. An
    index made later on the new field's names is still the one a DropIndex by them drops."""
    first = Migration('0001_initial', CreateModel(finance_party(('kind', 'record_id'))))
    reshaped = Migration('0002_reshape', RenameField('party', 'kind', 'role_kind'), AddField('party', 'kind', Text(max_length=20)))
    migrations = [first, reshaped, Migration('0003_drop', DropIndex('party', ('kind', 'record_id'), unique=True))]
    target = Registry(finance_party(None, 'role_kind', 'kind'))
    path, stepwise = tmp_path / 'fresh.sqlite3', tmp_path / 'stepwise.sqlite3'
    created(path, finance_party(('kind', 'record_id')), [first])
    assert Database(path, target).plan(migrations).text().endswith(CURRENT)
    assert Database(path, target).migrate(migrations) == ['0002_reshape', '0003_drop']
    created(stepwise, finance_party(('kind', 'record_id')), [first])
    Database(stepwise, Registry(finance_party(('role_kind', 'record_id'), 'role_kind', 'kind'))).migrate([first, reshaped])
    assert Database(stepwise, target).migrate(migrations) == ['0003_drop']
    for file in (path, stepwise):
        database = Database(file, target, migrations=migrations)
        database.initialize()
        assert index_shape(database) == [] and no_record_id_index(file)
        assert Database(file, target).plan(migrations).text().endswith(CURRENT)
    for _ in range(2):
        Database(path, target, migrations=migrations).create(target.models['party'], role_kind='customer', record_id=1)
    # An index on the new field's names wins over the renamed one: the DropIndex drops the index it names now.
    later = [first, reshaped, Migration('0003_new', AddIndex('party', ('kind', 'record_id'), unique=True)),
             Migration('0004_drop', DropIndex('party', ('kind', 'record_id'), unique=True))]
    other = tmp_path / 'later.sqlite3'
    created(other, finance_party(('kind', 'record_id')), [first])
    kept = Registry(finance_party(('role_kind', 'record_id'), 'role_kind', 'kind'))
    assert Database(other, kept).migrate(later) == ['0002_reshape', '0003_new', '0004_drop']
    database = Database(other, kept, migrations=later)
    database.initialize()
    assert index_shape(database) == [(('role_kind', 'record_id'), True)]


def test_drop_field_takes_its_composite_index_out_of_the_plan(tmp_path):
    path = tmp_path / 'drop.sqlite3'
    indexed = party([(('kind', 'code'), {'unique': True})])
    first = [Migration('0001', CreateModel(indexed))]
    created(path, indexed, first)
    Database(path, Registry(indexed), migrations=first).create(indexed, code='A', kind='x')
    # Written before either ran: retire the kind, then drop it; the composite index goes with the field.
    target = Registry(party(kind=False))
    migrations = [*first, Migration('0002', RetireField('party', 'kind')), Migration('0003', DropField('party', 'kind'))]
    database = Database(path, target, migrations=migrations)
    database.migrate(migrations, allow_destructive=True)
    database.initialize()
    assert index_shape(database) == []
    database.create(target.models['party'], code='A')
    assert Database(path, target).plan(migrations).text().endswith(CURRENT)


# ---------- Seed data: RunData(..., seed=True) reaches a new instance ----------

def seed_units(session):
    units = session.registry.models['unit']
    for code in ('PCS', 'KG'):
        if not session.list(units, filters=[['code', 'eq', code]]):
            session.create(units, code=code)


def mark_existing(session):
    session.create(session.registry.models['unit'], code='OLD')


def unit_models():
    return Registry(model('Unit', code=Text(required=True, max_length=10)))


UNITS = [Migration('0001_unit', CreateModel(model('Unit', code=Text(required=True, max_length=10))), RunData(mark_existing)),
         Migration('0002_units', RunData(seed_units, seed=True))]


def unit_codes(database):
    return sorted(record.code for record in database.list(database.registry.models['unit']))


@pytest.mark.parametrize('start', ['migrate', 'startup', 'baseline'])
def test_seed_steps_reach_a_new_database(tmp_path, start):
    path = tmp_path / 'units.sqlite3'
    if start == 'baseline':
        Database(path, unit_models()).initialize()
    database = Database(path, unit_models(), migrations=UNITS)
    if start == 'startup':
        database.initialize()
        database.initialize()
    else:
        assert database.migrate(UNITS) == ['0001_unit', '0002_units']
    # The seed ran; the other data step, written for an older schema, did not.
    assert unit_codes(database) == ['KG', 'PCS']


def test_seed_steps_run_once_in_order_on_an_existing_database(tmp_path):
    path = tmp_path / 'existing.sqlite3'
    Database(path, unit_models(), migrations=UNITS[:1]).migrate(UNITS[:1])
    database = Database(path, unit_models(), migrations=UNITS[:1])
    assert unit_codes(database) == []
    database.create(database.registry.models['unit'], code='KG')
    # Upgrading runs the seed in sequence like any data step; it finds the KG the instance already has.
    assert database.migrate(UNITS) == ['0002_units']
    assert unit_codes(database) == ['KG', 'PCS']
    assert database.migrate(UNITS) == []
    Database(path, unit_models(), migrations=UNITS).initialize()
    assert unit_codes(database) == ['KG', 'PCS']


def test_seed_is_part_of_the_checksum_and_not_a_maintenance_step():
    assert Migration('a', RunData(seed_units)).checksum() != Migration('a', RunData(seed_units, seed=True)).checksum()
    # Migrations written before seed= keep their checksum.
    assert 'seed' not in RunData(seed_units).signature()
    assert describe(RunData(seed_units, seed=True)) == 'run seed step seed_units'
    with pytest.raises(SchemaError, match='seed'):
        RunData(seed_units, seed=True, maintenance=True).signature()
    with pytest.raises(SchemaError, match='RunData seed is True or False'):
        RunData(seed_units, seed=1).signature()


def test_exact_amounts_survive_alter_field_to_a_wider_scale(tmp_path):
    path = tmp_path / 'amounts.sqlite3'
    database = Database(path, leave_registry(Decimal(scale=1)), migrations=[])
    database.initialize()
    database.create(database.registry.models['leave'], days='1.5')
    migrations = [Migration('0001', AlterField('leave', 'days', Decimal(scale=3)))]
    widened = Database(path, leave_registry(Decimal(scale=3)), migrations=migrations)
    widened.migrate(migrations)
    assert [record.days for record in widened.list(widened.registry.models['leave'])] == [D('1.500')]
