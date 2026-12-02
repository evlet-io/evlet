"""Explicit, atomic schema changes with validated data and history (docs/reference/migrations.md).

Database-specific steps go through the connection (docs/operations/database-adapters.md)."""

from dataclasses import dataclass
import copy
import hashlib
import json
import logging
import re

from . import model_keyed
from . import qb
from .adapter import Column, DatabaseError, TableDefinition
from .identity import add_id_guard
from .audit import COLUMNS as AUDIT_COLUMNS, add_columns as add_audit_columns, columns as audit_columns_of
from .fields import Field, Integer, Link, MAX_INTEGER, MISSING, Reference
from .identity import RecordId
from . import indexes as model_indexes, ledger as ledgers
from .models import identifier, storage_name
from .naming import declared_name, standard

logger = logging.getLogger(__name__)


class SchemaError(ValueError):
    pass


def link_target(field):
    """The storage name a Link points at; a migration may name its target table as a string."""
    return field.target if isinstance(field.target, str) else storage_name(field.target)


def field_columns(name, field):
    """The Columns of one field; most fields have one, a Reference has two. A Link column references its table."""
    for column, _ in field.columns(name):
        identifier(column)
    return [Column(column, sql_type, field.required, references=link_target(field) if isinstance(field, Link) else None)
            for column, sql_type in field.columns(name)]


def index_columns(name, field):
    """The columns an index on a field covers: one, or both columns of a Reference."""
    return tuple(column for column, _ in field.columns(name))


def stored_columns(columns, name):
    """The columns of a field as stored, from a table's column names: a Reference has <name>_model and <name>_id."""
    if name not in columns and {name + '_model', name + '_id'} <= set(columns):
        return (name + '_model', name + '_id')
    return (name,)


def index(connection, table, field, *, unique=False, columns=None):
    """An index on a field (or on `columns`), named evlet_<table>_<field>_unique or _index."""
    covered = columns or (field,)
    for name in (table, *covered):
        identifier(name)
    connection.create_index(table, f'evlet_{table}_{field}_{"unique" if unique else "index"}', tuple(covered), unique=unique)


def _sequence_index(connection, table, name, field):
    """The unique index of a Sequence: its scope fields and the number, for assigned numbers only."""
    connection.create_index(table, f'evlet_{table}_{name}_sequence', (*field.scope, name), unique=True, partial=name)


def _create(connection, table, model):
    """A table for a model, with the standard name and title columns unless the model declares `name`.

    A model with its own `name` predates those columns; framework step 0003 adds them later.
    A ledger model's table has the id and its declared columns only."""
    framework = not declared_name(model)
    fields = {name: field for name, field in model.__fields__.items() if framework or not standard(field)}
    identifier(table)
    columns = [column for name, field in fields.items() for column in field_columns(name, field)]
    if not ledgers.is_ledger(model):
        columns.extend(audit_columns_of())
    connection.create_table(table, columns)
    for name, field in fields.items():
        if field.index or field.unique:
            index(connection, table, name, unique=field.unique, columns=index_columns(name, field))
        if field.kind == 'sequence':
            _sequence_index(connection, table, name, field)
    for covered, unique in model.__indexes__:
        index(connection, table, '_'.join(covered), unique=unique, columns=covered)
    if ledgers.is_ledger(model) and model.__append_only__:
        ledgers.add_triggers(connection, table)
    add_id_guard(connection, table)


# The framework's own migration tables: the saved schema (one row) and the applied history.
SCHEMA = TableDefinition('evlet_schema', (Column('id', 'INTEGER', primary=True), Column('definition', 'TEXT', required=True)),
                         checks=(qb.eq('id', 1),))
HISTORY = TableDefinition('evlet_migrations', (Column('position', 'INTEGER', primary=True), Column('name', 'TEXT', required=True),
                                               Column('checksum', 'TEXT', required=True)), unique=(('name',),))
RETIRED = TableDefinition('evlet_retired_fields', (Column('model', 'TEXT', required=True), Column('name', 'TEXT', required=True),
                                                   Column('definition', 'TEXT', required=True)), primary_key=('model', 'name'))
model_keyed.register('evlet_retired_fields', 'model')


def _metadata(connection):
    connection.ensure_table(SCHEMA)
    connection.ensure_table(HISTORY)
    # Section rows of Tables declared with sections=True (evlet/sections.py); framework-owned, so no app migration.
    from .sections import create_store
    create_store(connection)


# This row records that a database's Currency amounts are at MONEY_SCALE; older ones at 2 are moved by money_scale().
MONEY = TableDefinition('evlet_money', (Column('id', 'INTEGER', primary=True), Column('scale', 'INTEGER', required=True)),
                        checks=(qb.eq('id', 1),))


def _currency_scale(definition, scale):
    """A saved definition (dict) with every Currency field at `scale`."""
    for model in definition.get('models', ()):
        for field in model.get('fields', ()):
            if field.get('type') == 'currency' and field.get('scale') is not None:
                field['scale'] = scale
    return definition


def upgraded_definition(saved):
    """A saved definition (JSON text) as it reads once its Currency amounts are at MONEY_SCALE."""
    from .currencies import MONEY_SCALE
    return json.dumps(_currency_scale(json.loads(saved), MONEY_SCALE), sort_keys=True, separators=(',', ':'))


def money_columns(connection, registry, saved):
    """[(table, column, scale, ledger)] of every stored Currency column, including Controls fields."""
    if saved is not None:
        models = [(model['name'], 'ledger' in model, [(field['name'], field.get('scale', 2)) for field in model['fields']
                                                      if field.get('type') == 'currency' and field.get('stored', True)])
                  for model in json.loads(saved)['models']]
    else:
        models = [(name, ledgers.is_ledger(model), [(key, 2) for key, field in app_fields(model).items() if field.kind == 'currency'])
                  for name, model in registry.models.items()]
    found = [(table, column, scale, ledger) for table, ledger, fields in models for column, scale in fields]
    if connection.table_exists('evlet_custom_fields'):
        ledger_names = {table for table, ledger, _ in models if ledger}
        for row in connection.run(qb.select('evlet_custom_fields', 'model', 'name', 'definition').order_by('model', 'name')):
            if json.loads(row[2]).get('type') == 'Currency':
                found.append((row[0], row[1], 2, row[0] in ledger_names))
    return found


def money_scale(connection, registry, saved, *, allow=True):
    """Move Currency amounts stored at 2 places to MONEY_SCALE, in the open transaction, with exact integers.

    Returns the saved definition as it now reads. `allow=False` refuses instead, so the move only happens
    in `evlet migrate`, after its backup. An amount that would overflow 64 bits names its record."""
    from .currencies import MONEY_SCALE
    connection.ensure_table(MONEY)
    row = connection.run(qb.select('evlet_money', 'scale').where(id=1)).one()
    if row is not None:
        if row[0] != MONEY_SCALE:
            raise SchemaError('This database stores amounts at another scale; install the Evlet release that wrote it')
        return saved
    tables = _tables(connection)
    columns = [item for item in money_columns(connection, registry, saved) if item[0] in tables and item[2] < MONEY_SCALE]
    if columns and not allow:
        raise SchemaError('Evlet now stores currency amounts at 6 decimal places and this database still has them at 2; '
                          'stop serving and run evlet migrate (it backs the database up first)')
    for table, column, scale, ledger in columns:
        factor = 10 ** (MONEY_SCALE - scale)
        limit = MAX_INTEGER // factor
        found = connection.run(qb.select(table, 'id').where(qb.or_(qb.gt(column, limit), qb.lt(column, -limit)))
                               .order_by('id').limit(1)).one()
        if found is not None:
            raise SchemaError(f'{table} #{RecordId(found[0])}: {column} is too large to keep at 6 decimal places; '
                              'the largest amount is 9,223,372,036,854.775807')
        triggers = ledger and ledgers.has_triggers(connection, table)
        if triggers:
            ledgers.drop_triggers(connection, table)
        connection.run(qb.update(table, **{column: qb.col(column) * factor}).where(qb.not_null(column)))
        if triggers:
            ledgers.add_triggers(connection, table)
    connection.run(qb.insert('evlet_money', id=1, scale=MONEY_SCALE))
    if saved is None:
        return None
    upgraded = upgraded_definition(saved)
    connection.run(qb.update('evlet_schema', definition=upgraded).where(id=1))
    return upgraded


def _moved(saved):
    return None if saved is None else (saved,)


def _definition(registry):
    return json.dumps(_normalized(registry.schema()), sort_keys=True, separators=(',', ':'))


def _comparable(schema):
    """A schema as migrations compare it: sorted, without `label` and Select `colors`, which store nothing."""
    schema = _normalized(schema)
    for model in schema['models']:
        model.pop('label', None)
        for field in model['fields']:
            field.pop('colors', None)
    return schema


def _same(saved, registry):
    """Whether a saved definition (JSON text) describes the same stored schema as the models."""
    return saved == _definition(registry) or _comparable(json.loads(saved)) == _comparable(registry.schema())


def changed_message(saved, registry, limit=12):
    """Why startup stops when the models differ from the stored schema: what differs, and the commands to run."""
    try:
        found = [text for _, _, text in differences(saved, registry.schema())]
    except Exception:  # Naming the differences is a courtesy; the refusal itself must not fail.
        found = []
    lines = ['Model definitions changed; run explicit migrations before startup.']
    lines += ['  ' + text.replace('after the migrations', 'in the database').replace('in the migrations', 'in the database')
              for text in found[:limit]]
    if len(found) > limit:
        lines.append(f'  ... and {len(found) - limit} more (evlet migrate INSTANCE --plan lists them all)')
    lines.append('Write the migration with: evlet makemigration APP --instance INSTANCE, review it, then apply it with: '
                 'evlet migrate INSTANCE (under evlet dev it can run while the dev server shows this error).')
    return '\n'.join(lines)


def _tables(connection):
    """The app's tables: every table but the framework's own."""
    return {name for name in connection.tables() if not name.startswith('evlet_')}


def app_fields(model):
    """Stored fields from the app files, without Controls' x_ fields and the framework's name and title."""
    return {key: field for key, field in model.__app_stored__.items() if not standard(field)}


def leftover_standard(model, nullable):
    """Unused name and title columns a row table kept from when it was a record table; left in place."""
    if 'evlet_position' not in model.__fields__:
        return set()
    return {key for key in ('name', 'title') if nullable.get(key) and key not in model.__fields__}


def audit_columns(table, names):
    """The record time columns (evlet/audit.py), which schema checks leave alone. Some but not all is an error."""
    present = set(AUDIT_COLUMNS) & set(names)
    if present and present != set(AUDIT_COLUMNS):
        raise SchemaError(f'{table}: the record time columns are incomplete; run evlet migrate')
    return present


def standard_fields(model):
    """The framework's name and title fields of a model, as {name: field}."""
    return {key: field for key, field in model.__app_stored__.items() if standard(field)}


def instance_columns(connection):
    """{table: {column}} of the instance fields Controls added, from evlet_custom_fields."""
    if not connection.table_exists('evlet_custom_fields'):
        return {}
    result = {}
    for row in connection.run(qb.select('evlet_custom_fields', 'model', 'name')):
        result.setdefault(row[0], set()).add(row[1])
    return result


def _check(connection, registry, *, rows=False):
    """Compare every model's table, read through the adapter's neutral TableShape, with the models."""
    added, retired = instance_columns(connection), retired_columns(connection)
    for name, model in registry.models.items():
        table = identifier(name)
        shape = connection.inspect(name)
        names = shape.names()
        ledger = ledgers.is_ledger(model)
        skip = added.get(name, set()) | {column for field in retired.get(name, ()) for column in stored_columns(names, field)} \
            | leftover_standard(model, {column.name: not column.required for column in shape.columns}) \
            | (set() if ledger else audit_columns(name, names))
        actual = {column.name: (column.type, column.required, column.primary) for column in shape.columns if column.name not in skip}
        # A table made before records had standard columns gets them from framework step 0003 (evlet migrate).
        framework = standard_fields(model)
        present = {key for key in framework if key in names}
        if present and present != set(framework):
            raise SchemaError(f'{name}: the standard name and title columns are incomplete; run evlet migrate')
        expected = {'id': ('INTEGER', False, True), **{
            column: (sql_type, field.required, False) for key, field in app_fields(model).items() for column, sql_type in field.columns(key)},
            **({key: ('TEXT', False, False) for key in framework} if present else {})}
        if actual != expected:
            raise SchemaError(f'{name}: database columns differ from models; run explicit migrations')
        links = {(column.name, column.references) for column in shape.columns if column.references and column.name not in skip}
        expected_links = {(key, storage_name(field.target)) for key, field in app_fields(model).items() if isinstance(field, Link)}
        if links != expected_links:
            raise SchemaError(f'{name}: foreign keys differ from models')
        unique, indexed, partial = set(), set(), set()
        for found in shape.indexes:
            if set(found.columns) & skip:
                continue
            if found.partial:
                if found.unique:
                    partial.add(found.columns)
                continue
            indexed.add(found.columns)
            if found.unique:
                unique.add(found.columns)
        if unique != {(key,) for key, field in model.__fields__.items() if field.unique and (key in present or not standard(field))} \
                | model_indexes.declared(model, unique=True):
            raise SchemaError(f'{name}: unique constraints differ from models')
        if any(index_columns(key, field) not in indexed for key, field in model.__fields__.items() if field.index) \
                or not model_indexes.declared(model) <= indexed:
            raise SchemaError(f'{name}: an explicit index migration is required')
        if ledger and ledgers.has_triggers(connection, name) != model.__append_only__:
            raise SchemaError(f'{name}: the append-only triggers differ from Meta.append_only; run explicit migrations')
        if any((*field.scope, key) not in partial for key, field in model.__fields__.items() if field.kind == 'sequence'):
            raise SchemaError(f'{name}: a Sequence field is missing its unique index')
        if rows:
            for row in connection.run(qb.select(name)):
                try:
                    model._from_row(row)
                except (ValueError, TypeError, OverflowError) as exc:
                    raise SchemaError(f'{name} #{RecordId(row["id"])}: stored data fails validation: {exc}') from exc
    if connection.broken_foreign_key() is not None:
        raise SchemaError('Stored data contains a broken foreign key')


def ledger_switch(saved, registry):
    """Refuse a saved model that a registry now declares with Meta.ledger switched on or off."""
    models = {model['name']: model for model in json.loads(saved)['models']}
    for name, model in registry.models.items():
        if name in models and ('ledger' in models[name]) != ledgers.is_ledger(model):
            raise SchemaError(f'{name}: switching an existing model to Meta.ledger = True, or back, is not supported in this '
                              'version; create a new ledger model and move the rows with a RunData step')


def ledger_tables(registry):
    """Storage names of the ledger models, whose tables have no record time columns."""
    return {name for name, model in registry.models.items() if ledgers.is_ledger(model)}


def _save_definition(connection, registry):
    definition = _definition(registry)
    connection.run(qb.insert('evlet_schema', id=1, definition=definition).on_conflict('id').do_update(definition=definition))


def _migration_plan(migrations):
    migrations = tuple(migrations)
    if len({item.name for item in migrations}) != len(migrations):
        raise SchemaError('Migration names must be unique')
    return migrations, [item.checksum() for item in migrations]


def _history(connection, migrations, checksums):
    history = connection.run(qb.select('evlet_migrations', 'name', 'checksum').order_by('position')).all()
    if len(history) > len(migrations) or any(
        row['name'] != migrations[i].name or row['checksum'] != checksums[i]
        for i, row in enumerate(history)
    ):
        raise SchemaError('Applied migration history was changed, removed, or reordered')
    return history


def initialize(database):
    plan = None if database.migrations is None else _migration_plan(database.migrations)
    with database.schema_transaction() as connection:
        tables = _tables(connection)
        _metadata(connection)
        saved = connection.run(qb.select('evlet_schema', 'definition').where(id=1)).one()
        saved = _moved(money_scale(connection, database.registry, saved and saved[0], allow=getattr(database, 'upgrade_money', True)))
        if saved:
            ledger_switch(saved[0], database.registry)
        if saved and not _same(saved[0], database.registry):
            raise SchemaError(changed_message(json.loads(saved[0]), database.registry))
        baseline = False
        if plan is not None:
            migrations, checksums = plan
            history = _history(connection, migrations, checksums)
            if history and len(history) != len(migrations):
                waiting = ', '.join(item.name for item in migrations[len(history):]) or 'none'
                raise SchemaError(f'Unapplied migration history; run explicit migrations before startup. Pending: {waiting}. '
                                  'Apply them with: evlet migrate INSTANCE (under evlet dev it can run while the dev server '
                                  'shows this error).')
            baseline = not history
        if not tables:
            for name, model in database.registry.models.items():
                _create(connection, name, model)
        _check(connection, database.registry, rows=not saved or baseline)
        if baseline:
            for i, migration in enumerate(migrations):
                connection.run(qb.insert('evlet_migrations', position=i + 1, name=migration.name, checksum=checksums[i]))
            # Starting records reach a new instance: its seed steps run on the tables just made (RunData seed=True).
            for migration in migrations:
                run_data(connection, database.registry, migration, seed_only=True)
        _save_definition(connection, database.registry)


@dataclass(frozen=True)
class AddField:
    table: str
    name: str
    field: Field
    backfill: object = MISSING

    def value(self):
        value = self.backfill if self.backfill is not MISSING else self.field.default
        if callable(value):
            raise SchemaError('Migration backfills must be fixed values')
        try:
            cleaned = self.field.clean(value)
        except ValueError as exc:
            raise SchemaError(str(exc)) from exc
        if isinstance(cleaned, str) and '\x00' in cleaned:
            raise SchemaError('Migration backfills cannot contain NUL characters')
        if self.field.kind == 'sequence' and cleaned is not None:
            raise SchemaError('Add a Sequence field without a backfill; number existing rows with sequences.backfill()')
        return cleaned

    def signature(self):
        identifier(self.table)
        identifier(self.name)
        return {'operation': 'add_field', 'table': self.table, 'name': self.name,
                'field': self.field.metadata(), 'backfill': self.field.serialize(self.value())}

    def apply(self, connection):
        values = self.field.to_columns(self.value())
        if isinstance(self.field, (Link, Reference)) and any(value is not None for value in values):
            raise SchemaError('Add nullable Link and Reference fields with a null backfill; required backfills are not supported')
        identifier(self.table)
        for column, value in zip(field_columns(self.name, self.field), values):
            connection.add_column(self.table, column, default=value)
        if self.field.unique or self.field.index:
            index(connection, self.table, self.name, unique=self.field.unique, columns=index_columns(self.name, self.field))
        if self.field.kind == 'sequence':
            _sequence_index(connection, self.table, self.name, self.field)


@dataclass(frozen=True)
class RenameField:
    table: str
    old_name: str
    new_name: str

    def signature(self):
        for name in (self.table, self.old_name, self.new_name):
            identifier(name)
        if self.old_name == 'id' or self.new_name == 'id':
            raise SchemaError('Record IDs cannot be renamed')
        return {'operation': 'rename_field', 'table': self.table, 'old_name': self.old_name, 'new_name': self.new_name}

    def apply(self, connection, columns=None):
        """columns: the table's column names (read from the database when not given)."""
        if columns is None:
            columns = set(connection.columns(self.table))
        # A Reference occupies <name>_model and <name>_id; rename both.
        pairs = [(self.old_name + suffix, self.new_name + suffix) for suffix in ('_model', '_id')] \
            if self.old_name not in columns and {self.old_name + '_model', self.old_name + '_id'} <= columns else [(self.old_name, self.new_name)]
        for old, new in pairs:
            identifier(old), identifier(new)
            connection.rename_column(self.table, old, new)


def rename_in_overrides(connection, table, model, old, new):
    """Rename a field in the Controls overrides that name it, after a RenameField.

    `model` is the class name Controls keys overrides by, or None when the table is gone. Conditions and
    templates written as text are not rewritten; Controls lists broken ones under Needs attention."""
    if not connection.table_exists('evlet_overrides'):
        return
    rename = lambda name: new if name == old else name
    changed = False
    for row in connection.run(qb.select('evlet_overrides', 'kind', 'key', 'value')).all():
        kind, key, text = row['kind'], row['key'], row['value']
        try:
            value = json.loads(text)
        except ValueError:
            continue
        target = key
        if model is None and kind != 'workspace':
            continue
        if kind == 'field' and key == f'{model}.{old}':
            target = f'{model}.{new}'
        elif kind == 'list' and key == model and isinstance(value, dict):
            if isinstance(value.get('columns'), list):
                value['columns'] = [rename(name) for name in value['columns']]
            if isinstance(value.get('sort'), str):
                descending = value['sort'].startswith('-')
                value['sort'] = ('-' if descending else '') + rename(value['sort'].removeprefix('-'))
            if 'list_tabs' in value:
                value['list_tabs'] = rename(value['list_tabs'])
        elif kind == 'layout' and key == model:
            sections = value.get('sections') if isinstance(value, dict) else value
            for section in sections if isinstance(sections, list) else ():
                for item in section.get('fields', ()) if isinstance(section, dict) else ():
                    if isinstance(item, dict) and item.get('name') == old:
                        item['name'] = new
            panel = value.get('panel') if isinstance(value, dict) else None
            if isinstance(panel, dict) and isinstance(panel.get('fields'), list):
                panel['fields'] = sorted(rename(name) for name in panel['fields'])
        elif kind == 'perm' and key.partition('|')[2] == model and isinstance(value, dict):
            for part in ('read', 'write'):
                if isinstance(value.get(part), list):
                    value[part] = [rename(name) for name in value[part]]
        elif kind == 'workspace' and isinstance(value, dict):
            for group in value.get('groups') or ():
                for item in group.get('items') or () if isinstance(group, dict) else ():
                    shortcut = item.get('shortcut') if isinstance(item, dict) else None
                    if isinstance(shortcut, dict) and shortcut.get('model') == table and 'filters' in shortcut:
                        shortcut['filters'] = renamed_filters(shortcut['filters'], old, new)
        updated = json.dumps(value, sort_keys=True)
        if target == key and updated == json.dumps(json.loads(text), sort_keys=True):
            continue
        if target != key:
            if connection.run(qb.select('evlet_overrides', 'key').where(kind=kind, key=target)).one() is not None:
                continue
            connection.run(qb.update('evlet_overrides', key=target).where(kind=kind, key=key))
        else:
            connection.run(qb.update('evlet_overrides', value=updated).where(kind=kind, key=key))
        changed = True
    if changed and connection.table_exists('evlet_config'):
        # Running servers read overrides again when the version moves.
        connection.run(qb.update('evlet_config', version=qb.col('version') + 1).where(id=1))


def renamed_filters(filters, old, new):
    """Shortcut filters with the field renamed: {"old": ..., "old__op": ...} keys and [old, op, value] conditions."""
    if isinstance(filters, dict):
        out = {}
        for key, value in filters.items():
            name, sep, operator = key.partition('__')
            out[(new + sep + operator) if name == old else key] = value
        return out
    if isinstance(filters, list):
        return [[new, *entry[1:]] if isinstance(entry, list) and entry and entry[0] == old else entry for entry in filters]
    return filters


@dataclass(frozen=True)
class AddIndex:
    """Index one field, or add a Meta.indexes entry when `field` is a tuple of field names (`id` allowed)."""
    table: str
    field: str | tuple
    unique: bool = False

    def composite(self):
        return isinstance(self.field, tuple)

    def signature(self):
        identifier(self.table)
        for name in (self.field if self.composite() else (self.field,)):
            identifier(name)
        if self.composite() and (not self.field or len(set(self.field)) != len(self.field)):
            raise SchemaError('AddIndex names distinct fields')
        return {'operation': 'add_index', 'table': self.table, 'field': list(self.field) if self.composite() else self.field,
                'unique': self.unique}

    def apply(self, connection, columns=None):
        """columns: the table's column names (read from the database when not given); a Reference indexes both of its columns."""
        if self.composite():
            index(connection, self.table, '_'.join(self.field), unique=self.unique, columns=self.field)
            return
        if columns is None:
            columns = set(connection.columns(self.table))
        index(connection, self.table, self.field, unique=self.unique, columns=stored_columns(columns, self.field))


@dataclass(frozen=True)
class DropIndex:
    """Undo an AddIndex: clear a field's `index` flag (or its `unique` flag, with unique=True), or remove a
    Meta.indexes entry (`field` is a tuple of field names). A changed index is a DropIndex and an AddIndex."""
    table: str
    field: str | tuple
    unique: bool = False

    def composite(self):
        return isinstance(self.field, tuple)

    def signature(self):
        identifier(self.table)
        for name in (self.field if self.composite() else (self.field,)):
            identifier(name)
        if self.composite() and (not self.field or len(set(self.field)) != len(self.field)):
            raise SchemaError('DropIndex names distinct fields')
        return {'operation': 'drop_index', 'table': self.table, 'field': list(self.field) if self.composite() else self.field,
                'unique': self.unique}

    def apply(self, connection, columns=None, current=None):
        """Drop the index over the same columns and uniqueness, found by shape since renames change names.

        `current` is the field or fields under their current names."""
        if columns is None:
            columns = set(connection.columns(self.table))
        field = self.field if current is None else current
        covered = field if self.composite() else stored_columns(columns, field)
        for found in connection.inspect(self.table).indexes:
            if tuple(found.columns) == tuple(covered) and bool(found.unique) == self.unique and not found.partial:
                connection.drop_index(found.name)


@dataclass(frozen=True)
class SetAppendOnly:
    """Turn Meta.append_only on or off for a ledger model: add or drop the triggers that refuse UPDATE and
    DELETE. Turning it on keeps the rows a table already has."""
    table: str
    enabled: bool

    def signature(self):
        identifier(self.table)
        if type(self.enabled) is not bool:
            raise SchemaError('SetAppendOnly enabled is True or False')
        return {'operation': 'set_append_only', 'table': self.table, 'enabled': self.enabled}

    def apply(self, connection):
        (ledgers.add_triggers if self.enabled else ledgers.drop_triggers)(connection, self.table)


@dataclass(frozen=True)
class CreateModel:
    """Add a model's table. With `if_missing=True` an existing table is checked against this definition and kept."""
    model: type
    if_missing: bool = False

    def __post_init__(self):
        if type(self.if_missing) is not bool:
            raise SchemaError('CreateModel if_missing must be True or False')

    def signature(self):
        ledger = ledgers.schema(self.model)
        return {'operation': 'create_model', 'name': storage_name(self.model),
                'fields': [field.metadata() for field in self.model.__fields__.values() if not standard(field)],
                **({'ledger': ledger} if ledger is not None else model_indexes.entry(self.model)),
                # Left out when False, so older migration checksums stay the same.
                **({'if_missing': True} if self.if_missing else {})}

    def entry(self):
        """The saved-schema entry this operation produces."""
        model = self.model
        entry = {'name': storage_name(model), 'label': model.__name__,
                 'fields': [field.metadata() for field in model.__fields__.values() if not standard(field)]}
        if ledgers.schema(model) is not None:
            entry['ledger'] = ledgers.schema(model)
        entry.update(model_indexes.entry(model))
        return entry

    def matches(self, saved):
        """Refuse a saved-schema entry for this model that differs from this definition (if_missing)."""
        lines = [text for _, _, text in differences({'models': [saved]}, {'models': [self.entry()]})]
        if not lines and _comparable({'models': [saved]}) != _comparable({'models': [self.entry()]}):
            lines = [f'{saved["name"]}: indexes or ledger options differ']
        if lines:
            raise SchemaError(f'CreateModel({self.model.__name__}, if_missing=True): the existing {saved["name"]} differs '
                              'from this definition, so it cannot be adopted:\n  ' + '\n  '.join(
                                  line.replace('after the migrations', 'in the database').replace('in the models', 'in CreateModel')
                                  for line in lines))

    def verify(self, connection):
        """Check the existing table against this definition."""
        from types import SimpleNamespace
        try:
            _check(connection, SimpleNamespace(models={storage_name(self.model): self.model}))
        except SchemaError as exc:
            raise SchemaError(f'CreateModel({self.model.__name__}, if_missing=True): the existing table cannot be adopted: {exc}') from None

    def apply(self, connection):
        table = storage_name(self.model)
        if self.if_missing and table in _tables(connection):
            self.verify(connection)
            return
        _create(connection, table, self.model)


@dataclass(frozen=True)
class AddTable:
    """Add an owned table (`Table(ChildClass)`) to an existing model.

    `parent` is the owner's storage name, `name` the Table attribute and `child` a frozen copy of the Child class."""
    parent: str
    name: str
    child: type
    storage_name: str = None
    owner_field: str = 'evlet_owner'

    def table(self):
        return self.storage_name or f'{self.parent}_{self.name}'

    def model(self):
        from .models import Child
        for name in (self.parent, self.name, self.table(), self.owner_field):
            identifier(name)
        if not isinstance(self.child, type) or not issubclass(self.child, Child) or self.child is Child:
            raise SchemaError('AddTable needs a Child subclass')
        if self.child.__tables__:
            raise SchemaError(f'{self.table()}: add a nested table with its own AddTable')
        if self.owner_field in self.child.__declared_fields__ or 'evlet_position' in self.child.__declared_fields__:
            raise SchemaError('Child owner and order fields are framework-managed')
        owner = type(self.parent, (), {'storage_name': self.parent})
        return type(self.child.__name__, (self.child,), {
            '__module__': self.child.__module__, 'storage_name': self.table(),
            self.owner_field: Link(owner, required=True, index=True, hidden=True, read_only=True),
            'evlet_position': Integer(required=True, default=0, hidden=True, read_only=True),
            '__internal_fields__': (self.owner_field, 'evlet_position'),
        })

    def signature(self):
        return {'operation': 'add_table', 'parent': self.parent, 'name': self.name, 'table': self.table(),
                'fields': [{**field.metadata(), 'name': key} for key, field in self.model().__app_stored__.items()]}

    def apply(self, connection):
        _create(connection, self.table(), self.model())


@dataclass(frozen=True)
class Recompute:
    """Recalculate stored calculated fields of existing rows with the current formulas.

    Runs after the batch's structural changes; any failure rolls back the batch.
    """
    table: str
    fields: tuple

    def __post_init__(self):
        if isinstance(self.fields, str) or not isinstance(self.fields, (tuple, list)) or not self.fields \
                or any(not isinstance(name, str) for name in self.fields) or len(set(self.fields)) != len(self.fields):
            raise ValueError('Recompute needs a model name and distinct field names')
        object.__setattr__(self, 'fields', tuple(self.fields))

    def signature(self):
        identifier(self.table)
        for name in self.fields:
            identifier(name)
        return {'operation': 'recompute', 'table': self.table, 'fields': list(self.fields)}

    def apply(self, connection):
        """No structural change; migrate() recalculates after the batch's other operations."""


def retired_columns(connection):
    """{table: {column}} of the fields RetireField took out of the models; their columns and data stay."""
    if not connection.table_exists('evlet_retired_fields'):
        return {}
    result = {}
    for row in connection.run(qb.select('evlet_retired_fields', 'model', 'name')):
        result.setdefault(row[0], set()).add(row[1])
    return result


def _retired_table(connection):
    connection.ensure_table(RETIRED)


@dataclass(frozen=True)
class RetireField:
    """Take a field out of the models and the API while keeping its column and stored values.

    The column becomes nullable and a retired Link loses its foreign key. DropField deletes it later."""
    table: str
    name: str

    def signature(self):
        identifier(self.table)
        identifier(self.name)
        if self.name == 'id':
            raise SchemaError('Record IDs cannot be retired')
        return {'operation': 'retire_field', 'table': self.table, 'name': self.name}

    def apply(self, connection, definition=None):
        for column in stored_columns(connection.columns(self.table), self.name):
            connection.set_required(self.table, column, False)
            connection.drop_reference(self.table, column)
        _retired_table(connection)
        connection.run(qb.insert('evlet_retired_fields', model=self.table, name=self.name,
                                 definition=json.dumps(definition or {}, sort_keys=True)))


@dataclass(frozen=True)
class DropField:
    """Delete the column and values of a retired field. Needs allow_destructive=True (`--allow-destructive`)."""
    table: str
    name: str

    def signature(self):
        identifier(self.table)
        identifier(self.name)
        return {'operation': 'drop_field', 'table': self.table, 'name': self.name}

    def _retired(self, connection):
        if self.name not in retired_columns(connection).get(self.table, set()):
            raise SchemaError(f'{self.table}.{self.name}: DropField needs a field an earlier migration retired')

    def apply(self, connection):
        self._retired(connection)
        columns = stored_columns(connection.columns(self.table), self.name)
        for found in connection.inspect(self.table).indexes:
            if set(found.columns) & set(columns):
                connection.drop_index(found.name)
        for column in columns:
            connection.set_required(self.table, column, False)
            connection.drop_column(self.table, column)
        connection.run(qb.delete('evlet_retired_fields').where(model=self.table, name=self.name))


def owned_tables(models, table):
    """The storage names of `table`'s Table rows in a saved schema ({name: entry}), nested ones too, deepest first.

    A row table has the framework's evlet_position field; its owner is its evlet_owner Link, or its one required,
    indexed Link when AddTable named the owner field."""
    found = []

    def owner(entry):
        fields = {field['name']: field for field in entry['fields']}
        if 'evlet_position' not in fields:
            return None
        if 'evlet_owner' in fields:
            return fields['evlet_owner'].get('target')
        links = [field for field in fields.values() if field['type'] == 'link' and field.get('required') and field.get('index')]
        return links[0].get('target') if len(links) == 1 else None

    def walk(parent):
        for name, entry in models.items():
            if name not in found and name != parent and owner(entry) == parent:
                walk(name)
                found.append(name)
    walk(table)
    return found


@dataclass(frozen=True)
class DeleteModel:
    """Delete a model in one step: its table, its Table row tables, their indexes, and every framework row keyed by
    its name (attachments, activity, comments, custom fields, sequences, overrides, ...; evlet/model_keyed.py).

    Needs allow_destructive=True (`--allow-destructive`). Refused while the app still defines the model or while
    another model links to it. Attachment files are deleted after the change is saved."""
    table: str

    def signature(self):
        identifier(self.table)
        return {'operation': 'delete_model', 'table': self.table}

    def apply(self, connection, plan=None):
        """`plan` is what _planned_definition worked out: {'tables', 'labels', 'references'}."""
        if plan is None:
            raise SchemaError(f'DeleteModel({self.table!r}) runs through migrate()')
        tables, labels = plan['tables'], plan['labels']
        names = set(tables)
        # A Reference (AnyLink) has no foreign key, so its stored values are checked here.
        for table, field in plan['references']:
            column = f'{field}_model'
            if column not in connection.columns(table):
                continue
            count = connection.run(qb.select(table, qb.count()).where(qb.in_(column, sorted(names)))).value()
            if count:
                raise SchemaError(f'{self.table}: {count} record{"s" if count != 1 else ""} of {table}.{field} still refer to it; '
                                  'clear them with a RunData step in an earlier migration')
        files = []
        if connection.table_exists('evlet_attachments') and 'storage_key' in connection.columns('evlet_attachments'):
            files = [tuple(row) for row in connection.run(
                qb.select('evlet_attachments', 'storage_kind', 'storage_key').where(qb.in_('model', sorted(names)), qb.not_null('storage_key')))]
        for entry in model_keyed.entries():
            entry.apply(connection, names, set(labels))
        for table in tables:  # Row tables first, then the model's own; a table's indexes and triggers go with it.
            if connection.table_exists(table):
                connection.drop_table(table)
        # A file another attachment still points at stays.
        kept = set()
        if files:
            kept = {row[0] for row in connection.run(
                qb.select('evlet_attachments', 'storage_key').where(qb.in_('storage_key', sorted({key for _, key in files}))))}
        from .controls import audit, ensure_schema
        ensure_schema(connection)
        audit(connection, 'cli', 'Models', self.table, f'Model {labels[-1]} deleted with its records, rows and attachments'
              + (f' (row tables {", ".join(tables[:-1])})' if len(tables) > 1 else ''))
        return [item for item in files if item[1] not in kept]


TEXTS = ('text', 'longtext')
DECIMALS = ('decimal', 'currency', 'percent')
# Properties AlterField may change; values are then checked row by row in the migration transaction.
# A State is stored as its Select; turning one into the other, or changing badge colours, moves no data.
ALTERABLE = {'type', 'scale', 'max_length', 'choices', 'minimum', 'maximum', 'required', 'state', 'colors'}


def conversion(table, name, old, new):
    """The factor stored values are multiplied by when `old` field metadata becomes `new`, or SchemaError
    when the change is not a safe conversion."""
    where = f'{table}.{name}'
    changed = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}
    if changed - ALTERABLE:
        raise SchemaError(f'{where}: AlterField cannot change {", ".join(sorted(changed - ALTERABLE))}')
    before, after = old['type'], new['type']
    if before == 'integer' and after in DECIMALS:
        return 10 ** new['scale']
    if before in DECIMALS and after in DECIMALS:
        if new['scale'] < old['scale']:
            raise SchemaError(f'{where}: AlterField can widen a decimal scale ({old["scale"]} to at least {old["scale"]}), not narrow it')
        return 10 ** (new['scale'] - old['scale'])
    if before == after or before in TEXTS and after in TEXTS:
        if 'max_length' in old and new.get('max_length', 0) < old['max_length']:
            raise SchemaError(f'{where}: AlterField can lengthen text ({old["max_length"]} or more), not shorten it')
        if 'choices' in old and not set(old['choices']) <= set(new.get('choices', ())):
            raise SchemaError(f'{where}: AlterField can add Select choices, not remove them')
        if before == after or not ({'scale', 'choices'} & changed):
            return 1
    raise SchemaError(f'{where}: AlterField cannot convert {before} to {after}; it supports Integer to Decimal, '
                      'wider decimal scales, longer text and added Select choices')


@dataclass(frozen=True)
class AlterField:
    """Change a field where every stored value converts safely: Integer to Decimal, a wider scale, longer
    text, added choices, new bounds. Each row is converted and validated.

    Making a field required needs a value in every row; `fill` is stored in the empty ones."""
    table: str
    name: str
    field: Field
    fill: object = None

    def signature(self):
        identifier(self.table)
        identifier(self.name)
        if len(self.field.columns(self.name)) != 1 or not self.field.stored:
            raise SchemaError('AlterField changes a stored field with one column')
        return {'operation': 'alter_field', 'table': self.table, 'name': self.name, 'field': self.field.metadata(),
                # Left out without a fill, so older migration checksums stay the same.
                **({'fill': self.fill_value()} if self.fill is not None else {})}

    def fill_value(self):
        """The fill as it is stored, after the field's own validation."""
        if not self.field.required:
            raise SchemaError(f'{self.table}.{self.name}: AlterField fill= is for making a field required')
        if isinstance(self.field, (Link, Reference)) or callable(self.fill):
            raise SchemaError(f'{self.table}.{self.name}: AlterField fill= takes a fixed value, not a Link or a function; '
                              'fill those rows with a RunData step in an earlier migration')
        try:
            value = self.field.to_storage(self.field.validate(self.fill))
        except (ValueError, TypeError) as exc:
            raise SchemaError(f'{self.table}.{self.name}: AlterField fill= is not valid: {exc}') from exc
        if isinstance(value, str) and '\x00' in value:
            raise SchemaError(f'{self.table}.{self.name}: AlterField fill= cannot contain NUL')
        return value

    def apply(self, connection, factor=1, was_required=None):
        table, column = self.table, self.name
        if was_required is None:
            was_required = self.field.required  # Called without the plan: leave the constraint as it is.
        # Values convert first, so a fill is stored at the new scale.
        if factor != 1:
            limit = MAX_INTEGER // factor
            row = connection.run(qb.select(table, 'id').where(qb.or_(qb.gt(column, limit), qb.lt(column, -limit)))
                                 .order_by('id').limit(1)).one()
            if row is not None:
                raise SchemaError(f'{self.table} #{RecordId(row[0])}.{self.name}: the value is too large for the new scale')
            connection.run(qb.update(table, **{column: qb.col(column) * factor}).where(qb.not_null(column)))
        if self.field.required and not was_required:
            if self.fill is not None:
                connection.run(qb.update(table, **{column: self.fill_value()}).where(qb.is_null(column)))
            empty = connection.run(qb.select(table, 'id').where(qb.is_null(column)).order_by('id').limit(1)).one()
            if empty is not None:
                count = connection.run(qb.select(table, qb.count()).where(qb.is_null(column))).value()
                raise SchemaError(f'{self.table}.{self.name} cannot become required: {count} record{"s have" if count != 1 else " has"} '
                                  f'no value, the first #{RecordId(empty[0])}. Give AlterField a fill= value, or fill them '
                                  'with a RunData step in an earlier migration')
            connection.set_required(self.table, self.name, True)
        elif was_required and not self.field.required:
            connection.set_required(self.table, self.name, False)
        # Every stored value must pass the new definition (bounds, length, choices), not only its type.
        after = 0
        while True:
            rows = connection.run(qb.select(table, 'id', column).where(qb.gt('id', after)).order_by('id').limit(1000)).all()
            if not rows:
                return
            for record_id, stored in rows:
                if stored is not None:
                    try:
                        self.field.validate(self.field.from_storage(stored))
                    except (ValueError, TypeError) as exc:
                        raise SchemaError(f'{self.table} #{RecordId(record_id)}.{self.name}: stored data fails validation: {exc}') from exc
            after = rows[-1][0]


@dataclass(frozen=True)
class RunData:
    """A trusted Python step that moves or fills values: function(session).

    Runs right after its migration's structural operations, in the migration transaction. Writes to locked
    or posted documents need `maintenance=True` and `--allow-maintenance`. The checksum covers the source.

    `seed=True` marks a step that creates starting records. New and baseline databases run only seed
    steps, against today's models, so a seed step must be idempotent."""
    function: object
    name: str = None
    maintenance: bool = False
    seed: bool = False

    def signature(self):
        import inspect
        if not callable(self.function):
            raise SchemaError('RunData needs a function')
        try:
            source = inspect.getsource(self.function)
        except (OSError, TypeError) as exc:
            raise SchemaError('RunData needs a function defined in a source file') from exc
        if type(self.maintenance) is not bool:
            raise SchemaError('RunData maintenance is True or False')
        if type(self.seed) is not bool:
            raise SchemaError('RunData seed is True or False')
        if self.seed and self.maintenance:
            raise SchemaError(f'RunData {self.label()}: a seed step creates starting records, so it cannot be a maintenance step')
        # Each flag is left out when off, so older migration checksums stay the same.
        return {'operation': 'run_data', 'name': self.label(), 'source': hashlib.sha256(source.encode()).hexdigest(),
                **({'maintenance': True} if self.maintenance else {}), **({'seed': True} if self.seed else {})}

    def label(self):
        return self.name or getattr(self.function, '__qualname__', 'step')

    def apply(self, connection):
        """No structural change; migrate() calls the function after its migration's other operations."""


class Applied(list):
    """The names of the migrations a migrate() call applied; `skipped` counts the records Recompute kept, and
    `posted` the posted records it changed when the run included them (`recompute_posted=True`). `files` holds
    (storage kind, key) of the attachment files whose rows DeleteModel deleted."""
    skipped = 0
    posted = 0
    files = ()


def _recompute(connection, registry, operations, versions, *, include_posted=False):
    """Run Recompute operations in order. Returns (records skipped, posted records changed).

    Released records are skipped unless `include_posted`. Changed records get a `recomputed` Activity entry."""
    from .database import Session
    from .calc import CalcError
    from .activity import recomputed
    session = Session(connection, registry)
    covered, skipped, changes = {}, set(), {}
    posted = set() if include_posted else None
    for operation in operations:
        model = registry.models.get(operation.table)
        if model is None:
            raise SchemaError(f'Unknown migration table: {operation.table}')
        for name in operation.fields:
            field = model.__declared_fields__.get(name)
            if field is None or field.compute is None or not field.stored:
                raise SchemaError(f'{operation.table}.{name}: Recompute needs a stored calculated field')
        plan = registry.plan_for(model)
        try:
            if plan is None:
                _recompute_legacy(session, model, operation, skipped, changes, posted)
            else:
                path = _recompute_finite(session, registry, plan, model, operation, skipped, changes, posted)
                covered.setdefault(registry.root_of(model), set()).update((path, name) for name in operation.fields)
        except (CalcError, ArithmeticError) as exc:
            raise SchemaError(f'Recompute {operation.table} failed: {exc}') from exc
    for root, done in covered.items():
        plan = registry.plans[root]
        stored = {(tuple(field['path']), field['field']) for field in plan['fields'] if field.get('kind') is None and field['stored']}
        if stored <= done and versions(connection):
            # Every stored result was recalculated, so the documents now match the active formulas; kept ones do not.
            kept = {record_id for model, record_id in skipped if model is root}
            ids = [record_id for (record_id,) in connection.run(qb.select(registry.name_for(root), 'id').order_by('id'))
                   if record_id not in kept]
            for start in range(0, len(ids), 500):
                part = ids[start:start + 500]
                connection.run(qb.update('evlet_calculation_versions', plan_hash=registry.formula_hashes[root])
                               .where(qb.in_('record_id', part), resource=registry.name_for(root)))
    changed_posted = sorted((key for key in changes if key in (posted or ())), key=lambda key: (registry.name_for(key[0]), key[1]))
    for key in changed_posted:
        changes[key]['posted'] = True
    recomputed(connection, registry, changes)
    if skipped:
        logger.info('Recompute kept the saved results of %d posted records', len(skipped))
    if changed_posted:
        from .controls import audit, ensure_schema
        ensure_schema(connection)
        names = ', '.join(sorted({registry.name_for(model) for model, _ in changed_posted}))
        count = len(changed_posted)
        audit(connection, 'cli', 'Records', names, f'Recompute changed {count} posted record{"s" if count != 1 else ""}, as asked')
        logger.warning('Recompute changed the saved results of %d posted records', count)
    return len(skipped), len(changed_posted)


def _skip(session, model, record, skipped, posted):
    """Whether Recompute leaves this root record alone. With `posted` (a set, when the run includes posted
    records), posted records are recalculated and collected there instead."""
    key = (model, record.id)
    if key in skipped:
        return True
    if posted is not None and key in posted:
        return False
    if _kept(session, model, record):
        if posted is None:
            skipped.add(key)
            return True
        posted.add(key)
    return False


def _kept(session, model, record):
    """Whether Recompute leaves a root record alone: it is released, so what @release posted keeps matching it."""
    return model.__state__ is not None and record._values.get(model.__state__) in model.__declared_fields__[model.__state__].releases


def _changed(changes, item, record, values):
    """Record old and new values in a `changed`-shaped entry; `item` is the root key, then (table, id) steps."""
    key, steps = item
    entry = changes.setdefault(key, {})
    for table, row_id in steps:
        updated = entry.setdefault('rows', {}).setdefault(table, {}).setdefault('updated', [])
        entry = next((row for row in updated if row['id'] == row_id), None) or updated.append({'id': row_id}) or updated[-1]
    fields = type(record).__declared_fields__
    entry.setdefault('fields', {}).update({name: {'old': fields[name].serialize(record._values.get(name)), 'new': fields[name].serialize(value)}
                                           for name, value in values.items()})


def _rows(session, model, record_id, child):
    # Every row in position order; owned tables may hold more rows than one list page.
    from .documents import owned_rows
    return owned_rows(session, child, [record_id]).get(record_id, ([], 0))[0]


def _recompute_finite(session, registry, plan, model, operation, skipped, changes, posted=None):
    from datetime import datetime, timezone
    from .calc import Document, Num, is_finite, to_decimal
    from .documents import fill_lookups, MESSAGES
    from .fields import Integer
    root = registry.root_of(model)
    owned = {child.model: child for child in registry.children}
    path, item = [], model
    while item in owned:
        path.insert(0, owned[item].name)
        item = owned[item].parent
    path = tuple(path)

    def data(record):
        definition = type(record)
        saved[definition, record.id] = record
        values = {name: record._values.get(name) for name, field in definition.__declared_fields__.items()
                  if field.stored and not is_finite(field) and name not in getattr(definition, '__internal_fields__', ())}
        values['id'], values['_key'] = record.id, str(record.id)
        children = {child.name: [data(row) for row in _rows(session, definition, record.id, child)]
                    for child in registry.children if child.parent is definition}
        if children:
            values['children'] = children
        return values
    today = datetime.now(timezone.utc).date().isoformat()
    for (record_id,) in session.connection.run(qb.select(registry.name_for(root), 'id').order_by('id')).all():
        record, saved = session.get(root, record_id), {}
        if _skip(session, root, record, skipped, posted):
            continue
        document = Document(plan, data(record), checked=True)
        if any(read[0] == 'today' for field in plan['fields'] for read in field['reads']):
            document.set_today(today)
        fill_lookups(registry, session, document)
        for row in list(document.rows.values()):
            if row.path != path:
                continue
            values = {}
            for name in operation.fields:
                result, field = document.results[row.handle, name], model.__declared_fields__[name]
                if result.state != 'ready':
                    raise SchemaError(f'{operation.table} #{row.id}.{name}: {result.code}: {MESSAGES.get(result.code, "The calculation failed")}')
                value = result.value
                if isinstance(value, Num):
                    value = int(to_decimal(value)) if isinstance(field, Integer) else to_decimal(value)
                try:
                    values[name] = None if value is None else field.validate(value)
                except ValueError as exc:
                    raise SchemaError(f'{operation.table} #{row.id}.{name}: {exc}') from exc
            # The results above read null for fields that do not apply; store them that way too.
            values.update({name: None for name, state in document.rule_states(row.handle).items() if not state['applies']})
            old = saved[model, row.id]
            values = {name: value for name, value in values.items() if old._values.get(name) != value}
            if values:
                _keep_release(session, root, record_id)
                _write(session, model, row.id, values)
                steps, parent = [], row
                while parent.parent is not None:
                    steps.insert(0, (parent.path[-1], parent.id))
                    parent = parent.parent
                _changed(changes, ((root, record_id), steps), old, values)
    return path


def _recompute_legacy(session, model, operation, skipped, changes, posted=None):
    from .documents import Draft
    from .reactivity import evaluate, graph, round_field
    if model.__tables__ or model.__sources__ or any(field.query is not None for field in model.__declared_fields__.values()) \
            or any(child.model is model for child in session.registry.children):
        raise SchemaError(f'{operation.table}: Recompute supports string formulas only on models without tables or queries')
    nodes, order = graph(session.registry, model)
    for (record_id,) in session.connection.run(qb.select(session.registry.name_for(model), 'id').order_by('id')).all():
        record = session.get(model, record_id)
        if _skip(session, model, record, skipped, posted):
            continue
        draft = Draft(model, dict(record._values), record_id=record_id)
        for key in order:
            field = model.__declared_fields__.get(key)
            if field is not None and field.compute is not None:
                try:
                    value = round_field(field, evaluate(nodes[key]['compute'], draft.read), draft.read)
                    draft._values[key] = None if value is None else field.validate(value)
                except (ValueError, ArithmeticError, TypeError) as exc:
                    raise SchemaError(f'{operation.table} #{record_id}.{key}: {exc}') from exc
        values = {name: draft._values[name] for name in operation.fields if draft._values[name] != record._values.get(name)}
        if values:
            _keep_release(session, model, record_id)
            _write(session, model, record_id, values)
            _changed(changes, ((model, record_id), []), record, values)


def _keep_release(session, model, record_id):
    """Before Recompute changes a released document, keep its release's content (evlet/statemanager.py)."""
    from .framework import _saved
    from .statemanager import keep, releasing, tree
    if releasing(model):
        keep(session.connection, session.registry, model, record_id, tree(_saved(session, session.registry, model, record_id)), 'engine')


def _write(session, model, record_id, values):
    from .database import storage_columns
    names, stored = storage_columns(model, values, values)
    session.connection.run(qb.update(session.registry.name_for(model), **dict(zip(names, stored))).where(id=record_id))


OPERATIONS = (AddField, RenameField, AddIndex, DropIndex, CreateModel, AddTable, RetireField, DropField, AlterField, RunData, Recompute,
              SetAppendOnly, DeleteModel)


class Migration:
    def __init__(self, name, *operations):
        if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9_]+', name) or not operations:
            raise ValueError('A migration needs a name and at least one operation')
        if any(not isinstance(op, OPERATIONS) for op in operations):
            raise ValueError('Unsupported migration operation')
        self.name, self.operations = name, operations

    def checksum(self):
        # Currency scale is the framework's, not the migration's, so it checksums as 2 and applied histories keep matching.
        signatures = [_stable(op.signature()) for op in self.operations]
        value = json.dumps(signatures, sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(value.encode()).hexdigest()


def _stable(value):
    """A signature with every Currency field's scale written as 2 (see Migration.checksum)."""
    if isinstance(value, dict):
        value = {key: _stable(item) for key, item in value.items()}
        if value.get('type') == 'currency' and value.get('scale') is not None:
            value['scale'] = 2
        return value
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


def _declared_earlier(applied, operation):
    """Whether an applied migration made the index a DropIndex removes (AddIndex, CreateModel or AddTable)."""
    for migration in applied:
        for earlier in migration.operations:
            if isinstance(earlier, AddIndex):
                if (earlier.table, earlier.field, earlier.unique) == (operation.table, operation.field, operation.unique):
                    return True
            elif isinstance(earlier, (CreateModel, AddTable)):
                model = earlier.model() if isinstance(earlier, AddTable) else earlier.model
                if storage_name(model) != operation.table:
                    continue
                if operation.composite():
                    if (operation.field, operation.unique) in getattr(model, '__indexes__', ()):
                        return True
                else:
                    field = model.__fields__.get(operation.field)
                    if field is not None and field.metadata().get('unique' if operation.unique else 'index'):
                        return True
    return False


def _planned_definition(saved, pending, steps=None, applied=()):
    """The schema the pending migrations produce from a saved definition.

    `steps`, when given, collects what applying needs per operation. `applied` are the migrations already run."""
    schema = copy.deepcopy(json.loads(saved))
    models = {model['name']: model for model in schema['models']}
    steps = {} if steps is None else steps
    # {table: {old name: current name}} from every RenameField, so a DropIndex by an old name finds the column.
    # `first` keeps old names a later AddField reused, for composite DropIndex lookups.
    renames, first = {}, {}

    def renamed(operation):
        table, history = renames.setdefault(operation.table, {}), first.setdefault(operation.table, {})
        if isinstance(operation, RenameField):
            for names in (table, history):
                for old, current in list(names.items()):
                    if current == operation.old_name:
                        names[old] = operation.new_name
            table[operation.old_name] = operation.new_name
            history.setdefault(operation.old_name, operation.new_name)  # The first field under that name.
        elif isinstance(operation, AddField):
            table.pop(operation.name, None)  # A field added under an old name is that field, not the renamed one.
    for migration in applied:
        for operation in migration.operations:
            if isinstance(operation, (RenameField, AddField)):
                renamed(operation)
    for migration in pending:
        retired = set()  # Fields this migration retires; a later one may drop them after its data steps ran.
        for operation in migration.operations:
            if isinstance(operation, RunData):
                continue
            if isinstance(operation, (CreateModel, AddTable)):
                model = operation.model() if isinstance(operation, AddTable) else operation.model
                name = storage_name(model)
                if name in models and isinstance(operation, CreateModel) and operation.if_missing:
                    operation.matches(models[name])
                    continue
                if name in models:
                    raise SchemaError(f'{name} already exists in the schema'
                                      + ('; for a table made before the app adopted migrations, use CreateModel(..., if_missing=True)'
                                         if isinstance(operation, CreateModel) else ''))
                if isinstance(operation, AddTable) and operation.parent not in models:
                    raise SchemaError(f'AddTable {name}: unknown parent model {operation.parent}')
                models[name] = {'name': name, 'label': model.__name__,
                                'fields': [field.metadata() for field in model.__fields__.values() if not standard(field)]}
                if ledgers.schema(model) is not None:
                    models[name]['ledger'] = ledgers.schema(model)
                models[name].update(model_indexes.entry(model))
                continue
            if isinstance(operation, DeleteModel):
                steps[id(operation)] = _deleted(models, operation.table)
                continue
            if operation.table not in models:
                raise SchemaError(f'Unknown migration table: {operation.table}')
            fields = {field['name']: field for field in models[operation.table]['fields']}
            ledger = models[operation.table].get('ledger')
            # migrate() lifts the append-only guard around a schema change only; changing recorded rows stays refused.
            if ledger is not None and ledger['append_only'] and (isinstance(operation, DropField)
                                                                 or isinstance(operation, AlterField) and operation.fill is not None):
                raise SchemaError(f'{operation.table} is append only, so {type(operation).__name__}'
                                  f'{" with fill=" if isinstance(operation, AlterField) else ""} cannot change its stored '
                                  'rows; turn it off first with SetAppendOnly in an earlier migration')
            if isinstance(operation, SetAppendOnly):
                if ledger is None:
                    raise SchemaError(f'{operation.table}: SetAppendOnly is for ledger models (Meta.ledger = True)')
                ledger['append_only'] = operation.enabled
                continue
            if isinstance(operation, AddIndex) and operation.composite():
                if set(operation.field) - set(fields) - {'id'}:
                    raise SchemaError('Index field does not exist')
                entries = ledger['indexes'] if ledger is not None else models[operation.table].setdefault('indexes', [])
                if any(tuple(item['fields']) == operation.field for item in entries):
                    raise SchemaError(f'{operation.table}: the index {operation.field} already exists')
                entries.append({'fields': list(operation.field), 'unique': operation.unique})
                continue
            if isinstance(operation, (RenameField, AddField)):
                renamed(operation)
            if isinstance(operation, DropIndex):
                current = renames.get(operation.table, {})
                steps[id(operation)] = tuple(current.get(name, name) for name in operation.field) if operation.composite() \
                    else current.get(operation.field, operation.field)
            if isinstance(operation, DropIndex) and operation.composite():
                entries = model_indexes.saved(models[operation.table])
                # By the given names or the current ones (older saved schemas may hold old names).
                names = {operation.field, steps[id(operation)]}

                def keep(names):
                    return [item for item in entries if not (tuple(item['fields']) in names and item['unique'] == operation.unique)]
                kept = keep(names)
                if len(kept) == len(entries):
                    # A later AddField reused an old name: the index is the one made under the names given, renamed since.
                    history = first.get(operation.table, {})
                    made = tuple(history.get(name, name) for name in operation.field)
                    if len(keep({made})) < len(entries):
                        steps[id(operation)], kept = made, keep({made})
                if len(kept) == len(entries) and not _declared_earlier(applied, operation):
                    raise SchemaError(f'{operation.table}: there is no {"unique " if operation.unique else ""}index '
                                      f'{operation.field} to drop')
                entries[:] = kept
                continue
            if isinstance(operation, AddField):
                if operation.name in fields or operation.name == 'id':
                    raise SchemaError('Added field already exists or is reserved')
                fields[operation.name] = {**operation.field.metadata(), 'name': operation.name}
            elif isinstance(operation, RenameField):
                if operation.old_name not in fields or operation.new_name in fields:
                    raise SchemaError('Rename source is missing or destination exists')
                fields = {operation.new_name if key == operation.old_name else key:
                          {**field, 'name': operation.new_name} if key == operation.old_name else field
                          for key, field in fields.items()}
                # The database renames the column inside its indexes; Meta.indexes entries follow it.
                for entry in model_indexes.saved(models[operation.table]):
                    entry['fields'] = [operation.new_name if name == operation.old_name else name for name in entry['fields']]
                # A Sequence's scope names fields; its counters key the scope by values, not names.
                for field in fields.values():
                    if 'scope' in field:
                        field['scope'] = [operation.new_name if name == operation.old_name else name for name in field['scope']]
            elif isinstance(operation, RetireField):
                if operation.name not in fields:
                    raise SchemaError(f'{operation.table}.{operation.name}: RetireField names a field that does not exist')
                if any(operation.name in field.get('scope', ()) for field in fields.values()):
                    raise SchemaError(f'{operation.table}.{operation.name}: a Sequence scope uses this field; it cannot be retired')
                steps[id(operation)] = fields.pop(operation.name)
                retired.add((operation.table, operation.name))
            elif isinstance(operation, DropField):
                if operation.name in fields:
                    raise SchemaError(f'{operation.table}.{operation.name}: retire the field with RetireField before DropField')
                if (operation.table, operation.name) in retired:
                    raise SchemaError(f'{operation.table}.{operation.name}: drop a retired field in a later migration, '
                                      'after its data was checked')
                # Its column goes, so every Meta.indexes entry that covers it goes too (apply drops the indexes).
                entries = model_indexes.saved(models[operation.table])
                entries[:] = [item for item in entries if operation.name not in item['fields']]
            elif isinstance(operation, AlterField):
                if operation.name not in fields:
                    raise SchemaError(f'{operation.table}.{operation.name}: AlterField names a field that does not exist')
                new = {**operation.field.metadata(), 'name': operation.name}
                steps[id(operation)] = (conversion(operation.table, operation.name, fields[operation.name], new),
                                        bool(fields[operation.name].get('required')))
                fields[operation.name] = new
            elif isinstance(operation, AddIndex):
                if operation.field not in fields:
                    raise SchemaError('Index field does not exist')
                fields[operation.field]['unique' if operation.unique else 'index'] = True
            elif isinstance(operation, DropIndex):
                flag = 'unique' if operation.unique else 'index'
                if not fields.get(operation.field, {}).get(flag) and not _declared_earlier(applied, operation):
                    raise SchemaError(f'{operation.table}.{operation.field}: there is no {"unique " if operation.unique else ""}'
                                      'index to drop')
                if operation.field in fields:
                    fields[operation.field][flag] = False
            elif isinstance(operation, Recompute):
                if set(operation.fields) - set(fields):
                    raise SchemaError('Recompute names a field that does not exist')
            models[operation.table]['fields'] = list(fields.values())
    schema['models'] = list(models.values())
    return schema


def _deleted(models, table):
    """Take a model and its Table row tables out of a planned schema ({name: entry}) for DeleteModel; returns what
    applying needs. Refuses while another model links to them or while one is an append-only ledger."""
    if table not in models:
        raise SchemaError(f'DeleteModel: {table} is not in the schema')
    tables = [*owned_tables(models, table), table]
    for name in tables:
        ledger = models[name].get('ledger')
        if ledger is not None and ledger['append_only']:
            raise SchemaError(f'{name} is append only, so DeleteModel cannot delete its rows; turn it off first with '
                              'SetAppendOnly in an earlier migration')
    links = sorted(f'{name}.{field["name"]}' for name, entry in models.items() if name not in tables
                   for field in entry['fields'] if field['type'] == 'link' and field.get('target') in tables)
    if links:
        raise SchemaError(f'{table}: DeleteModel is refused while other fields link to it ({", ".join(links)}); '
                          'retire those fields with RetireField first')
    plan = {'tables': tables, 'labels': [models[name].get('label', name) for name in tables],
            'references': [(name, field['name']) for name, entry in models.items() if name not in tables
                           for field in entry['fields'] if field['type'] == 'reference']}
    for name in tables:
        del models[name]
    return plan


def differences(planned, current):
    """Field-by-field differences between the schema the migrations produce and the current models.

    Each item is (model, field or None, text); `text` names what differs, for errors and `--plan`."""
    planned, current = _comparable(planned), _comparable(current)
    before = {model['name']: {field['name']: field for field in model['fields']} for model in planned['models']}
    after = {model['name']: {field['name']: field for field in model['fields']} for model in current['models']}
    result = []
    for name in sorted(before.keys() | after.keys()):
        if name not in before:
            result.append((name, None, f'{name}: model is in the models but not in the migrations'))
            continue
        if name not in after:
            result.append((name, None, f'{name}: model is in the migrations but not in the models'))
            continue
        old, new = before[name], after[name]
        for field in sorted(old.keys() | new.keys()):
            if field not in old:
                result.append((name, field, f'{name}.{field}: field is in the models but not in the migrations'))
            elif field not in new:
                result.append((name, field, f'{name}.{field}: field is in the migrations but not in the models'))
            else:
                for key in sorted(old[field].keys() | new[field].keys()):
                    if old[field].get(key) != new[field].get(key):
                        result.append((name, field, f'{name}.{field}: {key} is {old[field].get(key)!r} after the migrations '
                                                    f'and {new[field].get(key)!r} in the models'))
    return result + option_differences(planned, current)


def option_differences(planned, current):
    """(model, None, text) items for ledger options and Meta.indexes that differ between two comparable schemas."""
    before = {model['name']: model for model in planned['models']}
    after = {model['name']: model for model in current['models']}
    result = []
    for name in sorted(before.keys() & after.keys()):
        old, new = before[name], after[name]
        if ('ledger' in old) != ('ledger' in new):
            continue  # ledger_switch refuses it.
        if 'ledger' in old and old['ledger']['append_only'] != new['ledger']['append_only']:
            result.append((name, None, f'{name}: append_only is {old["ledger"]["append_only"]!r} after the migrations and '
                                       f'{new["ledger"]["append_only"]!r} in the models (SetAppendOnly)'))
        was, now = model_indexes.of(model_indexes.saved(old)), model_indexes.of(model_indexes.saved(new))
        if was != now:
            result.append((name, None, f'{name}: Meta.indexes differ: {sorted(was)} after the migrations and '
                                       f'{sorted(now)} in the models (DropIndex and AddIndex with a tuple of fields)'))
    return result


def mismatch(planned, current):
    """The error for migrations that do not produce the current models, listing each difference."""
    lines = [text for _, _, text in differences(planned, current)]
    return SchemaError('Migrations do not match model changes:\n  ' + '\n  '.join(lines)
                       + '\nRun `evlet migrate <instance> --plan` (or database.plan(migrations)) for the operations to add')


def recomputes(migrations):
    return [operation for migration in migrations for operation in migration.operations if isinstance(operation, Recompute)]


def _normalized(schema):
    schema = copy.deepcopy(schema)
    schema['models'].sort(key=lambda model: model['name'])
    for model in schema['models']:
        model['fields'].sort(key=lambda field: field['name'])
        if 'ledger' in model:
            model['ledger']['indexes'].sort(key=lambda item: (item['fields'], item['unique']))
        if not model.get('indexes', True):
            del model['indexes']  # An empty list is the same as none.
        if 'indexes' in model:
            model['indexes'].sort(key=lambda item: (item['fields'], item['unique']))
    return schema


def destructive(migrations, allow_destructive):
    """Refuse DropField and DeleteModel unless the caller allowed deleting stored data."""
    found = sorted({type(operation).__name__ for migration in migrations for operation in migration.operations
                    if isinstance(operation, (DropField, DeleteModel))})
    if found and not allow_destructive:
        raise SchemaError(f'{" and ".join(found)} delete{"s" if len(found) == 1 else ""} stored data; back the database up and '
                          'migrate with allow_destructive=True (evlet migrate --allow-destructive keeps a backup)')


def still_defined(migrations, registry):
    """Refuse DeleteModel of a model, or of one of its Table row models, that the app still defines."""
    for migration in migrations:
        for operation in migration.operations:
            if isinstance(operation, DeleteModel) and operation.table in registry.models:
                raise SchemaError(f'{operation.table}: DeleteModel is refused while the app still defines the model '
                                  f'({registry.models[operation.table].__name__}); remove the class and its registration first')


# Operations allowed on an append-only table with its guard lifted. DropField and AlterField(fill=) stay refused.
LIFTED = (RenameField, RetireField, AlterField)


def step_arguments(operation, steps):
    """What _planned_definition worked out for applying an operation: AlterField's factor and whether the field
    was required, RetireField's field."""
    if isinstance(operation, AlterField):
        return steps[id(operation)]
    if isinstance(operation, DropIndex):
        return None, steps[id(operation)]
    return (steps[id(operation)],) if isinstance(operation, (RetireField, DeleteModel)) else ()


def maintenance_steps(migrations, allow_maintenance):
    """Refuse RunData(maintenance=True) unless the caller allowed writes to locked and posted records."""
    named = [f'{migration.name}: {operation.label()}' for migration in migrations for operation in migration.operations
             if isinstance(operation, RunData) and operation.maintenance]
    if named and not allow_maintenance:
        raise SchemaError('These data steps write confirmed, tracked or posted records (' + ', '.join(named) + '); review them, '
                          'then migrate with allow_maintenance=True (evlet migrate --allow-maintenance)')


def run_data(connection, registry, migration, *, seed_only=False):
    """Call one migration's RunData steps in order with a trusted session. `seed_only` runs seed steps only."""
    from .database import Session
    for operation in migration.operations:
        if not isinstance(operation, RunData) or seed_only and not operation.seed:
            continue
        session = Session(connection, registry)
        try:
            if operation.maintenance:
                with session.maintenance():
                    operation.function(session)
            else:
                operation.function(session)
        except SchemaError:
            raise
        except Exception as exc:
            raise SchemaError(f'{migration.name}: RunData {operation.label()} failed: {exc}') from exc
        if operation.maintenance:
            from .controls import audit, ensure_schema
            ensure_schema(connection)
            audit(connection, 'cli', 'Records', migration.name,
                  f'Data step {operation.label()} ran with access to confirmed, tracked and posted records, as asked')
            logger.warning('Data step %s of %s ran with maintenance access', operation.label(), migration.name)


def migrate(database, migrations, *, recompute_posted=False, allow_destructive=False, allow_maintenance=False, new_apps=(),
            storage=None):
    """Apply pending migrations in one transaction.

    recompute_posted, allow_destructive and allow_maintenance match the evlet migrate flags. `storage` (a
    LocalFileStorage) deletes the files of attachments DeleteModel removed, after the commit; without it they are
    left in `Applied.files` as (storage kind, key) for the caller. `new_apps` holds
    (tables, migration names) per newly installed app: its tables come from the models and its migrations
    are recorded without running (seed steps still run)."""
    migrations, checksums = _migration_plan(migrations)
    with database.schema_transaction() as connection:
        try:
            fresh = not _tables(connection)
            _metadata(connection)
            history = _history(connection, migrations, checksums)
            saved = connection.run(qb.select('evlet_schema', 'definition').where(id=1)).one()
            # Amounts move to 6 places before any app step reads or writes them (an explicit migration, after evlet migrate's backup).
            saved = _moved(money_scale(connection, database.registry, saved and saved[0]))
            # The Activity tables get their names (framework step 0016_activity) before an app step writes an entry.
            from .activity import rename_legacy
            rename_legacy(connection)
            if not fresh and not saved:
                raise SchemaError('Initialize the legacy database with its original models before migrating')
            pending = migrations[len(history):]
            steps, files = {}, []
            if saved:
                ledger_switch(saved[0], database.registry)
            created, adopted = _new_apps(saved and saved[0], history, pending, database.registry, new_apps)
            # Before the baseline check: a database that matches models still defining the model would otherwise
            # record the DeleteModel without running it.
            still_defined([item for item in pending if item.name not in adopted], database.registry)
            if saved and (history or not _same(saved[0], database.registry)):
                planned = _planned_definition(saved[0], [item for item in pending if item.name not in adopted], steps,
                                              migrations[:len(history)])
                if created:
                    planned['models'].extend(model for model in database.registry.schema()['models'] if model['name'] in created)
                if _comparable(planned) != _comparable(database.registry.schema()):
                    raise mismatch(planned, database.registry.schema())
                running = [item for item in pending if item.name not in adopted]
                destructive(running, allow_destructive)
                maintenance_steps(running, allow_maintenance)
            # A database initialized from current models already has the target schema; adopt it as the baseline.
            baseline = not history and saved and _same(saved[0], database.registry)
            if fresh:
                for name, model in database.registry.models.items():
                    _create(connection, name, model)
            pending = migrations[len(history):]
            if not pending and not created and saved and not _same(saved[0], database.registry):
                raise SchemaError('Changed model definitions require a new migration')
            if not fresh:
                # Session fills the record time columns, so tables get them before any step runs.
                for table in sorted(_tables(connection) - ledger_tables(database.registry)):
                    add_audit_columns(connection, table)
            # A newly installed app gets today's tables, as on a first install, before any step writes to them.
            for table in sorted(created):
                _create(connection, table, database.registry.models[table])
            for position, migration in enumerate(pending, len(history) + 1):
                if not fresh and not baseline and migration.name not in adopted:
                    for operation in migration.operations:
                        # A schema change of an append-only table runs with its guard lifted, in this transaction only.
                        lifted = isinstance(operation, LIFTED) and connection.table_exists(operation.table) \
                            and ledgers.has_triggers(connection, operation.table)
                        if lifted:
                            ledgers.drop_triggers(connection, operation.table)
                        result = operation.apply(connection, *step_arguments(operation, steps))
                        if isinstance(operation, DeleteModel):
                            files.extend(result)
                        if lifted:
                            ledgers.add_triggers(connection, operation.table)
                        if isinstance(operation, RenameField):
                            renamed = database.registry.models.get(operation.table)
                            rename_in_overrides(connection, operation.table, renamed.__name__ if renamed is not None else None,
                                                operation.old_name, operation.new_name)
                    run_data(connection, database.registry, migration)
                else:
                    # A new or baseline database already has today's tables: only its seed steps run (RunData seed=True).
                    run_data(connection, database.registry, migration, seed_only=True)
                connection.run(qb.insert('evlet_migrations', position=position, name=migration.name, checksum=checksums[position - 1]))
            applied = Applied(item.name for item in pending)
            applied.files = tuple(files)
            if not fresh and not baseline:
                applied.skipped, applied.posted = _recompute(connection, database.registry,
                    recomputes([item for item in pending if item.name not in adopted]), lambda db: db.table_exists('evlet_calculation_versions'),
                    include_posted=recompute_posted)
            # End with the standard name and title columns (step 0003 does this when no app migration runs).
            from .naming import add_columns, fill_titles
            for table, model in database.registry.models.items():
                add_columns(connection, table, model)
                fill_titles(connection, table, model)
                # A rebuilt table loses its triggers; every table refuses id changes again (evlet/identity.py).
                add_id_guard(connection, table)
            _check(connection, database.registry, rows=True)
            _save_definition(connection, database.registry)
        except (DatabaseError, ValueError, TypeError) as exc:
            if isinstance(exc, SchemaError):
                raise
            raise SchemaError(f'Migration rolled back: {exc}') from exc
    # The database change is saved: only now go the files of the attachments DeleteModel deleted.
    if storage is not None and applied.files:
        storage.discard(applied.files)
    return applied


def _new_apps(saved, history, pending, registry, new_apps):
    """Tables to create and migrations to record without running, for apps new to an existing database."""
    if not saved:
        return frozenset(), frozenset()
    existing = {model['name'] for model in json.loads(saved)['models']}
    ran = {row['name'] for row in history}
    waiting = {item.name for item in pending}
    created, adopted = set(), set()
    for tables, names in new_apps:
        tables, names = set(tables), set(names)
        if not tables or tables & existing or names & ran or not names <= waiting or not tables <= registry.models.keys():
            continue
        created |= tables
        adopted |= names
    return frozenset(created), frozenset(adopted)


@dataclass(frozen=True)
class MigrationPlan:
    """What `migrate()` would do, worked out without writing.

    `state` is "fresh", "baseline" or "upgrade". `differences` are (model, field, text) items the migrations
    still miss, `suggestion` Python covering what can be inferred, `planned` the schema they produce."""
    state: str
    pending: tuple
    differences: tuple
    suggestion: str
    planned: dict = None

    def text(self, suggestion=True):
        lines = []
        if self.pending:
            verb = 'to record without running' if self.state != 'upgrade' else 'to apply'
            lines.append(f'Pending migrations ({verb}):')
            for migration in self.pending:
                lines.append(f'  {migration.name}')
                lines.extend(f'    {describe(operation)}' for operation in migration.operations)
        else:
            lines.append('Pending migrations: none')
        if not self.differences:
            lines.append('The migrations produce the current models.' if self.state == 'upgrade'
                         else 'The database is created or adopted from the current models.')
            return '\n'.join(lines)
        lines.append('Differences between the migrations and the models:')
        lines.extend(f'  {text}' for _, _, text in self.differences)
        if suggestion and self.suggestion:
            lines.append('Suggested migration (review it; fill in any ...):')
            lines.extend(('    ' + line).rstrip() for line in self.suggestion.splitlines())
        return '\n'.join(lines)


def describe(operation):
    """One line naming what an operation changes."""
    if isinstance(operation, CreateModel):
        return f'create model {storage_name(operation.model)}' + (', or check and keep its existing table' if operation.if_missing else '')
    if isinstance(operation, AddTable):
        return f'add table {operation.table()} to {operation.parent} as {operation.name}'
    if isinstance(operation, AddField):
        return f'add field {operation.table}.{operation.name} ({operation.field.kind})'
    if isinstance(operation, RenameField):
        return f'rename field {operation.table}.{operation.old_name} to {operation.new_name}'
    if isinstance(operation, AddIndex):
        if operation.composite():
            return f'add {"unique " if operation.unique else ""}index on {operation.table} ({", ".join(operation.field)})'
        return f'add {"unique " if operation.unique else ""}index on {operation.table}.{operation.field}'
    if isinstance(operation, DropIndex):
        if operation.composite():
            return f'drop {"unique " if operation.unique else ""}index on {operation.table} ({", ".join(operation.field)})'
        return f'drop {"unique " if operation.unique else ""}index on {operation.table}.{operation.field}'
    if isinstance(operation, SetAppendOnly):
        return f'turn append only {"on" if operation.enabled else "off"} for {operation.table}'
    if isinstance(operation, Recompute):
        return f'recompute {operation.table}: {", ".join(operation.fields)}'
    if isinstance(operation, RetireField):
        return f'retire field {operation.table}.{operation.name} (column and values kept)'
    if isinstance(operation, DropField):
        return f'drop field {operation.table}.{operation.name} (deletes its column and values)'
    if isinstance(operation, DeleteModel):
        return f'delete model {operation.table} (deletes its records, Table rows, attachments and history)'
    if isinstance(operation, AlterField):
        return f'alter field {operation.table}.{operation.name} to {operation.field.kind}' + (
            f', filling empty values with {operation.fill!r}' if operation.fill is not None else '')
    if isinstance(operation, RunData) and operation.seed:
        return f'run seed step {operation.label()}'
    if isinstance(operation, RunData):
        return f'run data step {operation.name or getattr(operation.function, "__qualname__", "")}'
    return type(operation).__name__


# Field arguments that shape the stored schema or a backfill; the rest (labels, rules) do not matter to a migration.
SHAPE = ('required', 'unique', 'index', 'max_length', 'minimum', 'maximum', 'scale', 'currency', 'default', 'choices')


# The comment makemigration writes on a line it could not finish; evlet refuses to load a migration that still has it.
UNFINISHED = '# copy what ... stands for from models.py'


def field_code(field):
    """(Python for a frozen copy of a field, class names it uses). A frozen copy keeps only what is stored."""
    from . import __all__ as exported
    from .controls_export import UNKNOWN, call
    from .declarations import State
    if isinstance(field, State):
        # Steps and the default are what a State stores; its rules, labels and colours are behaviour, not schema.
        steps = ', '.join(f'State.Step({step.key!r}' + (', final=True' if step.final else '') + ')' for step in field.steps.values())
        options = {key: value for key, value in field.arguments[1].items() if key in ('index', 'max_length')}
        if field.default != next(iter(field.steps)):
            options['default'] = field.default
        return call('State', (), options).replace('State(', f'State({steps}' + (', ' if options else ''), 1), {'State'}
    args, kwargs = field.arguments
    if isinstance(field, Link):
        args = (link_target(field), *args[1:]) if args else args
        kwargs = {**kwargs, **({'target': link_target(field)} if 'target' in kwargs else {})}
    small = {key: value for key, value in kwargs.items() if key in SHAPE
             and not (key == 'default' and (callable(value) or value is MISSING or type(value).__name__ == '_CurrentUser'))}
    try:
        copy_ = type(field)(*args, **small)
        same = {**copy_.metadata(), 'name': field.name} == field.metadata()
    except (TypeError, ValueError):
        same = False
    code = call(type(field).__name__, args, small if same else kwargs)
    names = {type(field).__name__}
    if UNKNOWN in code or type(field).__name__ not in exported:
        code += '  ' + UNFINISHED
    return code, names


def _frozen_class(model, base, fields, storage=None):
    """Source for a frozen model class holding copies of `fields`; returns (lines, class names used)."""
    names = {base}
    lines = [f'class {model.__name__}({base}):']
    if storage:
        lines.append(f'    storage_name = {storage!r}')
    for key, field in fields.items():
        if getattr(field, 'engine_timestamp', None):
            continue  # Meta.timestamps below adds it.
        code, used = field_code(field)
        names |= used
        lines.append(f'    {key} = {code}')
    if ledgers.is_ledger(model):
        # The ledger options shape the table, so the frozen class keeps them; activity and period do not.
        lines += ['', '    class Meta:', '        ledger = True']
        if model.__append_only__:
            lines.append('        append_only = True')
        if model.__timestamps__:
            lines.append(f'        timestamps = {model.__timestamps__!r}')
    if model.__indexes__:
        # Meta.indexes shape the table too.
        if not ledgers.is_ledger(model):
            lines += ['', '    class Meta:']
        entries = [repr(covered) if not unique else f'({covered!r}, {{"unique": True}})' for covered, unique in model.__indexes__]
        lines.append(f'        indexes = [{", ".join(entries)}]')
    if len(lines) == 1:
        lines.append('    pass')
    return lines, names


def suggest(registry, planned, name='0002_changes', tables=None):
    """Python for one migration from the differences between `planned` and the models.

    Removed fields become RetireField, removed models DeleteModel (with a warning), safe type changes AlterField; the rest become comments to resolve
    by hand. `tables` limits it to those storage names."""
    before = {model['name']: {field['name']: field for field in model['fields']} for model in _comparable(planned)['models']}
    after = {model['name']: {field['name']: field for field in model['fields']} for model in _comparable(registry.schema())['models']}
    children = {storage_name(child.model): child for child in registry.children}
    names, classes, operations, notes, drops = {'Migration'}, [], [], [], []
    for table, model in registry.models.items():
        if table in before or tables is not None and table not in tables:
            continue
        child = children.get(table)
        if child is None:
            storage = table if table != model.__name__.lower() else None
            lines, used = _frozen_class(model, 'Model', dict(app_fields(model)), storage)
            operations.append(f'CreateModel({model.__name__})')
            names |= used | {'CreateModel'}
        else:
            internal = getattr(model, '__internal_fields__', ())
            lines, used = _frozen_class(model, 'Child', {key: field for key, field in model.__app_stored__.items() if key not in internal})
            parent = registry.name_for(child.parent)
            options = (f', storage_name={table!r}' if table != f'{parent}_{child.name}' else '') + \
                (f', owner_field={child.link!r}' if child.link != 'evlet_owner' else '')
            operations.append(f'AddTable({parent!r}, {child.name!r}, {model.__name__}{options})')
            names |= used | {'AddTable'}
        classes.append('\n'.join(lines))
    planned_entries = {model['name']: model for model in _comparable(planned)['models']}
    removed_tables = [table for table in sorted(before) if table not in after]
    # A removed model's Table rows go with it, so only the outermost removed table gets a DeleteModel.
    owned = {name for table in removed_tables for name in owned_tables(planned_entries, table)}
    for table in sorted(before):
        if tables is not None and table not in tables:
            continue
        if table not in after:
            if table not in owned:
                operations.append(f'DeleteModel({table!r})')
                names.add('DeleteModel')
                rows = owned_tables(planned_entries, table)
                notes.append(f'# WARNING {table}: DeleteModel deletes the model\'s records'
                             + (f', its Table rows ({", ".join(rows)})' if rows else '')
                             + ', attachments, activity, comments and settings for good. It needs '
                             '`evlet migrate --allow-destructive`, which backs the database up first.')
            continue
        old, new = before[table], after[table]
        added, removed = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
        shape = lambda field: {key: value for key, value in field.items() if key != 'name'}
        if len(added) == len(removed) == 1 and shape(new[added[0]]) == shape(old[removed[0]]):
            operations.append(f'RenameField({table!r}, {removed[0]!r}, {added[0]!r})')
            names.add('RenameField')
            added, removed = [], []
        model = registry.models[table]
        for key in added:
            field = model.__app_stored__[key]
            code, used = field_code(field)
            default = field.default
            backfill = ''
            if field.required and (default is MISSING or callable(default) or type(default).__name__ == '_CurrentUser'):
                backfill = ', backfill=...'
                notes.append(f'# {table}.{key}: set backfill= to the value existing rows get')
            comment = ''
            if '  #' in code:
                code, comment = code.split('  #', 1)
                comment = '  #' + comment
            operations.append(f'AddField({table!r}, {key!r}, {code}{backfill}){comment}')
            names |= used | {'AddField'}
        for key in removed:
            operations.append(f'RetireField({table!r}, {key!r})')
            names.add('RetireField')
            notes.append(f'# {table}.{key}: RetireField keeps the column and its values; to move them into new fields, '
                         'add a RunData step')
        for key in sorted(old.keys() & new.keys()):
            changed = {item for item in old[key].keys() | new[key].keys() if old[key].get(item) != new[key].get(item)}
            for flag in sorted(changed & {'index', 'unique'}):
                unique = ', unique=True)' if flag == 'unique' else ')'
                if new[key].get(flag):
                    operations.append(f'AddIndex({table!r}, {key!r}{unique}')
                    names.add('AddIndex')
                else:
                    drops.append(f'DropIndex({table!r}, {key!r}{unique}')
                    names.add('DropIndex')
            changed -= {'index', 'unique'}
            if changed:
                try:
                    # The index operations above already bring the flags in line.
                    conversion(table, key, {**old[key], 'index': new[key].get('index'), 'unique': new[key].get('unique')}, new[key])
                except SchemaError as exc:
                    notes.append(f'# {exc}')
                    continue
                code, used = field_code(model.__app_stored__[key])
                if new[key].get('required') and not old[key].get('required'):
                    notes.append(f'# {table}.{key} becomes required: add fill=... to its AlterField if some records have no value')
                operations.append(f'AlterField({table!r}, {key!r}, {code})')
                names |= used | {'AlterField'}
    planned_models = {model['name']: model for model in _comparable(planned)['models']}
    for table, model in registry.models.items():
        old = planned_models.get(table)
        if old is None or ('ledger' in old) != ledgers.is_ledger(model) or tables is not None and table not in tables:
            continue
        if ledgers.is_ledger(model) and old['ledger']['append_only'] != model.__append_only__:
            operations.append(f'SetAppendOnly({table!r}, {model.__append_only__!r})')
            names.add('SetAppendOnly')
        was = model_indexes.of(model_indexes.saved(old))
        for covered, unique in sorted(was - set(model.__indexes__)):
            drops.append(f'DropIndex({table!r}, {covered!r}' + (', unique=True)' if unique else ')'))
            names.add('DropIndex')
        for covered, unique in sorted(set(model.__indexes__) - was):
            operations.append(f'AddIndex({table!r}, {covered!r}' + (', unique=True)' if unique else ')'))
            names.add('AddIndex')
    # Drops come first, so a changed index (or a new one over the same fields) is dropped before it is added.
    operations = drops + operations
    if not operations and not notes:
        return ''
    parts = [f'from evlet import {", ".join(sorted(names))}', *classes]
    body = ''.join(f'\n    {operation},' for operation in operations)
    parts.append(f'migration = Migration(\n    {name!r},{body}\n)' if operations else '')
    return '\n\n\n'.join(part for part in parts if part) + ('\n\n' + '\n'.join(notes) if notes else '') + '\n'


def plan_from(saved, history, migrations, registry, *, tables=True):
    """The MigrationPlan for a database with a saved definition (JSON text or None), its applied history
    rows (name, checksum) and whether it has app tables."""
    migrations, checksums = _migration_plan(migrations)
    if len(history) > len(migrations) or any(
            row[0] != migrations[i].name or row[1] != checksums[i] for i, row in enumerate(history)):
        raise SchemaError('Applied migration history was changed, removed, or reordered')
    pending = migrations[len(history):]
    if saved is None:
        if tables:
            raise SchemaError('Initialize the legacy database with its original models before migrating')
        return MigrationPlan('fresh', pending, (), '')
    if not history and _same(saved, registry):
        return MigrationPlan('baseline', pending, (), '')
    planned = _planned_definition(saved, pending, applied=migrations[:len(history)])
    found = tuple(differences(planned, registry.schema()))
    if not found and not pending and not _same(saved, registry):
        found = (('', None, 'Changed model definitions require a new migration'),)
    number = len(migrations) + 1
    return MigrationPlan('upgrade', pending, found, suggest(registry, planned, f'{number:04d}_changes') if found else '', planned)


def plan(database, migrations):
    """What migrate(database, migrations) would do. Reads the database read-only and writes nothing."""
    with database.read_only() as connection:
        if connection is None:
            return plan_from(None, [], migrations, database.registry, tables=False)
        exists = connection.table_exists
        saved = connection.run(qb.select('evlet_schema', 'definition').where(id=1)).one() if exists('evlet_schema') else None
        if saved and not exists('evlet_money'):
            saved = (upgraded_definition(saved[0]),)  # migrate() moves the amounts to 6 places first
        history = connection.run(qb.select('evlet_migrations', 'name', 'checksum').order_by('position')).all() \
            if exists('evlet_migrations') else []
        return plan_from(saved and saved[0], history, migrations, database.registry, tables=bool(_tables(connection)))
