"""An instance's own apps, in instances/NAME/custom_apps (docs/guides/custom-apps.md).

    custom_apps/APP            the app the instance runs, once installed
    custom_apps/.drafts/APP    its next version, which the instance's MCP tools write; nothing of it runs
    custom_apps/.previous/APP  the version apply() replaced, until the new one answers

apply() is the one step that runs a draft: it plans, commits, stops the instance, swaps the folders, installs and
starts it again, and puts everything back when a step fails.
"""

import hashlib
import os
from pathlib import Path
import shutil

from ..packages import CUSTOM_APPS, read_package, validate_url
from .project import child, instance_guard, valid_name

DRAFTS, PREVIOUS = '.drafts', '.previous'
AUTHOR = ('-c', 'user.name=Evlet', '-c', 'user.email=evlet@localhost')


def apps_folder(root, instance, *, make=False):
    path = child(Path(root), 'instances', instance)
    if not (path / 'config.py').is_file():
        raise ValueError(f'Instance does not exist: {instance}')
    folder = path / CUSTOM_APPS
    for item in (folder, folder / DRAFTS, folder / PREVIOUS):
        if item.is_symlink():
            raise ValueError(f'{item.relative_to(path)} cannot be a symbolic link')
    if make:
        (folder / DRAFTS).mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def installed(root, instance):
    from .core import lock_state
    return (lock_state(root, instance) or {'apps': {}})['apps']


def free_name(root, instance, name):
    """Refuse a name the project's apps, or another app of this instance, already has."""
    valid_name(name)
    folder = apps_folder(root, instance)
    if (Path(root) / 'apps' / name).exists() or name in installed(root, instance):
        raise ValueError(f'There is an app named {name} already; choose another name')
    if (folder / name).exists() or (folder / DRAFTS / name).exists():
        raise ValueError(f'This instance has a custom app named {name} already')


def digest(folder):
    """The SHA-256 of an app folder's source files, or None when its files cannot be listed."""
    from ..packages import Package
    layout = 'flat' if (folder / '__init__.py').is_file() else 'legacy'
    try:
        return Package(folder, folder.name, '0', '', (), layout, custom=True).source_digest()
    except (OSError, ValueError):
        return None


def refuse_shared(root):
    from ..instances import custom_apps_refusal
    if refused := custom_apps_refusal(root):
        raise ValueError(refused)


# ---------- drafts ----------

def listing(root, instance):
    """The instance's custom apps: what is installed, whether a draft waits, and the repository each is connected to."""
    folder, found = apps_folder(root, instance), []
    locked = {name: entry for name, entry in installed(root, instance).items() if entry.get('custom')}
    names = {item.name for base in (folder, folder / DRAFTS) if base.is_dir() for item in base.iterdir()
             if item.is_dir() and not item.is_symlink() and not item.name.startswith('.')}
    for name in sorted(names | locked.keys()):
        entry, draft = locked.get(name), folder / DRAFTS / name
        source = draft if draft.is_dir() else folder / name
        found.append({'app': name, 'installed': entry is not None, 'version': entry['version'] if entry else None,
                      'commit': entry['commit'] if entry else None, 'draft': digest(draft) if draft.is_dir() else None,
                      'repository': repository(source)})
    return found


def repository(path):
    """The URL the app's folder is connected to, or None."""
    from .core import _git
    if not (path / '.git').is_dir():
        return None
    try:
        return _git(path, 'config', '--get', 'remote.origin.url') or None
    except ValueError:
        return None


def draft(root, instance, name):
    """The draft folder of a custom app, copied from the installed version when there is none yet."""
    valid_name(name)
    folder = apps_folder(root, instance, make=True)
    target, live = folder / DRAFTS / name, folder / name
    if target.is_dir():
        return target
    if live.is_symlink() or not live.is_dir():
        raise ValueError(f'This instance has no custom app named {name}')
    entry = installed(root, instance).get(name)
    if entry is not None and not entry.get('custom'):
        raise ValueError(f'{name} is an app of the project, not a custom app of this instance')
    temporary = folder / DRAFTS / f'.copy-{name}'
    shutil.rmtree(temporary, ignore_errors=True)
    shutil.copytree(live, temporary, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
    os.rename(temporary, target)
    return target


def create(root, instance, name):
    from .app import create_app
    refuse_shared(root)
    free_name(root, instance, name)
    return create_app(Path(root), name, folder=apps_folder(root, instance, make=True) / DRAFTS)


def fetch(root, instance, url, *, live=False):
    """Clone an app into the instance's drafts (live: into custom_apps itself, for the server shell). Runs none of its code."""
    from .app import fetch_app
    refuse_shared(root)
    folder = apps_folder(root, instance, make=True)
    package = fetch_app(Path(root), url, return_package=True, folder=folder if live else folder / DRAFTS)
    try:
        if (Path(root) / 'apps' / package.name).exists() or package.name in installed(root, instance) or \
                (folder / (DRAFTS if live else '') / package.name).exists():
            raise ValueError(f'There is an app named {package.name} already')
    except ValueError:
        shutil.rmtree(package.path)  # the clone made just now
        raise
    return package


def discard(root, instance, name):
    """Remove an app's draft; the installed version stays."""
    target = apps_folder(root, instance) / DRAFTS / valid_name(name)
    if not target.is_dir():
        raise ValueError(f'{name} has no draft')
    shutil.rmtree(target)


def files_root(root, instance, name):
    """The folder whose NAME/... the file tools read: the drafts, or custom_apps when the app has no draft."""
    folder = apps_folder(root, instance)
    valid_name(name)
    for base in (folder / DRAFTS, folder):
        if (base / name).is_dir() and not (base / name).is_symlink():
            return base
    raise ValueError(f'This instance has no custom app named {name}')


# ---------- its Git repository ----------

def commit(path, message):
    """Commit everything in a draft, making its repository the first time. Returns the commit."""
    from .core import _git
    if not (path / '.git').is_dir():
        _git(path, '-c', 'init.defaultBranch=main', 'init', '--quiet')
    _git(path, 'add', '--all')
    if _git(path, 'status', '--porcelain'):
        _git(path, *AUTHOR, 'commit', '--quiet', '-m', message)
    return _git(path, 'rev-parse', 'HEAD')


def pull(root, instance, name, ref='main', out=None):
    """Put the draft of an app at a branch, tag or commit of its repository. Nothing of it runs."""
    import re
    from .core import _Log, _git
    refuse_shared(root)
    log = _Log(out)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', ref) or '..' in ref:
        raise ValueError('Name a tag, branch or commit, such as main or v1.2.0')
    fresh = not (apps_folder(root, instance) / DRAFTS / name).is_dir()
    path = draft(root, instance, name)
    try:
        if repository(path) is None:
            raise ValueError(f'{name} is not connected to a repository yet; push it to one first')
        if _git(path, 'status', '--porcelain'):
            raise ValueError(f'{name} has changes that are not applied yet. Apply or discard its draft first')
        current = _git(path, 'rev-parse', 'HEAD')
        _git(path, 'fetch', '--tags', '--no-recurse-submodules', 'origin')
        for candidate in (f'refs/remotes/origin/{ref}', f'refs/tags/{ref}', ref):
            try:
                target = _git(path, 'rev-parse', '--verify', '--end-of-options', candidate + '^{commit}')
                break
            except ValueError:
                continue
        else:
            raise ValueError(f'{ref} is not a branch, tag or commit of {repository(path)}')
        # Commits made here and never pushed would be out of reach after the checkout.
        if _git(path, 'rev-list', '--max-count=1', current, '--not', target, '--remotes', '--tags'):
            raise ValueError(f'{name} has commits that are not in its repository. Push them first')
        _git(path, 'checkout', '--quiet', '--detach', target)
        read_package(path, custom=True)
    except BaseException:
        if fresh:
            shutil.rmtree(path, ignore_errors=True)
        raise
    log(f'{name}: draft at {target[:12]} ({ref}), was {current[:12]}')
    return log.outcome(value={'app': name, 'from': current, 'to': target})


def push(root, instance, name, url='', branch='main', out=None):
    """Push the installed version's commits to the app's own repository; url connects it the first time. Never forces."""
    import re
    from .core import _Log, _git
    log = _Log(out)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', branch) or '..' in branch:
        raise ValueError('Name a branch, such as main')
    entry, path = installed(root, instance).get(name), apps_folder(root, instance) / valid_name(name)
    if entry is None or not entry.get('custom'):
        raise ValueError(f'{name} is not an installed custom app of this instance. Apply it first')
    if not (path / '.git').is_dir():
        raise ValueError(f'{name} has no commits yet. Apply a change to it first')
    current = repository(path)
    if url:
        validate_url(url)
        _git(path, 'remote', *(('add', 'origin', url) if current is None else ('set-url', 'origin', url)))
    elif current is None:
        raise ValueError(f'{name} is not connected to a repository. Give the url of an empty one')
    try:
        _git(path, 'push', 'origin', f'HEAD:refs/heads/{branch}')
    except BaseException:
        if url:  # keep the connection it had
            _git(path, 'remote', *(('remove', 'origin') if current is None else ('set-url', 'origin', current)))
        raise
    log(f'Pushed {name} {_git(path, "rev-parse", "HEAD")[:12]} to {branch} of {url or current}')
    return log.outcome(value={'app': name, 'repository': url or current, 'branch': branch})


# ---------- apply ----------

def _matches(folder, name, entry):
    from ..packages import portable_lock_entry
    try:
        return read_package(folder, custom=True).locked() == portable_lock_entry(name, entry)
    except (OSError, ValueError):
        return False


def settle(root, instance):
    """After an apply that was cut off (a crash, a power failure): bring back the version apps.lock records."""
    folder = apps_folder(root, instance)
    before = folder / PREVIOUS
    if not before.is_dir():
        return []
    restored = []
    for name, entry in installed(root, instance).items():
        previous, live = before / name, folder / name
        if not entry.get('custom') or not previous.is_dir() or live.is_dir() and _matches(live, name, entry):
            continue
        if _matches(previous, name, entry):
            with instance_guard(folder.parent):
                _swap_back(folder, name)
            restored.append(name)
    return restored


def _swap(folder, name):
    """The draft becomes the app; the app it replaces waits in .previous."""
    previous = folder / PREVIOUS / name
    previous.parent.mkdir(mode=0o700, exist_ok=True)
    shutil.rmtree(previous, ignore_errors=True)
    if (folder / name).exists():
        os.rename(folder / name, previous)
    os.rename(folder / DRAFTS / name, folder / name)


def _swap_back(folder, name):
    """Undo _swap: the app that failed is the draft again."""
    live, waiting = folder / name, folder / DRAFTS / name
    if live.exists():
        if waiting.exists():
            shutil.rmtree(waiting)
        os.rename(live, waiting)
    if (folder / PREVIOUS / name).exists():
        os.rename(folder / PREVIOUS / name, live)


def apply(root, instance, name, *, message='', expected=None, stop=None, start=None, healthy=None, out=None):
    """Install the draft of a custom app, or update the installed app to it.

    Migrations come from the models as evlet makemigration writes them. expected: the draft's digest that was
    approved; another draft is refused. stop, start and healthy run and check the instance's process."""
    from ..builds import prepare
    from ..instances import read_lock
    from ..packages import custom_sources, resolve_packages
    from .core import _Log, backup_restore, lock_state
    from .install import install, plan, write_migration
    root, log = Path(root), _Log(out)
    refuse_shared(root)
    settle(root, instance)
    folder = apps_folder(root, instance, make=True)
    path = draft(root, instance, name)
    if expected is not None and digest(path) != expected:
        raise ValueError(f'The draft of {name} changed after it was approved. Look at it again, then apply it')
    package = read_package(path, custom=True)
    before = lock_state(root, instance)
    entry = before['apps'].get(name) if before else None
    if package.name != name:
        raise ValueError(f'pyproject.toml names the app {package.name}; keep the name {name}')
    if entry is None and (root / 'apps' / name).exists() or entry is not None and not entry.get('custom'):
        raise ValueError(f'The project has an app named {name}; a custom app needs another name')
    if entry is not None:
        result, suggestions, packages, _ = plan(root, instance, trust=True, custom={name: path})
        migration, code = suggestions[name]
        if code:
            package = next(item for item in packages if item.name == name)
            if package.layout != 'flat' or (path / 'migrations.py').exists():
                raise ValueError(f'{name} needs a migration for its changed models. Add this to its migrations:\n{code}')
            target, review = write_migration(package, instance, migration, code)
            where = f'{name}/{target.relative_to(path).as_posix()}'
            log(f'Wrote the migration {where}')
            if review:
                raise ValueError(f'Finish the migration {where} in the draft: replace each ... and remove the notes, then apply again')
        log.step('plan')
    else:
        # Build it beside the running instance, so an app that cannot load never stops anything.
        locked = read_lock(folder.parent)
        prepare(root, resolve_packages(root, sorted({*locked['apps'], name}), custom={**custom_sources(root, folder.parent, locked), name: path}))
        log.step('build')
    revision = commit(path, message or (f'Update {name}' if entry else f'Add {name}'))
    log(f'{name}: {"updating to" if entry else "installing"} {package.version} ({revision[:12]})')
    backup, swapped = None, False
    try:
        if stop is not None:
            stop()
            log.step('stop')
        with instance_guard(folder.parent):
            _swap(folder, name)
            swapped = True
            try:
                done = install(root, instance, app_name=name, trust=True, held=True)
            except BaseException:
                _swap_back(folder, name)
                swapped = False
                raise
        backup = done['backup']
        log.step('install')
        if backup:
            log('Backup: ' + backup)
        if start is not None:
            start()
            log.step('start')
        if healthy is not None and not healthy():
            raise ValueError(f'{instance} did not answer /health with the new {name}')
    except Exception as exc:
        log(f'Applying {name} failed: {exc}')
        try:
            if swapped and backup:
                if stop is not None:
                    stop()
                backup_restore(root, instance, backup, yes=True, out=log)
                with instance_guard(folder.parent):
                    _swap_back(folder, name)
            log(f'The instance is back as it was; the draft of {name} is kept.' if backup or not swapped else
                f'{name} stays installed: there was no database to go back to.')
        finally:
            if start is not None:
                start()
        return log.outcome(False, backup=backup, before=before, after=lock_state(root, instance), value={'app': name, 'error': str(exc)})
    shutil.rmtree(folder / PREVIOUS / name, ignore_errors=True)
    log(f'{name} {package.version} is {"updated" if entry else "installed"} in {instance}.')
    return log.outcome(backup=backup, before=before, after=lock_state(root, instance), value={'app': name, 'commit': revision})


# ---------- the calls of an instance's MCP tools, answered by the project endpoint ----------

def text(arguments, key, default=None):
    value = arguments.get(key, default)
    if not isinstance(value, str) or value == '' and default is None:
        raise ValueError(f'Send {key}')
    return value


class CustomApps:
    """The tools of evlet/app_tools.py for one instance at a time. runtime is the project endpoint's Runtime; instance is
    the one whose key the call carried, never a name the call sends."""

    def __init__(self, runtime):
        self.runtime, self.root = runtime, runtime.root

    def call(self, instance, name, arguments):
        from ..instances import custom_apps_refusal, read_instance
        self.runtime.instance(instance)
        if refused := custom_apps_refusal(self.root, read_instance(self.root / 'instances' / instance)):
            raise ValueError(refused)
        method = getattr(self, 'do_' + name, None) if isinstance(name, str) else None
        if method is None or not isinstance(arguments, dict):
            raise ValueError('Unknown custom app tool')
        active = self.runtime.active
        if name in ('create', 'write', 'delete', 'discard') and active is not None and active.kind.startswith('custom_app_'):
            raise ValueError(f'Operation {active.id} is running. Wait for it to finish, then try again')
        return method(instance, arguments)

    def launch(self, instance, kind, arguments, work):
        from types import SimpleNamespace
        context = SimpleNamespace(origin='mcp', user=None, readonly=True, _tx=None)
        return self.runtime.launch(context, 'custom_app_' + kind, instance, arguments, work)

    def do_list(self, instance, arguments):
        own = installed(self.root, instance)
        return {'apps': listing(self.root, instance), 'project_apps': sorted(name for name, entry in own.items() if not entry.get('custom'))}

    def do_status(self, instance, arguments):
        number = arguments.get('operation')
        if type(number) is not int:
            raise ValueError('Send operation, the number a tool answered with')
        found = self.runtime.live(self.runtime.log.operation(number))
        if found is None or found['instance'] != instance or not found['kind'].startswith('custom_app_'):
            raise ValueError(f'This instance has no custom app operation {number}')
        return {**{key: found[key] for key in ('kind', 'arguments', 'result', 'started', 'finished', 'error')},
                'operation': number, 'output': found['output'][-200:]}

    def do_create(self, instance, arguments):
        name = text(arguments, 'app')
        create(self.root, instance, name)
        return self.do_files(instance, {'app': name})

    def do_files(self, instance, arguments):
        from . import project_files
        name = text(arguments, 'app')
        base = files_root(self.root, instance, name)
        found = project_files.listing(base, name, roots=(name,))
        return {'app': name, 'draft': base.name == DRAFTS, 'files': [item.split('/', 1)[1] for item in found['files']], 'truncated': found['truncated']}

    def do_read(self, instance, arguments):
        from . import project_files
        name, path = text(arguments, 'app'), text(arguments, 'path')
        base = files_root(self.root, instance, name)
        return {**project_files.read(base, f'{name}/{path}', roots=(name,)), 'path': path, 'draft': base.name == DRAFTS}

    def do_write(self, instance, arguments):
        from . import project_files
        name, files = text(arguments, 'app'), arguments.get('files')
        if not isinstance(files, dict) or not files or not all(isinstance(value, str) for value in files.values()):
            raise ValueError('Send files as {path: text}')
        base = draft(self.root, instance, name).parent
        for path in files:  # every path first: a refused one leaves nothing half written
            project_files.inside(base, f'{name}/{path}', roots=(name,))
        for path, value in files.items():
            project_files.write(base, f'{name}/{path}', value, roots=(name,))
        return {'app': name, 'written': sorted(files)}

    def do_delete(self, instance, arguments):
        from . import project_files
        name, path = text(arguments, 'app'), text(arguments, 'path')
        project_files.delete(draft(self.root, instance, name).parent, f'{name}/{path}', roots=(name,))
        return {'app': name, 'deleted': path}

    def do_discard(self, instance, arguments):
        discard(self.root, instance, text(arguments, 'app'))
        return {'discarded': arguments['app']}

    def do_fetch(self, instance, arguments):
        from .core import Outcome
        url = validate_url(text(arguments, 'url'))

        def work(out):
            package = fetch(self.root, instance, url)
            out(f'Fetched {package.name} {package.version} as a draft; none of its code ran. Apply it with custom_app_apply')
            return Outcome(True, value={'app': package.name})
        return self.launch(instance, 'fetch', {'url': url}, work)

    def do_pull(self, instance, arguments):
        name, ref = text(arguments, 'app'), text(arguments, 'ref', 'main')
        return self.launch(instance, 'pull', {'app': name, 'ref': ref}, lambda out: pull(self.root, instance, name, ref, out=out))

    def do_push(self, instance, arguments):
        name, url, branch = text(arguments, 'app'), text(arguments, 'url', ''), text(arguments, 'branch', 'main')
        return self.launch(instance, 'push', {'app': name, 'url': url, 'branch': branch},
                           lambda out: push(self.root, instance, name, url, branch, out=out))

    def do_apply(self, instance, arguments):
        runtime, name = self.runtime, text(arguments, 'app')
        message, expected = text(arguments, 'message', ''), arguments.get('expected')
        serving = runtime.child(instance).wanted

        def work(out):
            return apply(self.root, instance, name, message=message, expected=expected, out=out,
                         stop=lambda: runtime.supervisor.stop(instance),
                         start=(lambda: runtime.supervisor.start(instance)) if serving else None,
                         healthy=(lambda: runtime.healthy(instance)) if serving else None)
        return self.launch(instance, 'apply', {'app': name, 'message': message}, work)
