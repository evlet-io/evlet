"""evlet export and evlet import: a project, or one instance, as one portable zip (docs/operations/export.md).

The zip holds project.json, the owner's app sources in apps/, and each instance's config.py, routes.py, apps.lock,
database set (one snapshot per instance, as evlet backup takes it), files/, sites/ and its own apps in custom_apps/.
manifest.json lists the SHA-256 of every other member. Never in it: .venv, builds, node_modules, __pycache__, data/backups, project.db,
.evlet/ (control and management tokens) and, unless asked, secret.key. Evlet itself is reinstalled, not packed.

Only the owner's own apps may leave: an app is proprietary when its pyproject.toml says [tool.evlet] proprietary =
true, its hooks.py passes AppDefinition(..., proprietary=True), or its source starts with one of protected_sources.
"""

import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile

from ..packages import CUSTOM_APPS
from .project import child, instance_guard, valid_name

FORMAT = 1
MANIFEST = 'manifest.json'
# Folder and file names never packed from apps/: environments, builds and caches.
SKIPPED = frozenset(('.venv', 'node_modules', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache'))
# What an instance folder contributes besides its database set; everything else in it stays on the server.
INSTANCE_FILES = ('config.py', 'routes.py', 'apps.lock')
INSTANCE_FOLDERS = ('files', 'sites')
SECRET_KEY = 'secret.key'
NO_SECRET_WARNING = ('secret.key is not in the export. Without it, the saved connector, mailbox and two-step sign-in '
                     'secrets will not open after import; set them again there. Pass --with-secret-key to include it.')
WITH_SECRET_WARNING = 'The export holds secret.key: keep the zip as safe as the server itself.'
MEMBER_LIMIT = 200_000


class Proprietary(ValueError):
    """Export refused: apps holds the names of the proprietary apps in scope."""

    def __init__(self, apps):
        self.apps = tuple(apps)
        super().__init__('Export refused: these apps are proprietary and may not leave this server: ' + ', '.join(self.apps)
                         + '. Only a project or instance whose apps are all your own can be exported.')


# ---------- what is in scope, and the proprietary check ----------

def protected_sources(root):
    """The source prefixes whose apps never leave the server.

    The seam for the server agent: it keeps the list in agent.json and writes it into each project's
    .evlet/endpoint.json (protected_sources), as it writes trusted_keys. Without an agent, the owner edits that file."""
    from .endpoint import read_settings
    return tuple(read_settings(root).get('protected_sources', ()))


def scope(root, instance=None):
    """(app names, instance names) an export of the project, or of one instance, takes."""
    from ..instances import read_lock
    from ..packages import custom_sources, resolve_packages
    from .endpoint import instance_names
    root = Path(root)
    if instance is None:
        instances = instance_names(root)
        apps = sorted(path.name for path in (root / 'apps').iterdir()
                      if path.is_dir() and not path.name.startswith('.') and path.name not in SKIPPED)
        return apps, instances
    path = child(root, 'instances', instance)
    if not (path / 'config.py').is_file():
        raise ValueError(f'Instance does not exist: {instance}')
    locked = read_lock(path)
    # The local apps those depend on come along; Python packages from an index are reinstalled.
    packages = resolve_packages(root, sorted(locked['apps']), check_installed=False, custom=custom_sources(root, path, locked))
    return sorted(package.name for package in packages if not package.custom), [instance]


def custom_apps(root, instances):
    """{instance: {app: folder}} of the apps in each instance's custom_apps, installed or not; drafts are not among them."""
    from ..instances import read_lock
    from ..packages import custom_sources
    found = {}
    for name in instances:
        path = child(root, 'instances', name)
        if apps := custom_sources(root, path, read_lock(path)):
            found[name] = dict(sorted(apps.items()))
    return found


def declared_proprietary(path):
    """Whether hooks.py declares AppDefinition(..., proprietary=...) with anything but a literal False.

    It reads the file without running it, so an export never runs app code. A value Evlet cannot read counts as
    proprietary: the check fails closed."""
    for hooks in (path / path.name / 'hooks.py', path / 'hooks.py'):
        if not hooks.is_file() or hooks.is_symlink():
            continue
        try:
            tree = ast.parse(hooks.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, SyntaxError, ValueError):
            return True
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', None)
            if name != 'AppDefinition':
                continue
            for keyword in node.keywords:
                if keyword.arg == 'proprietary' and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False):
                    return True
                if keyword.arg is None:  # AppDefinition(**values): it cannot be read without running it
                    return True
    return False


def proprietary_apps(root, apps, instances=()):
    """The apps that may not be exported, sorted: declared proprietary, or from a protected source. They are among apps
    and the custom apps of instances.

    The sources come from each instance's apps.lock and, for an app no instance has installed, from its checkout."""
    from ..instances import read_lock
    from ..packages import read_package
    root = Path(root)
    prefixes = protected_sources(root)
    sources = {}
    for name in instances:
        try:
            locked = read_lock(child(root, 'instances', name))['apps']
        except ValueError:
            continue
        for app, entry in locked.items():
            # A custom app and an app of the project may share a name.
            sources.setdefault((name if entry.get('custom') else None, app), set()).add(entry['source'])
    paths = {(None, app): child(root, 'apps', app) for app in apps}
    paths.update({(name, app): path for name, found in custom_apps(root, instances).items() for app, path in found.items()})
    refused = set()
    for (instance, app), path in paths.items():
        package = read_package(path, custom=instance is not None)
        known = set(sources.get((instance, app), ()))
        if prefixes:
            known.add(package.locked()['source'])
        if package.proprietary or declared_proprietary(path) or any(source.startswith(prefixes) for source in known if prefixes):
            refused.add(app)
    return sorted(refused)


def check(root, instance=None):
    """Refuse an export whose scope holds a proprietary app. Returns (apps, instances) otherwise."""
    apps, instances = scope(root, instance)
    refused = proprietary_apps(root, apps, instances)
    if refused:
        raise Proprietary(refused)
    return apps, instances


# ---------- export ----------

def _members(folder, prefix, *, skip=SKIPPED):
    """(path, arcname) of each regular file under folder, sorted. Symbolic links are left out, as evlet backup does."""
    for directory, folders, names in os.walk(folder):
        here = Path(directory)
        folders[:] = sorted(name for name in folders if name not in skip and not (here / name).is_symlink()
                            and not (here / name / 'pyvenv.cfg').exists())
        for name in sorted(names):
            path = here / name
            if path.is_symlink() or not path.is_file() or name.endswith(('.pyc', '.pyo')):
                continue
            yield path, prefix + '/' + path.relative_to(folder).as_posix()


def _digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _app_names(apps, custom):
    """The apps of an export for its messages; a custom app as APP (custom, INSTANCE)."""
    return ', '.join([*apps, *(f'{app} (custom, {name})' for name, found in sorted(custom.items()) for app in found)]) or 'none'


def default_name(root, instance=None):
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    return f'{Path(root).name}{"-" + instance if instance else ""}-{stamp}.zip'


def export(root, out=None, *, instance=None, with_secret_key=False, log=print):
    """Write the project, or one instance with the apps it needs, to one zip. Returns the zip's path.

    out is a file or an existing folder (default: a name with the time in the current folder)."""
    from ..framework import version
    from ..instances import instance_identity, read_project
    from ..writes import copy_set, files, require_space
    root = Path(root)
    apps, instances = check(root, instance)
    own = custom_apps(root, instances)
    record = read_project(root)
    if record is None:
        raise ValueError('This project has no project.json yet; run evlet project first')
    target = Path(out) if out else Path.cwd() / default_name(root, instance)
    if target.is_dir():
        target = target / default_name(root, instance)
    if target.suffix != '.zip':
        raise ValueError('Name the export FILE.zip')
    if target.exists():
        raise ValueError(f'{target} already exists')
    size = sum(item.stat().st_size for name in instances for item in files(root / 'instances' / name / 'data/database.sqlite3')
               if item.is_file())
    with tempfile.TemporaryDirectory(prefix='.export-', dir=target.parent) as directory:
        stage = Path(directory)
        require_space(stage, 2 * size + 16 * 2**20, 'write the export')
        entries, identities = [], {}
        for name in instances:
            path = child(root, 'instances', name)
            main = path / 'data/database.sqlite3'
            if (path / '.install-journal.json').exists():
                raise ValueError(f'{name} has an interrupted installation; run evlet migrate {name} first')
            entries.append((path / 'config.py', f'instances/{name}/config.py'))
            for relative in INSTANCE_FILES[1:]:
                if (path / relative).is_file() and not (path / relative).is_symlink():
                    entries.append((path / relative, f'instances/{name}/{relative}'))
            if main.is_file():
                snapshot = stage / name / 'database.sqlite3'
                snapshot.parent.mkdir()
                with instance_guard(path, serving=True):
                    written = copy_set(main, snapshot)  # one snapshot of the four files, taken while it serves
                identities[name] = (instance_identity(path) or {}).get('id')
                for item in written:
                    if item.name.endswith('.manifest.json'):
                        continue
                    entries.append((item, f'instances/{name}/data/{item.name}'))
            for folder in INSTANCE_FOLDERS:
                if (path / folder).is_dir() and not (path / folder).is_symlink():
                    entries.extend(_members(path / folder, f'instances/{name}/{folder}', skip=()))
            for app, folder in own.get(name, {}).items():
                entries.extend(_members(folder, f'instances/{name}/{CUSTOM_APPS}/{app}'))
            if with_secret_key and (path / SECRET_KEY).is_file() and not (path / SECRET_KEY).is_symlink():
                entries.append((path / SECRET_KEY, f'instances/{name}/{SECRET_KEY}'))
        for app in apps:
            entries.extend(_members(child(root, 'apps', app), f'apps/{app}'))
        entries.insert(0, (root / 'project.json', 'project.json'))
        manifest = {'format': FORMAT, 'kind': 'instance' if instance else 'project', 'evlet': version(),
                    'project': {'id': record['id'], 'name': root.name}, 'instances': identities, 'apps': apps,
                    'custom_apps': {name: sorted(found) for name, found in own.items()},
                    'with_secret_key': bool(with_secret_key),
                    'created': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'files': {arcname: _digest(path) for path, arcname in entries}}
        staged = stage / 'export.zip'
        descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'wb') as raw, zipfile.ZipFile(raw, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2, sort_keys=True) + '\n')
            for path, arcname in entries:
                info = zipfile.ZipInfo.from_file(path, arcname)
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(path, 'rb') as source, archive.open(info, 'w', force_zip64=True) as sink:
                    shutil.copyfileobj(source, sink, 2**20)
        os.replace(staged, target)
    log(f'Exported {"instance " + instance if instance else "project " + root.name} to {target}')
    log(f'Apps: {_app_names(apps, own)}; instances: {", ".join(instances) or "none"}')
    log(WITH_SECRET_WARNING if with_secret_key else NO_SECRET_WARNING)
    return target


# ---------- import ----------

def _safe_name(name):
    path = PurePosixPath(name)
    if not name or '\\' in name or path.is_absolute() or '..' in path.parts or any(ord(char) < 32 for char in name) \
            or path.parts[0] not in ('project.json', 'apps', 'instances', MANIFEST):
        raise ValueError(f'The export holds a member it may not: {name!r}')
    return path


def read_manifest(archive):
    """The manifest of an open export, after checking every member against it: names, SHA-256 and nothing extra."""
    infos = archive.infolist()
    if len(infos) > MEMBER_LIMIT:
        raise ValueError('The export holds too many files')
    try:
        manifest = json.loads(archive.read(MANIFEST))
    except KeyError:
        raise ValueError('This zip is not an Evlet export: it has no manifest.json') from None
    except ValueError:
        raise ValueError('manifest.json is not valid JSON') from None
    if not isinstance(manifest, dict) or manifest.get('format') != FORMAT or manifest.get('kind') not in ('project', 'instance') \
            or not isinstance(manifest.get('files'), dict) or not isinstance(manifest.get('instances'), dict) \
            or not isinstance(manifest.get('project'), dict) or not isinstance(manifest.get('custom_apps', {}), dict):
        raise ValueError(f'manifest.json is not an Evlet export of format {FORMAT}')
    names = set()
    for info in infos:
        _safe_name(info.filename)
        if info.is_dir() or info.filename == MANIFEST:
            continue
        if stat.S_ISLNK(info.external_attr >> 16):
            raise ValueError(f'The export holds a symbolic link: {info.filename}')
        if info.filename in names:
            raise ValueError(f'The export holds {info.filename} twice')
        names.add(info.filename)
    if names != set(manifest['files']):
        extra, missing = sorted(names - set(manifest['files'])), sorted(set(manifest['files']) - names)
        raise ValueError('The export does not match its manifest: ' + '; '.join(
            part for part in (extra and 'not listed: ' + ', '.join(extra[:5]), missing and 'missing: ' + ', '.join(missing[:5])) if part))
    for name in sorted(names):
        digest = hashlib.sha256()
        with archive.open(name) as stream:
            for block in iter(lambda: stream.read(2**20), b''):
                digest.update(block)
        if digest.hexdigest() != manifest['files'][name]:
            raise ValueError(f'{name} does not match its SHA-256 in manifest.json: the export is damaged or was changed')
    for name in manifest['instances']:
        valid_name(name)
    return manifest


def live_ids(directory):
    """{id: where} of the projects and instances live next to directory.

    Projects on one server sit side by side (under an agent, in <root>/projects/), so the folders beside the target
    are the server's projects."""
    import sqlite3
    from ..instances import instance_identity, read_project
    found = {}
    parent = Path(directory).parent
    for project in sorted(parent.iterdir()) if parent.is_dir() else ():
        if project.name.startswith('.') or not project.is_dir() or project.is_symlink():
            continue
        try:
            record = read_project(project)
        except ValueError:
            record = None
        if record is not None:
            found.setdefault(record['id'], f'project {project}')
        for path in sorted((project / 'instances').iterdir()) if (project / 'instances').is_dir() else ():
            try:
                identity = instance_identity(path)
            except (OSError, ValueError, sqlite3.Error):
                continue
            if identity is not None:
                found.setdefault(identity['id'], f'instance {path}')
    return found


def _extract(archive, manifest, stage):
    for name in sorted(manifest['files']):
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        info = archive.getinfo(name)
        private = name.startswith('instances/') and (name.split('/')[2] in ('data', SECRET_KEY))
        mode = 0o600 if private else 0o755 if (info.external_attr >> 16) & 0o111 else 0o644
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(descriptor, 'wb') as sink, archive.open(info) as source:
            shutil.copyfileobj(source, sink, 2**20)
    for path in (stage / 'instances').iterdir() if (stage / 'instances').is_dir() else ():
        path.chmod(0o700)
        (path / 'data').mkdir(mode=0o700, exist_ok=True)
        (path / 'files').mkdir(exist_ok=True)


def build(root, log=print):
    """Build the imported apps in the project's own .venv, as evlet build --trust would there."""
    import subprocess
    from .setup import python_in
    if (root / '.venv' / 'evlet-project.json').is_file():
        result = subprocess.run([str(python_in(root)), '-P', '-m', 'evlet', 'build', '--trust', '--project', str(root)],
                                capture_output=True, text=True, cwd=root)
        if result.returncode:
            raise ValueError('Building the imported apps failed: ' + (result.stderr or result.stdout).strip())
        log(result.stdout.strip())
        return
    from .core import build as build_here
    build_here(root, trust=True, out=log)


def import_export(source, directory=None, *, new_ids=False, trust=False, confirm=None, log=print):
    """Recreate a project from an export: check the manifest, refuse ids live on this server unless new_ids, install
    its Evlet in a new .venv, build its apps and put it at directory. Returns the project's path."""
    from ..writes import backup_members, require_space
    from .project import new_project_id
    from .setup import create_environment
    source = Path(source)
    if not source.is_file():
        raise ValueError(f'No export at {source}')
    with zipfile.ZipFile(source) as archive:
        manifest = read_manifest(archive)
        target = Path(directory or manifest['project'].get('name') or source.stem).absolute()
        if target.exists():
            raise ValueError(f'{target} already exists; name a new folder: evlet import {source.name} DIRECTORY')
        target.parent.mkdir(parents=True, exist_ok=True)
        if not new_ids:
            live = live_ids(target)
            clashes = [f'{manifest["project"]["id"]} ({live[manifest["project"]["id"]]})'] if manifest['project'].get('id') in live else []
            clashes += [f'{value} ({live[value]})' for value in manifest['instances'].values() if value in live]
            if clashes:
                raise ValueError('These ids are already live on this server: ' + ', '.join(clashes)
                                 + '. Import with --new-ids to give the copy its own ids')
        apps = _app_names(manifest.get('apps') or (), manifest.get('custom_apps', {}))
        if not (trust or (confirm is not None and confirm(f'Trust and build the apps in this export ({apps})?'))):
            raise ValueError('Import builds the apps in the export, which runs their code; review them, then use --trust')
        require_space(target.parent, 2 * sum(info.file_size for info in archive.infolist()) + 16 * 2**20, 'import this export')
        stage = Path(tempfile.mkdtemp(prefix='.import-', dir=target.parent))
        try:
            _extract(archive, manifest, stage)
            for name in manifest['instances']:
                main = stage / 'instances' / name / 'data/database.sqlite3'
                if main.is_file():
                    backup_members(main)  # each set opens and passes the backup checks
            (stage / '.evlet').mkdir()
            if new_ids:
                old, record = new_project_id(stage)
                log(f'Project id: {record["id"]} (was {old})')
                from .instance import new_id
                for name in sorted(manifest['instances']):
                    if (stage / 'instances' / name / 'data/database.sqlite3').is_file():
                        old, value = new_id(stage, name)
                        log(f'Instance {name} id: {value} (was {old})')
            create_environment(stage, _framework(manifest['evlet']))
            build(stage, log=log)
            os.rename(stage, target)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
    log(f'Imported {manifest["kind"]} {manifest["project"].get("name", "")} into {target}')
    if manifest['instances'] and not manifest.get('with_secret_key'):
        log(NO_SECRET_WARNING.split('. Pass')[0] + '.')
    for name in sorted(manifest['instances']):
        log(f'Start {name} with: evlet serve {name} --project {target}')
    return target


def _framework(exported):
    """The Evlet to install in the new .venv: this one when it is the version that made the export, else that version."""
    from ..framework import version
    return None if exported == version() else 'evlet==' + exported
