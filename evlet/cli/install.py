"""Stage installation, preserve a backup, and recover the database/lock boundary."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from .. import qb
from ..instances import (INSTALLED_APPS, read_instance, require_consistent, database_state,
                         build_instance, register_schedules)
from ..builds import trust_question
from ..packages import custom_sources, resolve_packages, portable_lock_entry
from ..writes import files, file_digest, release_idle, require_space, settle, snapshot_set, sync_file
from .project import child, instance_guard, atomic_json, json_text, sync_directory


def recover(path, *, restoring=False):
    journal = path / '.install-journal.json'
    if not journal.exists():
        return
    value = json.loads(journal.read_text())
    if isinstance(value, dict) and value.get('version') == 2:
        _finish_publish(path, value)
        return
    if not isinstance(value, dict) or set(value) != {'before', 'after'}:
        raise ValueError('Invalid installation recovery record; manual recovery is required')
    actual = database_state(path / 'data/database.sqlite3')
    if actual not in (value['before'], value['after']):
        raise ValueError('Interrupted installation cannot be recovered automatically; database does not match either recorded state')
    # This journal has no side generation: a new main file may survive a power failure while an earlier
    # side rename does not, until the directory fsync completes.
    if not restoring:
        raise ValueError('Interrupted legacy installation may have mixed database files. Run evlet restore with a matching backup')


def publish_set(path, stage, after):
    """Publish a database generation with durable, replayable intent.

    The staged generation is kept until every live file and apps.lock are durable, so an interrupted rename can
    be retried."""
    data = path / 'data'
    directory = Path(tempfile.mkdtemp(prefix='.publish-', dir=data))
    journal = path / '.install-journal.json'
    intent, complete = False, False
    try:
        members = []
        for source, target in zip(files(stage), files(directory / 'database.sqlite3')):
            if source.exists():
                settle(source)
                os.replace(source, target)
                target.chmod(0o600)
                sync_file(target)
                members.append({'name': target.name, 'sha256': file_digest(target)})
        sync_directory(directory)
        sync_directory(data)
        value = {'version': 2, 'directory': directory.name, 'members': members, 'after': after}
        atomic_json(journal, value)
        intent = True
        _finish_publish(path, value)
        complete = True
    finally:
        # Once intent is durable, recovery owns the staged files, even if publishing fails.
        try:
            retained = not complete and (intent or journal.exists() and json.loads(journal.read_text()).get('directory') == directory.name)
        except (OSError, ValueError):
            retained = True  # Leave evidence available when the journal itself cannot be read.
        if not retained:
            shutil.rmtree(directory, ignore_errors=True)


def _finish_publish(path, value):
    data = path / 'data'
    directory = data / str(value.get('directory', ''))
    expected = {item.name for item in files(directory / 'database.sqlite3')}
    members = value.get('members')
    if (set(value) != {'version', 'directory', 'members', 'after'} or
            directory.parent != data or not directory.name.startswith('.publish-') or directory.is_symlink() or
            not isinstance(members, list) or not members or
            any(not isinstance(item, dict) or set(item) != {'name', 'sha256'} or item['name'] not in expected for item in members) or
            len({item['name'] for item in members}) != len(members) or
            'database.sqlite3' not in {item['name'] for item in members}):
        raise ValueError('Invalid database recovery record; manual recovery is required')
    for item in members:
        source = directory / item['name']
        if source.is_symlink() or not source.is_file() or file_digest(source) != item['sha256']:
            raise ValueError('Incomplete staged database generation; retain the journal and restore its recovery files')
    if database_state(directory / 'database.sqlite3') != value['after']:
        raise ValueError('Staged database state differs from the recovery record')
    release_idle()
    live = files(data / 'database.sqlite3')
    names = {item['name'] for item in members}
    for target in live:
        if target.exists():
            try:
                settle(target)
            except sqlite3.DatabaseError:
                if target.name not in names:
                    raise
                # A damaged file that this generation replaces: its log means nothing for the new file.
                for log in (target.with_name(target.name + '-wal'), target.with_name(target.name + '-shm')):
                    log.unlink(missing_ok=True)
    for target in (*live[1:], live[0]):
        if target.name in names:
            # Do not consume the retained copy: another crash, including during recovery itself, is replayable.
            fd, temporary = tempfile.mkstemp(prefix='.publish-file-', dir=data)
            try:
                with os.fdopen(fd, 'wb') as output, (directory / target.name).open('rb') as source:
                    shutil.copyfileobj(source, output)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)
        else:
            for item in (target, Path(str(target) + '-wal'), Path(str(target) + '-shm')):
                item.unlink(missing_ok=True)
    sync_directory(data)
    atomic_json(path / 'apps.lock', value['after'])
    (path / '.install-journal.json').unlink()
    sync_directory(path)
    shutil.rmtree(directory)
    sync_directory(data)


def install(root, name, *, app_name=None, app_names=(), trust=False, confirm=None, recompute_posted=False, allow_destructive=False,
            allow_maintenance=False, held=False):
    """Install app_name (and app_names) in the instance, or migrate the apps it has. An app the project's apps/ does not
    have comes from the instance's custom_apps. held: the caller holds the instance's exclusive guard already."""
    path = child(root, 'instances', name)
    if not path.is_dir():
        raise ValueError(f'Instance does not exist: {name}')
    with nullcontext() if held else instance_guard(path):
        # Configuration is local trusted Python; downloaded apps are not imported yet.
        config = read_instance(path)
        recover(path)
        before = require_consistent(path)
        names = sorted(set(before['apps']) | ({app_name} if app_name else set()) | set(app_names))
        if not names:
            raise ValueError('No installed apps to migrate')
        custom = custom_sources(root, path, before)
        packages = resolve_packages(root, names, check_installed=False, custom=custom)
        from ..framework import name_instance, state, upgrade
        after = {'apps': {package.name: package.locked() for package in packages}, 'evlet': state()}
        changed = [package.name for package in packages if package.name not in before['apps'] or portable_lock_entry(package.name, before['apps'][package.name]) != after['apps'][package.name]]
        if changed and not trust:
            if confirm is None or not confirm(trust_question(packages, changed)):
                raise ValueError('Installation requires explicit trust. Review the apps, then use --trust for non-interactive installation')
        from .app import prepare_dependencies
        packages = prepare_dependencies(root, names, custom)
        if before == after:
            app, _ = build_instance(config, path, packages)
            try:
                app.initialize()
            finally:
                app.database.close()
            return {'apps': [package.name for package in packages], 'migrations': [], 'framework': [], 'backup': None}
        data = path / 'data'
        data.mkdir(mode=0o700, exist_ok=True)
        if data.is_symlink():
            raise ValueError('Instance data directory cannot be a symbolic link')
        database = data / 'database.sqlite3'
        if database.is_symlink():
            raise ValueError('Instance database cannot be a symbolic link')
        backup = None
        with tempfile.TemporaryDirectory(prefix='.install-', dir=data) as directory:
            stage = Path(directory) / 'database.sqlite3'
            if database.exists():
                # A backup and a staged copy of every file, then the tables that move: fail before writing anything.
                size = sum(item.stat().st_size for item in files(database) if item.exists())
                require_space(data, 3 * size + 16 * 2**20, 'back up and migrate this instance')
                backups = data / 'backups'
                backups.mkdir(mode=0o700, exist_ok=True)
                backup = backups / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.sqlite3')
                snapshot_set(database, backup)
                snapshot_set(backup, stage)
            app, schedules = build_instance(config, path, packages, database_path=stage, storage_path=Path(directory) / 'private')
            # An app new to this instance gets its tables from its models; its migrations are recorded without running.
            from ..migrations import migrate
            new_apps = [new_app(app, package.name) for package in packages if package.name not in before['apps']]
            applied = migrate(app.database, app.database.migrations, recompute_posted=recompute_posted, allow_destructive=allow_destructive,
                              allow_maintenance=allow_maintenance, new_apps=new_apps)
            # Framework steps run on the same staged copy, after the backup, before the additive startup tables.
            framework = upgrade(app.database)
            app.initialize()
            register_schedules(app, schedules)
            with app.database.transaction() as tx:
                tx.connection.ensure_table(INSTALLED_APPS)
                name_instance(tx.connection, name)
                tx.connection.run(qb.insert('evlet_installed_apps', id=1, manifest=json_text(after))
                                  .on_conflict('id').do_update(manifest=qb.col('excluded.manifest')))
            app.database.close()
            # Detect source edits during registration before publishing the result.
            if {'apps': {package.name: package.locked() for package in packages}, 'evlet': state()} != after:
                raise ValueError('App sources changed during installation; retry with stable sources')
            # Connections this process keeps for reuse would keep the files from settling.
            release_idle()
            for staged in files(stage):
                if not staged.exists():
                    continue
                settle(staged)
                os.chmod(staged, 0o600)
                sync_file(staged)
            for current in files(database):
                if current.exists():
                    settle(current)
            publish_set(path, stage, after)
        # The migrated database is in place: only now go the files of attachments a DeleteModel removed.
        if applied.files:
            from ..storage import LocalFileStorage
            LocalFileStorage(path / 'files/private').discard(applied.files)
        return {'apps': [package.name for package in packages], 'migrations': applied, 'framework': framework, 'backup': str(backup) if backup else None,
                'posted': getattr(applied, 'posted', 0)}


def app_prefix(name):
    """How an app's migrations are named in an instance's history: app5_notes__0001_changes."""
    return f'app{len(name)}_{name}__'


def new_app(app, name):
    """(tables, migration names) of one app in a built instance, for migrate(new_apps=...)."""
    tables = {table for table, model in app.registry.models.items() if getattr(model, '__resource_id__', '').startswith(name + '.')}
    return tables, {migration.name for migration in app.database.migrations if migration.name.startswith(app_prefix(name))}


def migration_label(name):
    """app5_notes__0001_changes -> notes 0001_changes; framework and legacy names are kept."""
    import re
    match = re.fullmatch(r'app(\d+)_(.+)', name)
    if match:
        size, rest = int(match[1]), match[2]
        if rest[size:size + 2] == '__':
            return f'{rest[:size]} {rest[size + 2:]}'
    return name


def removed_tables(app, packages, planned):
    """{table: app name} for the models the migrations still produce but no app defines any more.

    A table belongs to the app whose migrations created or changed it; with one app installed, to that app. A
    table no app claims is left out, and `evlet migrate --plan` still suggests its DeleteModel."""
    from ..migrations import AddTable, CreateModel
    from ..models import storage_name
    if not planned:
        return {}
    gone = {model['name'] for model in planned['models']} - set(app.registry.models)
    claims = {}
    for package in packages:
        for migration in app.database.migrations:
            if not migration.name.startswith(app_prefix(package.name)):
                continue
            for operation in migration.operations:
                table = storage_name(operation.model) if isinstance(operation, CreateModel) else \
                    operation.table() if isinstance(operation, AddTable) else getattr(operation, 'table', None)
                if table in gone:
                    claims.setdefault(table, package.name)
    if len(packages) == 1:
        claims.update({table: packages[0].name for table in gone - claims.keys()})
    return claims


def plan(root, name, *, trust=False, confirm=None, label='changes', custom=None):
    """What `migrate` would do to an instance, worked out on a temporary copy of its database.

    Returns (MigrationPlan, {app: (suggested migration name, Python or '')}, packages, pending framework steps).
    custom, {app: folder}, plans with a custom app from another folder, such as its draft. Writes nothing to the
    instance."""
    path = child(root, 'instances', name)
    if not path.is_dir():
        raise ValueError(f'Instance does not exist: {name}')
    with instance_guard(path, serving=True):
        config = read_instance(path)
        if (path / '.install-journal.json').exists():
            raise ValueError('An interrupted installation needs recovery first; run evlet migrate')
        before = require_consistent(path)
        names = sorted(before['apps'])
        if not names:
            raise ValueError('No installed apps to migrate')
        custom = {**custom_sources(root, path, before), **(custom or {})}
        packages = resolve_packages(root, names, check_installed=False, custom=custom)
        changed = [package.name for package in packages
                   if portable_lock_entry(package.name, before['apps'][package.name]) != package.locked()]
        if changed and not trust:
            if confirm is None or not confirm(trust_question(packages, changed)):
                raise ValueError('Planning imports the apps and requires explicit trust. Review the apps, then use --trust')
        from .app import prepare_dependencies
        packages = prepare_dependencies(root, names, custom)
        database = path / 'data/database.sqlite3'
        with tempfile.TemporaryDirectory(prefix='evlet-plan-') as directory:
            stage = Path(directory) / 'database.sqlite3'
            if database.exists():
                snapshot_set(database, stage)
            app, _ = build_instance(config, path, packages, database_path=stage, storage_path=Path(directory) / 'private')
            try:
                result = app.database.plan(app.database.migrations)
                from ..framework import pending
                steps = pending(app.database)
            finally:
                app.database.close()
        from ..migrations import suggest
        suggestions = {}
        removed = removed_tables(app, packages, result.planned)
        for package in packages:
            prefix = app_prefix(package.name)
            number = sum(1 for migration in app.database.migrations if migration.name.startswith(prefix)) + 1
            tables = {table for table, model in app.registry.models.items()
                      if getattr(model, '__resource_id__', '').startswith(package.name + '.')}
            tables |= {table for table, owner in removed.items() if owner == package.name}
            migration = f'{number:04d}_{label}'
            code = suggest(app.registry, result.planned, migration, tables) if result.differences and result.planned and tables else ''
            suggestions[package.name] = (migration, code)
        return result, suggestions, packages, steps


def makemigration(root, app_name, instance, *, name='changes', trust=False, confirm=None):
    """Write the migration `plan` suggests for one flat app into its migrations/ folder.

    Returns (file, whether it needs editing before migrate)."""
    import re
    if not re.fullmatch('[a-z][a-z0-9_]{0,40}', name):
        raise ValueError('Use lowercase letters, digits and underscores for the migration name')
    result, suggestions, packages, _ = plan(root, instance, trust=trust, confirm=confirm, label=name)
    package = next((item for item in packages if item.name == app_name), None)
    if package is None:
        raise ValueError(f'{app_name} is not installed on {instance}. Install it first with evlet install {app_name} --instance {instance} '
                         '--trust: an app new to an instance gets its tables from its models, so it needs no first migration. '
                         'Run makemigration for changes after that')
    return write_migration(package, instance, *suggestions[app_name])


def write_migration(package, instance, migration, code):
    """Write the migration plan() suggests for a flat app. Returns (file, whether it needs editing before migrate)."""
    app_name = package.name
    if not code:
        raise ValueError(f'{app_name}: the migrations already produce the current models')
    if package.layout != 'flat':
        raise ValueError(f'{app_name} lists its migrations in migrations/__init__.py; add the suggested migration there '
                         f'(evlet migrate {instance} --plan prints it)')
    folder = package.source_root / 'migrations'
    if (package.source_root / 'migrations.py').exists():
        raise ValueError(f'{app_name} keeps its migrations in migrations.py; add the suggested migration there')
    target = folder / f'm{migration}.py'
    if target.exists():
        raise FileExistsError(f'{target} already exists')
    folder.mkdir(exist_ok=True)
    if not (folder / '__init__.py').exists():
        (folder / '__init__.py').write_text('')
    target.write_text(f'"""{migration}: written by evlet makemigration. Review it, then keep it unchanged once applied."""\n\n' + code)
    # True when the file has placeholders (...) or notes for changes it could not write.
    return target, '...' in code or '\n# ' in code
