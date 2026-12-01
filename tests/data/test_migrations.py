"""Explicit app migrations: applying, recording and refusing history, adoption of existing tables, and rollback."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest

from evlet import (AddField, AddIndex, AlterField, Boolean, CreateModel, Currency, Database, Decimal, Integer, Link, Migration,
                   Model, Registry, RenameField, SchemaError, Text)
from evlet.audit import COLUMNS as AUDIT_COLUMNS


def contact(**fields):
    """A Contact model; with no fields, the original one (a required name)."""
    return type('Contact', (Model,), fields or {'name': Text(required=True)})


def active_contact(**more):
    return contact(**{'name': Text(required=True), 'active': Boolean(default=True), **more})


ACTIVE = Migration('one', AddField('contact', 'active', Boolean(default=True)))


def original(path, *names):
    """A database with the original Contact and a record per name; returns the ids."""
    database = Database(path, Registry(contact()))
    database.initialize()
    ids = [database.create(database.registry.models['contact'], name=name).id for name in names]
    database.close()
    return ids


def columns(path, table='contact'):
    with sqlite3.connect(path) as connection:
        return [row[1] for row in connection.execute(f'PRAGMA table_info({table})')]


def recorded(path):
    with sqlite3.connect(path) as connection:
        return connection.execute('SELECT name FROM evlet_migrations ORDER BY position').fetchall()


def test_add_rename_and_index_keep_ids_and_links(tmp_path):
    old = contact()
    invoice = type('Invoice', (Model,), {'contact': Link(old, required=True), 'total': Currency(required=True)})
    path = tmp_path / 'migrations.sqlite3'
    database = Database(path, Registry(old, invoice))
    database.initialize()
    person = database.create(old, name="O'Reilly")
    bill = database.create(invoice, contact=person.id, total='123.45')
    new = contact(title=Text(required=True, index=True), active=Boolean(required=True, default=True))
    new_invoice = type('Invoice', (Model,), {'contact': Link(new, required=True), 'total': Currency(required=True)})
    target = Database(path, Registry(new, new_invoice))
    with pytest.raises(SchemaError):
        target.initialize()
    plan = [Migration('0001_contact', RenameField('contact', 'name', 'title'),
                      AddField('contact', 'active', Boolean(required=True, default=True)), AddIndex('contact', 'title'))]
    assert target.migrate(plan) == ['0001_contact']
    assert target.migrate(plan) == []
    target.initialize()
    assert target.get(new, person.id).title == "O'Reilly" and target.get(new, person.id).active is True
    assert target.related(target.get(new_invoice, bill.id), 'contact').id == person.id
    assert target.get(new_invoice, bill.id).to_dict()['total'] == '123.45'
    with sqlite3.connect(path) as connection:
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


@pytest.mark.parametrize('plan, model', [
    # A backfill that breaks a unique field.
    ([Migration('bad', AddField('contact', 'code', Text(required=True, unique=True), backfill='same'))],
     contact(name=Text(required=True), code=Text(required=True, unique=True))),
    # Several pending migrations, the second failing on duplicate names.
    ([ACTIVE, Migration('two', AddIndex('contact', 'name', unique=True))], active_contact(name=Text(required=True, unique=True))),
], ids=['backfill', 'batch'])
def test_a_failed_migration_rolls_back_schema_data_and_history(tmp_path, plan, model):
    path = tmp_path / 'rollback.sqlite3'
    original(path, 'Same', 'Same')
    with pytest.raises(SchemaError, match='rolled back'):
        Database(path, Registry(model)).migrate(plan)
    assert columns(path) == ['id', 'name', *AUDIT_COLUMNS]
    assert recorded(path) == []
    with sqlite3.connect(path) as connection:
        assert connection.execute('SELECT count(*) FROM contact').fetchone()[0] == 2
    Database(path, Registry(contact())).initialize()


def test_changed_history_and_unplanned_type_changes_are_refused(tmp_path):
    path = tmp_path / 'history.sqlite3'
    [kept] = original(path, 'Kept')
    target = Database(path, Registry(active_contact()))
    target.migrate([ACTIVE])
    for edited in ([], [Migration('one', AddField('contact', 'active', Boolean(default=False)))],
                   [Migration('other', AddField('contact', 'active', Boolean(default=True)))]):
        with pytest.raises(SchemaError):
            target.migrate(edited)
    with pytest.raises(SchemaError):
        Database(path, Registry(contact(name=Text(required=True, max_length=1), active=Boolean(default=True)))).migrate([ACTIVE])
    assert target.get(target.registry.models['contact'], kept).name == 'Kept'
    # A currency field that becomes a decimal would read its stored millionths at another scale.
    price = tmp_path / 'currency.sqlite3'
    old = type('Price', (Model,), {'amount': Currency()})
    database = Database(price, Registry(old))
    database.initialize()
    record = database.create(old, amount='123.45')
    new = type('Price', (Model,), {'amount': Decimal(scale=4, index=True)})
    with pytest.raises(SchemaError, match="price.amount: type is 'currency' after the migrations and 'decimal' in the models"):
        Database(price, Registry(new)).migrate([Migration('index', AddIndex('price', 'amount'))])
    assert database.get(old, record.id).to_dict()['amount'] == '123.45'


def test_startup_refuses_changed_or_incomplete_declared_history(tmp_path):
    path = tmp_path / 'declared.sqlite3'
    database = Database(path, Registry(active_contact()), migrations=[ACTIVE])
    database.initialize()
    record = database.create(database.registry.models['contact'], name='Keep')
    for plan in ([], [Migration('one', AddField('contact', 'active', Boolean(default=False)))],
                 [Migration('renamed', AddField('contact', 'active', Boolean(default=True)))], [ACTIVE, ACTIVE],
                 [ACTIVE, Migration('two', AddIndex('contact', 'name'))]):
        with pytest.raises(SchemaError):
            Database(path, Registry(active_contact()), migrations=plan).initialize()
    database.initialize()
    assert database.get(database.registry.models['contact'], record.id).name == 'Keep'
    assert recorded(path) == [('one',)]


def test_a_legacy_table_needs_its_original_models_first_and_fresh_databases_migrate(tmp_path):
    path = tmp_path / 'legacy.sqlite3'
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE contact (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)')
        connection.execute("INSERT INTO contact(name) VALUES ('Legacy')")
    new = active_contact()
    with pytest.raises(SchemaError, match='original models'):
        Database(path, Registry(new)).migrate([ACTIVE])
    Database(path, Registry(contact())).initialize()
    target = Database(path, Registry(new))
    target.migrate([ACTIVE])
    assert target.get(new, 1).name == 'Legacy'
    for name in ('fresh.sqlite3', 'initialized.sqlite3'):
        fresh = Database(tmp_path / name, Registry(new))
        if name.startswith('initialized'):
            fresh.initialize()
        assert fresh.migrate([ACTIVE]) == ['one'] and fresh.migrate([ACTIVE]) == []
        assert fresh.create(new, name='New').active is True


def test_concurrent_migration_runs_apply_once(tmp_path):
    path = tmp_path / 'concurrent.sqlite3'
    original(path)
    target = Database(path, Registry(active_contact()))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: target.migrate([ACTIVE]), range(2)))
    assert sorted(len(result) for result in results) == [0, 1]


def test_create_model_adds_a_table_linked_to_existing_rows(tmp_path):
    path = tmp_path / 'create.sqlite3'
    [record] = original(path, 'First')
    old = contact()
    note = type('Note', (Model,), {'contact': Link(old), 'message': Text()})
    target = Database(path, Registry(old, note))
    target.migrate([Migration('notes', CreateModel(note))])
    assert target.create(note, contact=record, message='Saved').contact == record


def test_a_backfill_keeps_quotes_and_refuses_nul(tmp_path):
    path = tmp_path / 'quoted.sqlite3'
    [kept] = original(path, 'Keep')
    new = contact(name=Text(required=True), notes=Text())
    value = "O'Reilly'); DROP TABLE contact;--"
    target = Database(path, Registry(new))
    with pytest.raises(SchemaError, match='NUL'):
        target.migrate([Migration('notes', AddField('contact', 'notes', Text(), backfill='a\x00b'))])
    target.migrate([Migration('notes', AddField('contact', 'notes', Text(), backfill=value))])
    assert target.get(new, kept).notes == value


@pytest.mark.parametrize('installation', ['upgraded', 'fresh', 'adopted', 'migrate'])
def test_the_next_migration_keeps_records_on_every_installation_path(tmp_path, installation):
    current = active_contact()
    following = active_contact(notes=Text())
    second = Migration('two', AddField('contact', 'notes', Text()))
    path = tmp_path / 'next.sqlite3'
    if installation == 'upgraded':
        [record] = original(path, 'Keep this record')
        Database(path, Registry(current)).migrate([ACTIVE])
    else:
        if installation == 'adopted':
            made = Database(path, Registry(current))
            made.initialize()
            record = made.create(current, name='Keep this record', active=False).id
        database = Database(path, Registry(current), migrations=[ACTIVE])
        database.migrate([ACTIVE]) if installation == 'migrate' else database.initialize()
        if installation != 'adopted':
            record = database.create(current, name='Keep this record', active=False).id
        database.initialize()
    target = Database(path, Registry(following), migrations=[ACTIVE, second])
    with pytest.raises(SchemaError, match='explicit migrations'):
        target.initialize()
    assert target.migrate([ACTIVE, second]) == ['two']
    target.initialize()
    assert target.migrate([ACTIVE, second]) == []
    saved = target.get(following, record)
    assert (saved.name, saved.active, saved.notes) == ('Keep this record', installation == 'upgraded', None)
    with sqlite3.connect(path) as connection:
        assert connection.execute('SELECT name, checksum FROM evlet_migrations ORDER BY position').fetchall() == [
            ('one', ACTIVE.checksum()), ('two', second.checksum())]


def test_baseline_adoption_validates_existing_rows_before_recording_history(tmp_path):
    path = tmp_path / 'invalid.sqlite3'
    database = Database(path, Registry(active_contact()))
    database.initialize()
    record = database.create(database.registry.models['contact'], name='Keep')
    with sqlite3.connect(path) as connection:
        connection.execute('UPDATE contact SET active = 2 WHERE id = ?', (record.id,))
    with pytest.raises(SchemaError, match='stored data fails validation'):
        Database(path, Registry(active_contact()), migrations=[ACTIVE]).initialize()
    assert recorded(path) == []
    with sqlite3.connect(path) as connection:
        assert connection.execute('SELECT active FROM contact').fetchone() == (2,)


# ---------- CreateModel(if_missing=True) ----------

def adopting(tmp_path):
    """A database made before the app adopted migrations: Contact exists, with a row."""
    path = tmp_path / 'adopt.sqlite3'
    [kept] = original(path, 'Kept')
    return path, kept


def test_create_model_if_missing_adopts_a_table_made_before_migrations(tmp_path):
    path, kept = adopting(tmp_path)
    new, note = active_contact(), type('Note', (Model,), {'text': Text(default='')})
    plain = [Migration('0001_contact', CreateModel(contact())), Migration('0002_active', AddField('contact', 'active', Boolean(default=True))),
             Migration('0003_note', CreateModel(note))]
    # A plain CreateModel of a table that is already there fails, pointing at the option.
    with pytest.raises(SchemaError, match=r'contact already exists in the schema; .*if_missing=True'):
        Database(path, Registry(new, note)).migrate(plain)
    history = [Migration('0001_contact', CreateModel(contact(), if_missing=True)), *plain[1:]]
    target = Database(path, Registry(new, note), migrations=history)
    assert target.migrate(history) == ['0001_contact', '0002_active', '0003_note']
    target.initialize()
    assert (target.get(new, kept).name, target.get(new, kept).active) == ('Kept', True)
    assert target.create(note, text='new').text == 'new'
    # On a fresh database the same history creates the table.
    fresh = Database(tmp_path / 'fresh.sqlite3', Registry(new, note), migrations=history)
    assert fresh.migrate(history) == ['0001_contact', '0002_active', '0003_note']
    assert fresh.create(new, name='New').active is True
    # The option is part of the checksum only when it is set, so existing histories keep theirs.
    assert 'if_missing' not in CreateModel(contact()).signature()
    assert CreateModel(contact(), if_missing=True).signature()['if_missing'] is True
    with pytest.raises(SchemaError, match='True or False'):
        CreateModel(contact(), if_missing='yes')


def test_create_model_if_missing_refuses_a_table_that_differs(tmp_path):
    path, _ = adopting(tmp_path)
    other = contact(name=Text(required=True, max_length=10))
    history = [Migration('0001_contact', CreateModel(other, if_missing=True)),
               Migration('0002_active', AddField('contact', 'active', Boolean(default=True)))]
    target = contact(name=Text(required=True, max_length=10), active=Boolean(default=True))
    with pytest.raises(SchemaError, match=r'CreateModel\(Contact, if_missing=True\): the existing contact differs .*\n  contact\.name'):
        Database(path, Registry(target)).migrate(history)
    # The saved schema can agree while the table itself does not: the table is checked too, and nothing is written.
    with sqlite3.connect(path) as connection:
        connection.execute('ALTER TABLE contact ADD COLUMN stray TEXT')
    history = [Migration('0001_contact', CreateModel(contact(), if_missing=True)), history[1]]
    with pytest.raises(SchemaError, match=r'if_missing=True\): the existing table cannot be adopted: contact: database columns differ'):
        Database(path, Registry(active_contact())).migrate(history)
    assert recorded(path) == [] and 'active' not in columns(path)


# ---------- AlterField and required ----------

def test_alter_field_changes_required_on_existing_rows(tmp_path):
    path = tmp_path / 'required.sqlite3'

    def make(registry, migrations=None):
        return Database(path, registry, migrations=migrations)
    plain = contact(name=Text(required=True), phone=Text(), visits=Integer())
    database = make(Registry(plain))
    database.initialize()
    empty = database.create(plain, name='No phone').id
    database.create(plain, name='Has phone', phone='+971 4 000 0000', visits=2)
    required = contact(name=Text(required=True), phone=Text(required=True), visits=Integer())
    # Rows with no value refuse the change, naming how many and the first; nothing is written.
    with pytest.raises(SchemaError, match=rf'contact.phone cannot become required: 1 record has no value, the first #{empty}\. Give AlterField a fill='):
        make(Registry(required)).migrate([Migration('0001_phone', AlterField('contact', 'phone', Text(required=True)))])
    database = make(Registry(plain))
    database.initialize()
    assert database.get(plain, empty).phone is None
    # A fill value goes into the rows with none, then the column refuses empty values.
    filled = [Migration('0001_phone', AlterField('contact', 'phone', Text(required=True), fill='unknown'))]
    target = make(Registry(required), filled)
    assert target.migrate(filled) == ['0001_phone']
    target.initialize()
    assert sorted(record.phone for record in target.list(required)) == ['+971 4 000 0000', 'unknown']
    with pytest.raises(Exception, match='(?i)not null|null value|constraint was violated'):
        with target.transaction() as tx:
            tx.connection.execute('UPDATE contact SET phone = NULL')
    # Making a field optional always works, here together with making another required.
    optional = contact(name=Text(), phone=Text(required=True), visits=Integer(required=True))
    history = [*filled, Migration('0002_optional', AlterField('contact', 'name', Text()),
                                  AlterField('contact', 'visits', Integer(required=True), fill=0))]
    target = make(Registry(optional), history)
    assert target.migrate(history) == ['0002_optional']
    target.initialize()
    assert target.create(optional, phone='1', visits=1).name is None and target.get(optional, empty).visits == 0
    # A fill must suit the field and only goes with required=True.
    for operation, message in ((AlterField('contact', 'phone', Text(required=True, max_length=3), fill='too long'), 'fill= is not valid'),
                               (AlterField('contact', 'phone', Text(), fill='x'), 'fill= is for making a field required')):
        with pytest.raises(SchemaError, match=message):
            operation.signature()
    # Without a fill the checksum is the one AlterField had before the option existed.
    assert 'fill' not in AlterField('contact', 'phone', Text(required=True)).signature()
    # The constraint changes are made in place and leave a consistent file.
    with sqlite3.connect(path) as connection:
        assert connection.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert {row[1]: row[3] for row in connection.execute('PRAGMA table_info(contact)')}.items() >= {'name': 0, 'phone': 1, 'visits': 1}.items()


def test_the_playground_migration_command_backs_up_then_migrates(tmp_path, monkeypatch, capsys):
    from examples.playground import migrate
    from examples.playground.app import create_app
    from examples.playground.models import Customer
    path = tmp_path / 'playground.sqlite3'
    legacy = migrate.legacy_registry()
    old = Database(path, legacy)
    old.initialize()
    preserved = old.create(legacy.models['customer'], name='Preserved')
    old.close()
    monkeypatch.setenv('EVLET_DATABASE', str(path))
    migrate.main()
    out = capsys.readouterr().out
    assert 'Backup:' in out and 'Applied:' in out
    backup, = tmp_path.glob('*.backup')
    assert Database(backup, legacy).get(legacy.models['customer'], preserved.id).name == 'Preserved'
    app = create_app()
    app.initialize()
    assert app.database.get(Customer, preserved.id).customer_name == 'Preserved'
    app.database.close()
