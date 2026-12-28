"""The lifecycle core: the evlet lifecycle commands without prompts or printing.

Functions return an Outcome and never touch stdin or stdout; questions go to confirm(question).
See docs/internal/architecture.md#lifecycle-core.
"""

from dataclasses import dataclass
from pathlib import Path
import time

from .oplog import logged
from .project import child, instance_guard


@dataclass(frozen=True)
class Outcome:
    """What a lifecycle function did.

    steps: completed stages in order (shell commands, or names such as 'backup' and 'host <name>').
    before and after: apps.lock state around the change, or None. value: the function's own result."""
    ok: bool
    steps: tuple = ()
    messages: tuple = ()
    backup: str | None = None
    before: dict | None = None
    after: dict | None = None
    value: object = None


class _Log:
    """Collects the lines and steps of one call and passes each line on to out."""

    def __init__(self, out):
        self.out, self.messages, self.steps = out, [], []

    def __call__(self, line):
        line = str(line)
        self.messages.append(line)
        if line.startswith('$ '):
            self.steps.append(line[2:])
        if self.out is not None:
            self.out(line)

    def step(self, name):
        self.steps.append(name)

    def outcome(self, ok=True, **values):
        return Outcome(ok, tuple(self.steps), tuple(self.messages), **values)


def lock_state(root, instance):
    """The apps.lock of an instance, or None when the instance or its lock cannot be read."""
    from ..instances import read_lock
    try:
        return read_lock(child(Path(root), 'instances', instance))
    except (ValueError, OSError):
        return None


def _agreed(yes, confirm, question):
    return yes or (confirm is not None and confirm(question))


# Install and migrate


@logged('install_app')
def install_app(root, instance, app, *, trust=False, confirm=None, hosts='offer', ask=None, out=None):
    """evlet install APP --instance INSTANCE: install a trusted app and its app dependencies, then offer hosts.

    hosts is 'offer' (ask each new frontend's host), 'take' (--yes) or 'skip' (--no-host)."""
    if hosts not in ('offer', 'take', 'skip'):
        raise ValueError("hosts is 'offer', 'take' or 'skip'")
    return _install(root, instance, app, trust=trust, confirm=confirm, hosts=hosts, ask=ask, out=out)


@logged('migrate')
def migrate(root, instance, *, trust=False, confirm=None, recompute_posted=False, allow_destructive=False,
            allow_maintenance=False, out=None):
    """evlet migrate INSTANCE: back up, migrate the installed apps and the framework, or recover an interrupted install."""
    return _install(root, instance, None, trust=trust, confirm=confirm, recompute_posted=recompute_posted,
                    allow_destructive=allow_destructive, allow_maintenance=allow_maintenance, out=out)


def _install(root, instance, app, *, trust, confirm, recompute_posted=False, allow_destructive=False,
             allow_maintenance=False, hosts='skip', ask=None, out):
    from .install import install, migration_label
    log, root = _Log(out), Path(root)
    before = lock_state(root, instance)
    known = set(before['apps']) if before else set()
    migrating = app is None
    result = install(root, instance, app_name=app, trust=trust, confirm=confirm, recompute_posted=recompute_posted,
                     allow_destructive=allow_destructive, allow_maintenance=allow_maintenance)
    if result['backup']:
        log.step('backup')
    if result['migrations']:
        log.step('migrations')
    if result.get('framework'):
        log.step('framework')
    log(f'Instance {instance}: ' + ('apps ' if migrating else 'installed ') + ', '.join(result['apps']))
    added = [name for name in result['apps'] if name not in known]
    if added:
        # The same rule as a first install: a new app's tables come from its models; later changes need a migration.
        log('Tables created from the models of ' + ', '.join(added) +
            f'. After this, every model change needs a migration: evlet makemigration APP --instance {instance}')
    log('Applied migrations: ' + (', '.join(map(migration_label, result['migrations'])) or 'none; schema is current'))
    if result.get('framework') and result['backup']:
        log('Framework migrations: ' + ', '.join(result['framework']))
    elif result.get('framework'):
        log(f'Framework tables: created ({len(result["framework"])} framework migrations recorded)')
    if recompute_posted:
        log(f'Posted records recalculated: {result.get("posted", 0)}')
    if result['backup']:
        log('Backup: ' + result['backup'])
    served = []
    if not migrating:
        from .hosts import suggest
        served = suggest(root, instance, set(result['apps']) - known, yes=hosts == 'take', skip=hosts == 'skip', ask=ask, out=log)
        for host in served:
            log.step('host ' + host)
    return log.outcome(backup=result['backup'], before=before, after=lock_state(root, instance),
                       value={**result, 'hosts': served})


def migration_plan(root, instance, *, trust=False, confirm=None, out=None):
    """evlet migrate INSTANCE --plan: the pending migrations and suggested ones, worked out on a copy; writes nothing.

    value is (MigrationPlan, {app: (migration name, Python or '')}, packages, pending framework steps)."""
    from .install import plan
    from ..framework import version
    log = _Log(out)
    result, suggestions, packages, steps = plan(Path(root), instance, trust=trust, confirm=confirm)
    log(f'Instance {instance}: plan only; nothing was written')
    log(f'Planned with Evlet {version()}')
    log(result.text(suggestion=False))
    if steps:
        log('Pending framework migrations (run after a backup):')
        log('\n'.join(f'  {step.name}\n    {step.summary}' for step in steps))
    for package in packages:
        migration, code = suggestions[package.name]
        if not code:
            continue
        where = f'{package.label}/migrations/m{migration}.py' if package.layout == 'flat' \
            else f'the migrations tuple in {package.label}/{package.name}/migrations/__init__.py'
        log(f'Suggested migration for {package.name} (save as {where}; review it and fill in any ...):')
        log('\n'.join(('    ' + line).rstrip() for line in code.splitlines()))
        if package.layout == 'flat':
            log(f'Or write it with: evlet makemigration {package.name} --instance {instance}')
    state = lock_state(root, instance)
    return log.outcome(before=state, after=state, value=(result, suggestions, packages, steps))


@logged('make_migration')
def make_migration(root, app, instance, *, name='changes', trust=False, confirm=None, out=None):
    """evlet makemigration APP --instance INSTANCE: write the suggested migration. value is (file, needs editing)."""
    from .install import makemigration
    log = _Log(out)
    target, review = makemigration(Path(root), app, instance, name=name, trust=trust, confirm=confirm)
    log.step('write ' + str(target))
    log(f'Wrote {target}')
    if 'DeleteModel(' in target.read_text():
        log('Warning: it deletes a removed model with all of its records, Table rows, attachments and history (DeleteModel). '
            f'evlet migrate {instance} --allow-destructive runs it, after backing the database up.')
    log('Edit the lines marked with ... or # before running evlet migrate.' if review else
        f'Review it, then run evlet migrate {instance}.')
    return log.outcome(value=(target, review))


# Backups


@logged('backup_create')
def backup_create(root, instance, *, to=None, with_files=False, out=None):
    """evlet backup --instance INSTANCE: the four database files as one set. value is the written paths."""
    from .backup import backup
    log, root = _Log(out), Path(root)
    written = backup(root, instance, to, with_files=with_files)
    log.step('backup')
    log('Backup: ' + str(written[0]))
    log('With: ' + ', '.join(item.name for item in written[1:]))
    instance_path = root / 'instances' / instance
    if not with_files:
        log(f'Not included: {instance_path / "files"} (uploaded attachments); add --with-files to archive it.')
    if written[-1].name.endswith(('-files.tar.gz', '-sites.tar.gz')) and (instance_path / 'sites').is_dir():
        log(f'Sites: {instance_path / "sites"} is in {written[-1].name}; evlet restore leaves the sites folder as it is.')
    log(f'Not included: {instance_path / "secret.key"}. Without it a restored database cannot open saved connector, '
        'mailbox and two-step secrets. Keep a copy stored apart from these backups.')
    state = lock_state(root, instance)
    return log.outcome(backup=str(written[0]), before=state, after=state, value=written)


@logged('export_create')
def export_create(root, instance=None, *, to=None, with_secret_key=False, out=None):
    """evlet export [--instance INSTANCE]: the project, or one instance, as one zip of the owner's own apps and data.
    Refused when an app in scope is proprietary (evlet/cli/export.py). value is the zip's path."""
    from .export import export
    log, root = _Log(out), Path(root)
    written = export(root, to, instance=instance, with_secret_key=with_secret_key, log=log)
    log.step('export')
    return log.outcome(value=written)


def backup_list(root, instance, *, out=None):
    """The main files of the instance's backup sets, newest first. Only names are read."""
    from ..writes import STORES
    log = _Log(out)
    folder = child(Path(root), 'instances', instance) / 'data' / 'backups'
    if not (folder.parent.parent / 'config.py').is_file():
        raise ValueError(f'Instance does not exist: {instance}')
    sides = tuple(f'-{store}.sqlite3' for store in STORES)
    found = sorted((item for item in folder.glob('*.sqlite3') if item.is_file() and not item.is_symlink()
                    and not item.name.endswith(sides)), key=lambda item: item.name, reverse=True) if folder.is_dir() else []
    for item in found:
        log(str(item))
    return log.outcome(value=tuple(found))


@logged('backup_restore')
def backup_restore(root, instance, source, *, yes=False, confirm=None, out=None):
    """evlet restore SOURCE --instance INSTANCE: replace the database files with a backup set. Needs the server stopped.

    value is (safety copy of the replaced files or None, whether evlet migrate must move the side tables)."""
    from .backup import restore
    log, root = _Log(out), Path(root)
    if not _agreed(yes, confirm, f'This replaces every database file of {instance}. Type the instance name to restore: '):
        raise ValueError('Restore cancelled; nothing was changed')
    before = lock_state(root, instance)
    safety, single = restore(root, instance, source)
    if safety:
        log.step('safety copy')
    log.step('restore')
    log(f'Instance {instance}: restored from {source}')
    if safety:
        log(f'The files it replaced are kept in {safety}')
    if single:
        log(f'This backup is from before sessions, logs and Eva had their own files. Run evlet migrate {instance} to move them before serving.')
    return log.outcome(backup=str(safety) if safety else None, before=before, after=lock_state(root, instance),
                       value=(safety, single))


# Services: restart and upgrade


@logged('restart_instance')
def restart_instance(root, instance, *, service=None, check_only=False, yes=False, confirm=None, timeout=30.0,
                     capture=True, out=None, unit_dir=None, run=None, which=None, fetch=None, sleep=time.sleep,
                     clock=time.monotonic):
    """evlet restart INSTANCE: run the read-only checks, then sudo systemctl restart and wait for /health.

    unit_dir, run, which, fetch, sleep and clock are replaced in tests."""
    from .restart import restart_service
    if not 1 <= timeout <= 3600:
        raise ValueError('Use a --timeout between 1 and 3600 seconds')
    log = _Log(out)
    state = lock_state(root, instance)
    ok = restart_service(Path(root), instance, service=service, check_only=check_only, yes=yes, confirm=confirm,
                         timeout=timeout, unit_dir=unit_dir, run=run, which=which, fetch=fetch, sleep=sleep, clock=clock,
                         out=log, capture=capture)
    return log.outcome(ok, before=state, after=state)


@logged('upgrade_evlet')
def upgrade_evlet(root, instance, *, to=None, service=None, yes=False, confirm=None, all_instances=False, capture=True,
                  out=None, unit_dir=None, run=None, which=None, supervised=False):
    """evlet upgrade INSTANCE: stage a newer Evlet, plan, stop, back up, migrate and restart the instances.

    confirm is asked once, before anything stops; False leaves only the plans. supervised: the project
    endpoint stops and starts the instances, so systemd is not used."""
    from .upgrade import upgrade_project
    log, root = _Log(out), Path(root)
    before = lock_state(root, instance)
    backups = {}
    ok = upgrade_project(root, instance, to=to, service=service, yes=yes, confirm=confirm, all_instances=all_instances,
                         unit_dir=unit_dir, run=run, which=which, out=log, capture=capture, backups=backups,
                         supervised=supervised)
    return log.outcome(ok, backup=backups.get(instance), before=before, after=lock_state(root, instance),
                       value={item: path for item, path in backups.items() if path})


# Hosts


@logged('host_add')
def host_add(root, instance, host, frontend, *, apply=False, ips=None, port=None, routes_only=False, live=False, out=None,
             run=None, user=None):
    """evlet host add INSTANCE HOST --root APP.FRONTEND: routes.py, the DNS check, the Caddy files, with apply the sudo steps."""
    from . import hosts
    log = _Log(out)
    hosts.add(Path(root), instance, host, frontend, apply=apply, ips=ips, port=port, routes_only=routes_only, run=run,
              user=user, live=live, out=log)
    log.step('host ' + host)
    return log.outcome()


@logged('host_remove')
def host_remove(root, instance, host, *, apply=False, port=None, routes_only=False, out=None, run=None, user=None):
    """evlet host remove INSTANCE HOST: take the host out of routes.py and the Caddy files."""
    from . import hosts
    log = _Log(out)
    hosts.remove(Path(root), instance, host, apply=apply, port=port, routes_only=routes_only, run=run, user=user, out=log)
    log.step('host ' + host)
    return log.outcome()


def host_list(root, instance, *, out=None):
    """evlet host list INSTANCE: the primary host and each sub-host with its root frontend."""
    from . import hosts
    log = _Log(out)
    log(hosts.listing(Path(root), instance))
    return log.outcome()


def host_check(root, instance, host, frontend=None, *, ips=None, out=None):
    """Whether the instance can serve host (and frontend at its root) and the host resolves here; writes nothing."""
    from . import hosts, proxy, site
    log, root = _Log(out), Path(root)
    hosts.check_host(root, instance, host, frontend)
    report, ok = proxy.check(None, ips or site.saved_addresses(root), hosts=(host,))
    log(report)
    return log.outcome(ok)


# Apps, builds and instances


@logged('app_create', instance=None)
def app_create(root, name, *, legacy=False, custom=None, out=None):
    """evlet app NAME: scaffold an app, in the custom_apps of the instance custom names, if any. value is its folder."""
    from .app import create_app
    log, folder = _Log(out), None
    if custom:
        from .custom import apps_folder, free_name, refuse_shared
        refuse_shared(root)
        free_name(root, custom, name)
        folder = apps_folder(root, custom, make=True)
    target = create_app(Path(root), name, legacy=legacy, folder=folder)
    log(f'App created: {target}')
    return log.outcome(value=target)


@logged('app_fetch', instance=None)
def app_fetch(root, url, *, trust=False, confirm=None, custom=None, out=None):
    """evlet app --get URL: fetch statically, then prepare and build after trust. value is the Package.

    custom: an instance whose custom_apps gets the app instead; evlet install builds it there."""
    from .app import get_app
    log = _Log(out)
    if custom:
        from .custom import fetch
        package = fetch(Path(root), custom, url, live=True)
        log(f'Fetched {package.name} {package.version} into {custom}/{package.label}; no app code has run. '
            f'Review it, then run evlet install {package.name} --instance {custom}')
        return log.outcome(value=package)
    package = get_app(Path(root), url, trust=trust, confirm=confirm, out=log)
    return log.outcome(value=package)


@logged('build', instance=None)
def build(root, *, trust=False, confirm=None, out=None):
    """evlet build: a versioned generation of the project's apps, without activating or migrating it. value is its manifest."""
    from .app import prepare_dependencies
    from ..builds import prepare
    log, root = _Log(out), Path(root)
    names = [path.name for path in sorted((root / 'apps').iterdir()) if path.is_dir() and not path.name.startswith('.')]
    if not _agreed(trust, confirm, 'Trust and build these local applications: ' + ', '.join(names) + '?'):
        raise ValueError('Build requires explicit trust; review source, then use --trust')
    packages = prepare_dependencies(root, names)
    _, manifest = prepare(root, packages)
    log('Built generation: ' + manifest['fingerprint'])
    return log.outcome(value=manifest)


@logged('instance_create', instance='name')
def instance_create(root, name, *, out=None):
    """evlet instance NAME: an empty instance folder. value is its path."""
    from .instance import create_instance
    log = _Log(out)
    target = create_instance(Path(root), name)
    log(f'Instance created: {target}')
    return log.outcome(after=lock_state(root, name), value=target)


@logged('instance_archive', instance='name')
def instance_archive(root, name, *, yes=False, confirm=None, by='cli', reason='', apply=False, run=None, out=None):
    """Archive a stopped instance (evlet/cli/archives.py): a final backup, then its folder moves to the archive root.
    Nothing is deleted; evlet archives restore ID brings it back. value is the Archive."""
    from . import archives
    log, root = _Log(out), Path(root)
    if not (child(root, 'instances', name) / 'config.py').is_file():
        raise ValueError(f'Instance does not exist: {name}')
    if not _agreed(yes, confirm, f'Archive instance {name}? It stops being served; evlet archives restore brings it back.'):
        raise ValueError('Archiving an instance needs confirmation')
    before = lock_state(root, name)
    found = archives.archive_instance(root, name, by=by, reason=reason, apply=apply, run=run, out=log)
    log.step('archive')
    log(f'Restore it with: evlet archives restore {found.id}')
    return log.outcome(before=before, value=found)


@logged('instance_unarchive', instance=None)
def instance_unarchive(root, archive, *, name=None, out=None):
    """Bring an archived instance back into this project, under its old name or name. Only an instance archived from
    this project; refuses when the folder exists or its id is live. value is its path."""
    from . import archives
    from ..instances import read_project
    log, root = _Log(out), Path(root)
    found = archives.find(archive)
    record = read_project(root) or {}
    if found.kind != 'instance':
        raise ValueError(f'Archive {found.id} is a {found.kind}, not an instance')
    if found.project != record.get('id'):
        raise ValueError(f'Instance {found.id} was archived from project {found.project}, not this one')
    target = child(root, 'instances', name or Path(found.original or found.name).name)
    path = archives.unarchive(found.id, to=target, out=log)
    log.step('unarchive')
    return log.outcome(after=lock_state(root, path.name), value=path)


TESTS_SECONDS = 300
TESTS_LINES = 400


@logged('tests_run', instance=None)
def tests_run(root, target='', *, seconds=TESTS_SECONDS, out=None):
    """Run pytest in the project's .venv on apps/ or one app, for at most `seconds`.

    Keeps the last TESTS_LINES lines of output. value is the exit code, or None on timeout."""
    import os
    import subprocess
    from .setup import python_in
    from .project_files import inside
    log, root = _Log(out), Path(root)
    path = inside(root, 'apps/' + target if target else 'apps', roots=('apps',))
    python = python_in(root)
    if not python.is_file():
        raise ValueError(f'The project has no {python.relative_to(root)}; run evlet setup again')
    command = [str(python), '-m', 'pytest', '-q', '-p', 'no:cacheprovider', str(path.relative_to(root))]
    log('$ ' + ' '.join(command[1:]))
    environment = {key: value for key, value in os.environ.items() if key != 'EVLET_DELEGATED_PROJECT'}
    try:
        result = subprocess.run(command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=seconds, env=environment)
        code, output = result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired as expired:
        code, output = None, (expired.stdout or b'') + (expired.stderr or b'')
    lines = output.decode('utf-8', 'replace').splitlines()
    if len(lines) > TESTS_LINES:
        log(f'... {len(lines) - TESTS_LINES} earlier lines left out')
    for line in lines[-TESTS_LINES:]:
        log(line[:2000])
    if code is None:
        log(f'pytest ran longer than {seconds} seconds and was stopped')
    elif code == 1 and not lines or b'No module named pytest' in output:
        log(f'Install pytest in the project: {python.relative_to(root)} -m pip install pytest')
    return log.outcome(code == 0, value=code)


# App updates from the recorded Git source


# Git transports an app update may not use, as for evlet app --get: local files and external helpers.
GIT_PROTOCOLS = ('-c', 'protocol.file.allow=never', '-c', 'protocol.ext.allow=never')


def _git(path, *arguments, timeout=120):
    """Run git in an app folder with the clone's safety settings (evlet.cli.app.fetch_app); return its output."""
    import os
    import subprocess
    environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_CONFIG')}
    environment.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0', GIT_LFS_SKIP_SMUDGE='1')
    result = subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *GIT_PROTOCOLS, '-C', str(path), *arguments],
                            env=environment, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise ValueError(f'git {arguments[0]} failed in {path.name}: ' + (result.stderr.strip() or result.stdout.strip()))
    return result.stdout.strip()


def _app_target(root, instance, app, ref):
    """(app folder, current commit, target commit, commits between) for updating app to ref from its Git source."""
    import re
    path = child(Path(root), 'apps', app)
    state = lock_state(root, instance)
    if state is None or app not in state['apps']:
        raise ValueError(f'{app} is not installed in {instance}')
    if not (path / '.git').is_dir():
        raise ValueError(f'apps/{app} has no Git source: it was not fetched with evlet app --get, so it has nothing to update from')
    if not isinstance(ref, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', ref) or '..' in ref:
        raise ValueError('Name a tag, branch or commit, such as v1.2.0')
    if _git(path, 'status', '--porcelain'):
        raise ValueError(f'apps/{app} has local changes. Commit or remove them before updating it')
    current = _git(path, 'rev-parse', 'HEAD')
    _git(path, 'fetch', '--tags', '--no-recurse-submodules', 'origin')
    try:
        target = _git(path, 'rev-parse', '--verify', '--end-of-options', f'{ref}^{{commit}}')
    except ValueError:
        target = _git(path, 'rev-parse', '--verify', '--end-of-options', f'origin/{ref}^{{commit}}')
    commits = _git(path, 'log', '--oneline', '--no-decorate', '-n', '50', f'{current}..{target}').splitlines() if current != target else []
    return path, current, target, commits


@logged('app_update_plan')
def app_update_plan(root, instance, app, ref, *, trust=False, confirm=None, out=None):
    """The commits and migration plan for updating app to ref. Writes nothing; the app stays on its commit."""
    log = _Log(out)
    path, current, target, commits = _app_target(root, instance, app, ref)
    log(f'{app}: {current[:12]} -> {target[:12]} ({ref})')
    value = {'current': current, 'target': target, 'commits': commits}
    if current == target:
        log(f'{app} is already at {ref}.')
        return log.outcome(value=value)
    log(f'{len(commits)} new commit' + ('' if len(commits) == 1 else 's') + ':')
    for line in commits:
        log('  ' + line)
    _git(path, 'checkout', '--quiet', '--detach', target)
    try:
        migration_plan(root, instance, trust=trust, confirm=confirm, out=log)
    finally:
        _git(path, 'checkout', '--quiet', '--detach', current)
    return log.outcome(value=value)


@logged('app_update')
def app_update(root, instance, app, ref, *, trust=False, confirm=None, stop=None, start=None, healthy=None, out=None):
    """Update an installed app to ref from its Git source: plan, back up, stop, migrate, start, check /health.

    A failure after the backup restores the previous commit and the backup. Without stop/start/healthy the
    instance must not be served, since migrate needs its exclusive lock."""
    log = _Log(out)
    path, current, target, commits = _app_target(root, instance, app, ref)
    value = {'current': current, 'target': target, 'backup': None, 'restored': False}
    if current == target:
        log(f'{app} is already at {ref}; nothing to update.')
        return log.outcome(value=value)
    log(f'Updating {app} in {instance}: {current[:12]} -> {target[:12]} ({ref}), {len(commits)} commits')
    _git(path, 'checkout', '--quiet', '--detach', target)
    try:
        log.step('plan')
        migration_plan(root, instance, trust=trust, confirm=confirm, out=log)
    except BaseException:
        _git(path, 'checkout', '--quiet', '--detach', current)
        log(f'The migration plan failed; {app} is back on {current[:12]} and nothing else changed.')
        raise
    before = lock_state(root, instance)
    saved = backup_create(root, instance, out=log).backup
    value['backup'] = saved
    if stop is not None:
        stop()
        log.step('stop')
    try:
        migrate(root, instance, trust=True, out=log)
        log.step('migrate')
        if start is not None:
            start()
            log.step('start')
        if healthy is not None and not healthy():
            raise ValueError(f'{instance} did not answer /health after the update')
        log.step('health')
    except Exception as exc:
        log(f'The update failed: {exc}. Restoring {app} {current[:12]} and the backup {saved}.')
        try:
            if stop is not None:
                stop()
            _git(path, 'checkout', '--quiet', '--detach', current)
            backup_restore(root, instance, saved, yes=True, out=log)
            value['restored'] = True
        finally:
            if start is not None:
                start()  # whatever the rollback reached, the instance runs again
        return log.outcome(False, backup=saved, before=before, after=lock_state(root, instance), value=value)
    log(f'{app} in {instance} runs {ref} ({target[:12]}).')
    return log.outcome(backup=saved, before=before, after=lock_state(root, instance), value=value)
