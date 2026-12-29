"""Versioned framework schema: ordered, checksummed steps that `evlet migrate` runs.

Additive framework tables are created at startup; a change that can lose or rewrite data is a step here. Steps
run only inside `evlet migrate`, and serving refuses until they are applied. See docs/guides/upgrade-an-app.md.
"""

from dataclasses import dataclass
from hashlib import sha256
from importlib import metadata
import json
import time

from . import qb
from .adapter import Column, TableDefinition
from .migrations import SchemaError


@dataclass(frozen=True)
class FrameworkStep:
    """One framework schema change. A released step never changes; a correction is a new step.

    `run(connection)` receives the open migration transaction. Steps run before the startup tables exist, so a
    step creates any table it writes to; leave `run` out for a step that only records startup schema. The
    checksum covers the name, summary and function name, not its source.
    """

    name: str
    summary: str
    run: object = None
    # A step that reads the app's models gets the registry as a second argument.
    registry: bool = False

    def checksum(self):
        # The module part is fixed, not self.run.__module__: stored checksums must not change when this file moves.
        target = None if self.run is None else f'evlet.framework.{self.run.__qualname__}'
        return sha256(json.dumps({'name': self.name, 'summary': self.summary, 'run': target}, sort_keys=True).encode()).hexdigest()


def _tool_calls(connection):
    from .tools import ensure_calls
    ensure_calls(connection)
    if connection.table_exists('evlet_mcp_calls'):
        if connection.table_exists('evlet_mcp_clients'):
            calls = (qb.select(qb.table('evlet_mcp_calls', 'k'), 'k.at', 'm.user_id', qb.value('mcp'), 'm.client_name', 'k.client_id',
                               'k.tool', 'k.model', 'k.kind', 'k.outcome')
                     .join('evlet_mcp_clients', qb.eq('m.id', qb.col('k.client_id')), alias='m').order_by('k.id'))
            connection.run(qb.insert_rows_from('evlet_tool_calls', ('at', 'user_id', 'origin', 'client', 'client_id', 'tool', 'model',
                                                                    'kind', 'outcome'), calls))
        connection.drop_table('evlet_mcp_calls')


def _record_names(connection, registry):
    """Give every record table the standard name and title columns (evlet/naming.py) and fill empty titles.

    `name` stays empty for existing rows; an app fills them itself (evlet.sequences.backfill or RunData).
    """
    from .naming import add_columns, fill_titles
    for table, model in registry.models.items():
        add_columns(connection, table, model)
        fill_titles(connection, table, model)


def _record_times(connection, registry):
    """Give every record table the created and modified columns (evlet/audit.py), filled from the record's
    Activity, else from the time in its id."""
    from .audit import add_columns
    for table, model in registry.models.items():
        if not getattr(model, '__ledger__', False):  # Ledger tables have no record times (evlet/ledger.py).
            add_columns(connection, table)


def _unsaved_changes(connection):
    """The table of unsaved changes people leave on saved records (evlet/unsaved.py)."""
    from .unsaved import ensure
    # It refers to evlet_users; on a new database startup creates both, users first.
    if connection.table_exists('evlet_users'):
        ensure(connection)


def _fixed_ids(connection, registry):
    """Make the database refuse an UPDATE that changes a model table's id (evlet/identity.py)."""
    from .identity import add_id_guard
    for table in registry.models:
        if connection.table_exists(table):
            add_id_guard(connection, table)


def _administrator(connection):
    """Add the built-in Administrator (evlet/auth.py), with no password, where it is missing.

    Also renames an Administrator account to admin; refuses when another account named admin is not an active
    admin. A new database gets the Administrator at startup instead."""
    from .auth import ensure_administrator
    if connection.table_exists('evlet_users'):
        ensure_administrator(connection)


def _state_manager(connection, registry):
    """Add the state manager's columns to the activity table (then evlet_journal) and create evlet_releases.

    Lets evlet_overrides take the kinds "state" and "rule", turns confirmable revisions into releases and
    lifecycle states into State values, and gives every record in a release step without one a v0 release."""
    import json
    from .database import Session
    from .activity import SCALAR_COLUMNS, stored_table
    from .statemanager import digest, ensure_releases, releasing, store, tree, versioned
    entries = stored_table(connection)
    if connection.table_exists(entries):
        present = connection.columns(entries)
        for column in SCALAR_COLUMNS:
            if column.name not in present:
                connection.add_column(entries, column)
    ensure_releases(connection)
    # The overrides table takes the new kinds "state" and "rule" (Controls widens an older table's check).
    if connection.table_exists('evlet_overrides'):
        from .controls import ensure_schema
        ensure_schema(connection)
    lost = set()
    if connection.table_exists('evlet_document_lifecycle'):
        for row in connection.run(qb.select('evlet_document_lifecycle', 'model', 'record_id', 'state')).all():
            model = registry.models.get(row['model'])
            if model is None or model.__state__ is None or row['state'] not in model.__declared_fields__[model.__state__].choices:
                lost.add(row['model'])
            else:
                connection.run(qb.update(registry.name_for(model), **{model.__state__: row['state']}).where(id=row['record_id']))
    if lost:
        raise SchemaError('These models have confirmable lifecycle rows but no State with those steps (draft, confirmed, '
                          'cancelled): ' + ', '.join(sorted(lost)) + '. Declare the State first, then migrate.')
    if connection.table_exists('evlet_document_revisions'):
        rows = connection.run(qb.select('evlet_document_revisions').order_by('model', 'record_id', 'revision')).all()
        missing = sorted({row['model'] for row in rows if getattr(registry.models.get(row['model']), '__state__', None) is None})
        if missing:
            raise SchemaError('These models have confirmable revisions but are gone or have no State: ' + ', '.join(missing)
                              + '. Declare each with a State whose confirmed step is a release step, then migrate.')
        for row in rows:
            model = registry.models[row['model']]
            document = versioned(model, json.loads(row['data'])['document'], registry)
            # Every revision was a confirmation, so its release is in the confirmed step when the State has one.
            choices = model.__declared_fields__[model.__state__].choices
            current = 'confirmed' if 'confirmed' in choices else \
                connection.run(qb.select(registry.name_for(model), model.__state__).where(id=row['record_id'])).value() or choices[0]
            for snapshot in (False, True):
                store(connection, registry, model, row['record_id'], row['revision'] - 1, snapshot=snapshot, state=current, data=document
                      if snapshot else {'approvals': [], 'remark': None}, hash=digest(model, document, registry), actor=row['actor'])
        connection.drop_table('evlet_document_revisions')
    if connection.table_exists('evlet_document_lifecycle'):
        connection.drop_table('evlet_document_lifecycle')
    session = Session(connection, registry)
    for model in [model for model in registry.models.values() if releasing(model) and connection.table_exists(registry.name_for(model))]:
        name, steps = registry.name_for(model), model.__declared_fields__[model.__state__].releases
        released = {row[0] for row in connection.run(qb.select('evlet_releases', 'record_id').where(model=name)).all()}
        for (record_id,) in connection.run(qb.select(name, 'id').where(qb.in_(model.__state__, steps)).order_by('id')).all():
            if record_id not in released:
                document = tree(_saved(session, registry, model, record_id))
                store(connection, registry, model, record_id, 0, snapshot=False, state=session.get(model, record_id)._values[model.__state__],
                      data={'approvals': [], 'remark': None}, hash=digest(model, document, registry), actor='engine')


def _saved(session, registry, model, record_id):
    """A saved record with its owned rows at every depth in `_rows`, for its content hash."""
    record = session.get(model, record_id)
    from .database import ROW_LIMIT
    order = lambda child: ('evlet_position', 'id') if 'evlet_position' in child.model.__fields__ else ('id',)
    record._rows = {}
    for child in (child for child in registry.children if child.parent is model):
        rows, page = [], True
        while page:
            page = session.list(child.model, filters={child.link: record_id}, order_by=order(child), limit=ROW_LIMIT, offset=len(rows))
            rows += page
        record._rows[child.name] = [_saved(session, registry, child.model, row.id) for row in rows]
    return record


def _session_generations(connection):
    """Sessions and two-step tickets carry the account's generation; ending sessions moves it on (evlet/auth.py)."""
    for table in ('evlet_users', 'evlet_sessions', 'evlet_two_step_tickets'):
        if connection.table_exists(table) and 'session_generation' not in connection.columns(table):
            connection.add_column(table, Column('session_generation', 'INTEGER', required=True), default=0)

def _create_requests(connection):
    """Retry receipts for creates sent with an Idempotency-Key (evlet/business.py)."""
    from .business import CREATE_REQUESTS
    connection.ensure_table(CREATE_REQUESTS)
    connection.ensure_index('evlet_create_request_expiry', 'evlet_create_requests', ('expires',))

def _unsaved_versions(connection):
    """Version unsaved changes per account, so a newer draft is never replaced by an older one (evlet/unsaved.py)."""
    from .unsaved import ensure
    if connection.table_exists('evlet_users'):
        ensure(connection)

def _oidc_tickets(connection):
    """The one-use company sign-in tickets, in the sessions file (evlet/oidc.py).

    Created for every database, so turning OIDC on later never changes the schema at startup."""
    from .oidc import ensure_tickets
    ensure_tickets(connection)

def _activity(connection):
    """Rename evlet_journal, evlet_journal_hashed, their index and triggers to evlet_activity names.

    Rows, hashes and chains are kept (no table name is hashed). Stored `journal` permission overrides become
    `activity`."""
    from .activity import rename_legacy
    rename_legacy(connection)
    if connection.table_exists('evlet_overrides'):
        for row in connection.run(qb.select('evlet_overrides', 'key', 'value').where(kind='perm')).all():
            value = json.loads(row['value'])
            if isinstance(value, dict) and isinstance(value.get('ops'), list) and 'journal' in value['ops']:
                value['ops'] = ['activity' if op == 'journal' else op for op in value['ops']]
                connection.run(qb.update('evlet_overrides', value=json.dumps(value, sort_keys=True)).where(kind='perm', key=row['key']))

def _prompt_tickets(connection):
    from .prompts import ensure_tickets
    ensure_tickets(connection)


# The instance id: one row per database, kept by backups and restores. `name` is the instance folder it was
# made for (None in Python), so a copied folder is told apart from the original (evlet.instances.check_identity).
INSTANCE = TableDefinition('evlet_instance', (
    Column('id', 'TEXT', primary=True),
    Column('name', 'TEXT'),
    Column('created', 'INTEGER', required=True),
))


def _instance_id(connection):
    """Give the database its instance id, unless it has one."""
    connection.ensure_table(INSTANCE)
    if connection.run(qb.select('evlet_instance', qb.count())).value() == 0:
        from .identity import encode, new_id
        connection.run(qb.insert('evlet_instance', id=encode(new_id()), name=None, created=int(time.time())))


def instance_identity(connection):
    """{'id', 'name', 'created'} of the database's instance, or None before 0018_instance_id has run."""
    if not connection.table_exists('evlet_instance'):
        return None
    row = connection.run(qb.select('evlet_instance', 'id', 'name', 'created').order_by('created', 'id').limit(1)).one()
    return None if row is None else {'id': row[0], 'name': row[1], 'created': row[2]}


def name_instance(connection, name):
    """Record the instance folder an id was made for, once: a copy keeps the original's name (evlet install)."""
    _instance_id(connection)
    connection.run(qb.update('evlet_instance', name=name).where(qb.is_null('name')))


def new_instance_id(connection, name):
    """Replace the instance id with a new one made for `name` (evlet instance new-id). Returns the new id."""
    from .identity import encode, new_id
    connection.ensure_table(INSTANCE)
    connection.run(qb.delete('evlet_instance'))
    value = encode(new_id())
    connection.run(qb.insert('evlet_instance', id=value, name=name, created=int(time.time())))
    return value


def _hosts(connection):
    """Sub-hosts kept as data, served without a restart, and their version row (evlet/hosts.py)."""
    from .hosts import ensure
    ensure(connection)

def _sites(connection):
    """Instance sites: their settings, current release and limits (evlet/sites.py)."""
    from .sites import ensure
    ensure(connection)

def _cloud_origin(connection):
    """Rebuild evlet_tool_calls so its origin check also allows `cloud`: calls signed by Evlet Cloud (evlet/tools.py).

    SQLite cannot change a CHECK in place: the table is rebuilt in its own file with its rows and id counter."""
    from .tools import CALLS, ensure_calls
    if connection.table_exists('evlet_tool_calls'):
        connection.rebuild_table(CALLS)
    ensure_calls(connection)

def _key_expiry(connection):
    """API keys may expire: evlet_api_keys.expires_at, empty for every key made before (evlet/auth.py)."""
    if connection.table_exists('evlet_api_keys') and 'expires_at' not in connection.columns('evlet_api_keys'):
        connection.add_column('evlet_api_keys', Column('expires_at', 'INTEGER'))


def _calculation_versions(connection):
    """Formulas are gone, and with them the record of which formulas a document was saved with."""
    if connection.table_exists('evlet_calculation_versions'):
        connection.drop_table('evlet_calculation_versions')


def _manage_sites(connection):
    """The role flag Manage sites (evlet_roles.manage_sites): off for every role; admin always has it (evlet/sites.py)."""
    if connection.table_exists('evlet_roles') and 'manage_sites' not in connection.columns('evlet_roles'):
        connection.add_column('evlet_roles', Column('manage_sites', 'INTEGER', required=True), default=0)

STEPS = (
    FrameworkStep('0001_startup_tables', 'Adopt the framework tables that Evlet 0.2.0 and earlier create and extend at startup.'),
    FrameworkStep('0002_tool_calls', 'Move the MCP call log into evlet_tool_calls and drop evlet_mcp_calls.', _tool_calls),
    FrameworkStep('0003_record_names', 'Add the standard name and title columns to record tables and fill each title.',
                  _record_names, registry=True),
    FrameworkStep('0004_record_times', 'Add the created and modified time and user columns to record tables and fill them.',
                  _record_times, registry=True),
    FrameworkStep('0005_unsaved_changes', 'Add evlet_unsaved, the unsaved changes people leave on saved records.', _unsaved_changes),
    FrameworkStep('0006_fixed_ids', 'Make the database refuse a change to the id of any model row.', _fixed_ids, registry=True),
    # Recorded only: migrate() moves the amounts before any app migration runs (evlet.migrations.money_scale).
    FrameworkStep('0007_money_scale', 'Store every Currency amount at 6 decimal places, so each currency can have its own decimals.'),
    FrameworkStep('0008_administrator', 'Add the built-in Administrator account, with no password until one is set.', _administrator),
    FrameworkStep('0009_admin_username', 'Rename the built-in Administrator from administrator to admin.', _administrator),
    # Recorded only: upgrade() moves the tables before the steps' transaction (Database.upgrade_storage, which
    # runs evlet.writes.split_files), since a file cannot be attached inside a transaction.
    FrameworkStep('0010_split_files', 'Move sign-in sessions, the tool-call log and Eva into their own SQLite files next to the database.'),
    FrameworkStep('0011_state_manager', "Add the state manager's journal columns and releases; convert confirmable lifecycle "
                  'and revision rows; give records already in a release step a v0 release.', _state_manager, registry=True),
    FrameworkStep('0012_session_generations', 'Add the account session generation that ending sessions moves on, so a '
                  'revoked session or two-step ticket cannot be used again.', _session_generations),
    FrameworkStep('0013_create_requests', 'Add evlet_create_requests, the retry receipts of creates sent with an '
                  'Idempotency-Key.', _create_requests),
    FrameworkStep('0014_unsaved_versions', 'Add the version of unsaved changes and evlet_unsaved_versions, so a newer '
                  'draft is never replaced by an older one.', _unsaved_versions),
    FrameworkStep('0015_oidc_tickets', 'Add evlet_oidc_tickets, the one-use state and finish receipts of company '
                  'sign-in, to the sessions file.', _oidc_tickets),
    FrameworkStep('0016_activity', 'Rename the record history from journal to activity: evlet_journal and its hashed '
                  'models table, index and append-only triggers, and the journal permission operation of stored overrides.',
                  _activity),
    FrameworkStep('0017_prompt_tickets', 'Add evlet_prompt_tickets, the single-use tickets of prompts shown over HTTP, '
                  'and drop evlet_operations, the receipts of the removed dialogs and slips.', _prompt_tickets),
    FrameworkStep('0018_instance_id', 'Add evlet_instance, the one row holding the instance id that tells this '
                  'instance apart from every other one.', _instance_id),
    FrameworkStep('0019_hosts', 'Add evlet_hosts, the sub-hosts kept as data and served without a restart, and '
                  'evlet_hosts_version, the row each process checks to pick up a change.', _hosts),
    FrameworkStep('0021_sites', 'Add evlet_sites, the public sites an instance keeps itself: their routing, CSP '
                  'origins, public API scopes, current release and limits; their files are in the instance sites folder.', _sites),
    FrameworkStep('0022_manage_sites', 'Add the role flag Manage sites, off for every role: who manages the instance '
                  "sites through the site routes and the site tools. Admin always does.", _manage_sites),
    FrameworkStep('0023_cloud_origin', 'Let the tool-call log record calls signed by Evlet Cloud: evlet_tool_calls is '
                  'rebuilt in its own file with the origin cloud allowed, keeping every row.', _cloud_origin),
    FrameworkStep('0024_key_expiry', 'Let an API key expire: add evlet_api_keys.expires_at, empty for every existing key.',
                  _key_expiry),
    FrameworkStep('0025_no_calculation_versions', 'Drop evlet_calculation_versions: formulas were replaced by derive(), so '
                  'no document records the formulas it was saved with.', _calculation_versions),
)

LEDGER = TableDefinition('evlet_framework_migrations', (
    Column('position', 'INTEGER', primary=True),
    Column('name', 'TEXT', required=True),
    Column('checksum', 'TEXT', required=True),
    Column('evlet_version', 'TEXT', required=True),
    Column('applied_at', 'INTEGER', required=True),
), unique=(('name',),))


def version():
    try:
        return metadata.version('evlet')
    except metadata.PackageNotFoundError:
        return '0+unknown'


def state():
    """What apps.lock and the installed manifest record about the framework."""
    return {'version': version(), 'schema': STEPS[-1].name}


def _applied(connection):
    rows = connection.run(qb.select('evlet_framework_migrations', 'name', 'checksum').order_by('position')).all()
    if len(rows) > len(STEPS) or any(row[0] != step.name or row[1] != step.checksum() for row, step in zip(rows, STEPS)):
        raise SchemaError('This database was migrated by a different or newer Evlet release; install that release of Evlet')
    return len(rows)


def pending(database):
    """The steps `upgrade` would run, for `evlet migrate --plan`. Call it on a copy: it creates the ledger table."""
    with database.transaction() as tx:
        tx.connection.ensure_table(LEDGER)
        return STEPS[_applied(tx.connection):]


def upgrade(database, *, apply=True):
    """Run pending steps in one transaction and record each one, or refuse when apply is false."""
    if apply:
        # Before the steps' transaction and before any is recorded: a failure leaves 0010 pending.
        database.upgrade_storage()
    # Processes starting together take turns: one write transaction at a time, so later ones find the steps applied.
    with database.transaction() as tx:
        connection = tx.connection
        connection.ensure_table(LEDGER)
        waiting = STEPS[_applied(connection):]
        if waiting and not apply:
            raise SchemaError('Evlet was upgraded and framework migrations are pending (' + ', '.join(step.name for step in waiting)
                              + '); stop serving and run evlet migrate')
        for position, step in enumerate(waiting, len(STEPS) - len(waiting) + 1):
            if step.run is not None:
                step.run(connection, *((database.registry,) if step.registry else ()))
            connection.run(qb.insert('evlet_framework_migrations', position=position, name=step.name, checksum=step.checksum(),
                                     evlet_version=version(), applied_at=int(time.time())))
    return [step.name for step in waiting]
