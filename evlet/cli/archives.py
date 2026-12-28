"""Archives: where an archived project or instance waits, whole, until it is restored or trashed (docs/operations/archives.md).

Nothing in Evlet deletes a project or an instance. Archiving stops it and moves its folder under the archive root;
unarchiving moves it back. trash() is the only permanent removal, and only the server shell calls it.

An archive is identified from inside: an instance by the evlet_instance row of its own database, a project by its
project.json. archive.json beside the kept folder holds only what those do not (kind, where it came from, when, by
whom, why, size). Folder names are for people; every listing scans the root again, so nothing can drift.

The Python API, for the shell commands, the project endpoint and the server agent:

    root(agent_root=None)                         the archive root
    scan(archives=None)                           every archive, as Archive
    find(archive_id, archives=None)               one archive by its id or an unambiguous prefix
    archive_instance(project, name, ...)          stop-checked, final backup, moved; returns its Archive
    archive_project(project, ...)                 every instance checked, final backups, moved; returns its Archive
    unarchive(archive_id, ...)                    moved back (and a project's .venv rebuilt); returns the path
    trash(archive_id, confirm=ID, ...)            the shell's permanent removal, logged first
"""

from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil

FILE = 'archive.json'
LOG = 'trash.log'
ENVIRONMENT = 'EVLET_ARCHIVES'
FOLDER = 'evlet-archives'
KINDS = ('project', 'instance')
BY = ('cli', 'portal', 'mcp', 'cloud')
# Rebuilt on restore, so a project's archive leaves them out.
REBUILT = ('.venv', '.evlet/builds')


@dataclass(frozen=True)
class Archive:
    """One folder under the archive root.

    kind is 'project', 'instance' or 'unknown'; id and name come from the kept folder's own database or project.json.
    state is 'archived', 'mismatch' (archive.json disagrees with the database, which wins; warning says how) or
    'unknown' (neither a project nor an instance: listed, never touched). project is an instance's project id."""
    kind: str
    id: str | None
    name: str
    path: Path
    content: Path | None
    original: str | None = None
    project: str | None = None
    archived_at: str | None = None
    by: str | None = None
    reason: str = ''
    size: int = 0
    state: str = 'archived'
    warning: str = ''

    def to_dict(self):
        value = asdict(self)
        value.update(path=str(self.path), content=str(self.content) if self.content else None)
        return value


# ---------- where ----------

def root(agent_root=None):
    """The archive root: EVLET_ARCHIVES, else <agent root>/evlet-archives with an agent, else ~/evlet-archives."""
    value = os.environ.get(ENVIRONMENT)
    if value:
        return Path(value).expanduser().absolute()
    return (Path(agent_root) if agent_root else Path.home()).absolute() / FOLDER


def _root(archives):
    return Path(archives).absolute() if archives is not None else root()


# ---------- reading identities without writing ----------

def instance_id(path):
    """{'id', 'name', 'created'} of the instance folder's database, or None."""
    from ..instances import instance_identity
    import sqlite3
    try:
        return instance_identity(path)
    except (OSError, ValueError, sqlite3.Error):
        return None


def project_id(path):
    """{'id', 'created', 'mode'} of the project folder's project.json, or None."""
    from ..instances import read_project
    try:
        return read_project(path)
    except (OSError, ValueError):
        return None


def _meta(entry):
    try:
        value = json.loads((entry / FILE).read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _content(entry, meta):
    """The kept project or instance folder of an archive entry: the one archive.json names, the only folder inside, or
    the entry itself when someone moved a project or instance straight into the root."""
    named = meta.get('folder')
    if isinstance(named, str) and named and '/' not in named and (entry / named).is_dir() and not (entry / named).is_symlink():
        return entry / named
    if (entry / 'project.json').is_file() or (entry / 'data/database.sqlite3').is_file():
        return entry
    folders = [item for item in entry.iterdir() if item.is_dir() and not item.is_symlink() and not item.name.startswith('.')]
    return folders[0] if len(folders) == 1 else None


def size_of(path):
    total = 0
    for folder, _, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def read(entry):
    """The Archive of one entry folder, read-only."""
    entry = Path(entry)
    meta = _meta(entry)
    content = _content(entry, meta)
    common = {'path': entry, 'content': content, 'original': meta.get('original'), 'archived_at': meta.get('archived_at'),
              'by': meta.get('by'), 'reason': meta.get('reason') or '', 'size': meta.get('size') if isinstance(meta.get('size'), int) else 0}
    found = None
    if content is not None and (content / 'project.json').is_file():
        record = project_id(content)
        if record is not None:
            found = Archive('project', record['id'], Path(meta.get('original') or content.name).name, **common)
    elif content is not None:
        identity = instance_id(content)
        if identity is not None:
            found = Archive('instance', identity['id'], identity['name'] or content.name, project=meta.get('project'), **common)
    if found is None:
        return Archive('unknown', None, entry.name, **{**common, 'content': None}, state='unknown',
                       warning='Neither a project nor an instance with an id: left as it is')
    problems = []
    if meta.get('kind') not in (None, found.kind):
        problems.append(f'archive.json says {meta["kind"]}')
    if meta.get('id') not in (None, found.id):
        problems.append(f'archive.json says id {meta["id"]}')
    if not meta:
        problems.append('no archive.json')
    if problems:
        from dataclasses import replace
        found = replace(found, state='mismatch', warning='; '.join(problems) + f'; the {found.kind} itself says {found.id}')
    return found


def scan(archives=None):
    """Every archive under the root, oldest first (by archived_at, then folder). Opens nothing for writing."""
    base = _root(archives)
    if not base.is_dir():
        return []
    entries = [read(item) for item in sorted(base.iterdir()) if item.is_dir() and not item.is_symlink() and not item.name.startswith('.')]
    return sorted(entries, key=lambda item: (item.archived_at or '', item.path.name))


def find(archive_id, archives=None):
    """The archive whose id is archive_id or starts with it (at least 4 characters). Names are not accepted: they repeat."""
    text = str(archive_id or '').strip().lower()
    if len(text) < 4:
        raise ValueError('Give the archive id, or at least its first 4 characters (evlet archives lists them)')
    matches = [item for item in scan(archives) if item.id and item.id.startswith(text)]
    if not matches:
        raise ValueError(f'No archive with id {text}. evlet archives lists them')
    if len({item.id for item in matches}) > 1 or len(matches) > 1:
        raise ValueError(f'{text} matches several archives: ' + ', '.join(f'{item.id} ({item.path.name})' for item in matches)
                         + '. Give more of the id')
    return matches[0]


# ---------- moving ----------

def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _slug(text):
    import re
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:40] or 'unnamed'


def _entry_name(base, kind, name, identity):
    stem = f'{kind}-{_slug(name)}-{identity[-6:]}'
    candidate, number = stem, 2
    while (base / candidate).exists():
        candidate, number = f'{stem}-{number}', number + 1
    return base / candidate


def _digests(folder, skip=()):
    """{relative path: (size, sha256)} of the regular files under folder; symbolic links by their target text."""
    found = {}
    for current, folders, names in os.walk(folder):
        relative_dir = os.path.relpath(current, folder)
        folders[:] = [name for name in folders if os.path.normpath(os.path.join(relative_dir, name)) not in skip]
        for name in names:
            path = os.path.join(current, name)
            relative = os.path.normpath(os.path.join(relative_dir, name))
            if os.path.islink(path):
                found[relative] = ('link', os.readlink(path))
                continue
            digest = hashlib.sha256()
            with open(path, 'rb') as stream:
                for block in iter(lambda: stream.read(1 << 20), b''):
                    digest.update(block)
            found[relative] = (os.path.getsize(path), digest.hexdigest())
    return found


def move(source, target, *, skip=(), rename=os.rename, out=None):
    """Move a folder: os.rename on one file system; across file systems copy, verify every file's SHA-256, then remove
    the source. skip names relative folders the copy leaves out (a project's .venv). target must not exist."""
    source, target = Path(source), Path(target)
    if target.exists():
        raise ValueError(f'{target} already exists')
    try:
        rename(source, target)
        return 'rename'
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    if out:
        out(f'{target.parent} is on another disk: copying, verifying, then removing {source}')
    staging = target.with_name('.incoming-' + target.name)
    if staging.exists():
        shutil.rmtree(staging)
    skipped = {os.path.normpath(item) for item in skip}
    shutil.copytree(source, staging, symlinks=True, ignore=lambda folder, names: [
        name for name in names if os.path.normpath(os.path.relpath(os.path.join(folder, name), source)) in skipped])
    if _digests(source, skipped) != _digests(staging):
        shutil.rmtree(staging)
        raise ValueError(f'The copy of {source} in {target.parent} did not verify; nothing was moved')
    os.rename(staging, target)
    shutil.rmtree(source)
    return 'copy'


def _write_meta(entry, value):
    from .project import atomic_json
    atomic_json(entry / FILE, value)


def _inside(one, other):
    one, other = Path(one).resolve(), Path(other).resolve()
    return one == other or one.is_relative_to(other) or other.is_relative_to(one)


def _prepare_root(base, source):
    if _inside(base, source):
        raise ValueError(f'The archive root {base} cannot be inside {source}, or hold it. Set {ENVIRONMENT} to another folder')
    base.mkdir(mode=0o700, parents=True, exist_ok=True)


# ---------- the Caddy side ----------

def unit_steps(name):
    """The sudo steps that retire an instance's own systemd unit and Caddy site (evlet setup --host), or [] when it
    has none installed. Under a project endpoint, Caddy follows the endpoint's routes instead."""
    from . import site
    unit, caddy_site = site.installed(name)
    if not unit.exists() and not caddy_site.exists():
        return []
    line = 'import ' + str(caddy_site)
    return [['sudo', 'systemctl', 'disable', '--now', f'evlet-{name}'],
            ['sudo', 'rm', '-f', str(unit), str(caddy_site)],
            ['sudo', 'sed', '-i', '\\|^' + line.replace('|', '\\|') + '$|d', site.CADDYFILE],
            ['sudo', 'systemctl', 'daemon-reload'],
            ['sudo', 'systemctl', 'reload', 'caddy']]


def _retire_unit(name, *, apply, run, out):
    from . import site
    steps = unit_steps(name)
    if not steps:
        return
    if not apply:
        out(f'Instance {name} had its own service and Caddy site. Remove them with these steps:')
        for command in steps:
            out('    ' + site.describe(command))
        return
    site.run_privileged(steps, run=run, out=out)


def _drop_project_routes(project, record, out):
    """Remove the endpoint's route and TLS policy from Caddy, when it pushes to Caddy's admin API."""
    from . import caddy
    from .endpoint import read_settings
    try:
        address = caddy.admin_address(read_settings(project))
    except ValueError:
        return
    if address is None or record is None:
        return
    try:
        caddy.push(caddy.Admin(address), record['id'], None, None)
        out(f'Caddy no longer routes the hosts of project {record["id"]}')
    except caddy.AdminError as exc:
        out(f'Note: Caddy\'s routes for this project were not removed ({exc}); they go when Caddy reloads its config')


# ---------- archive ----------

def _guarded(paths, stack):
    from .project import instance_guard
    for path in paths:
        stack.enter_context(instance_guard(path))


def _final_backup(project, name, out):
    from .backup import backup
    if not (project / 'instances' / name / 'data/database.sqlite3').is_file():
        return None
    written = backup(project, name)
    out(f'Final backup of {name}: {written[0]}')
    return str(written[0])


def archive_instance(project, name, *, archives=None, by='cli', reason='', apply=False, run=None, out=None):
    """Archive one stopped instance of a project: a final backup into its data/backups/, then its whole folder
    (database set, files, sites, secret.key, config.py) moves to the archive root. Its project's apps.lock and other
    instances are untouched; a project endpoint forgets its port and token. Refuses while it is in use.

    An instance that has no database yet holds no data and has no id to be archived under: it is refused.
    Returns the Archive."""
    from .project import child, instance_guard
    out = out or (lambda line: None)
    if by not in BY:
        raise ValueError('by is ' + ', '.join(BY))
    project = Path(project).absolute()
    path = child(project, 'instances', name)
    if not (path / 'config.py').is_file():
        raise ValueError(f'Instance does not exist: {name}')
    identity = instance_id(path)
    if identity is None:
        raise ValueError(f'Instance {name} has no database yet, so it holds no data and has no id to archive it under. '
                         f'Install an app in it, or remove instances/{name} on the server')
    base = _root(archives)
    _prepare_root(base, project)
    record = project_id(project)
    with instance_guard(path):  # refuses while a server or another command uses it
        pass
    _final_backup(project, name, out)
    entry = _entry_name(base, 'instance', name, identity['id'])
    entry.mkdir(mode=0o700)
    meta = {'kind': 'instance', 'id': identity['id'], 'name': name, 'folder': name, 'original': str(path),
            'project': record['id'] if record else None, 'archived_at': _now(), 'by': by, 'reason': reason or '',
            'size': size_of(path)}
    try:
        with instance_guard(path):
            how = move(path, entry / name, out=out)
    except BaseException:
        if not (entry / name).exists():
            shutil.rmtree(entry, ignore_errors=True)
        raise
    _write_meta(entry, meta)
    _forget_instance(project, name)
    out(f'Instance {name} ({identity["id"]}) archived in {entry}' + (' (copied across disks)' if how == 'copy' else ''))
    _retire_unit(name, apply=apply, run=run, out=out)
    return read(entry)


def _forget_instance(project, name):
    """A project endpoint's port and management token of an instance that is no longer in the project."""
    from .endpoint import SETTINGS, read_settings, save_settings
    (project / '.evlet' / 'control' / f'{name}.token').unlink(missing_ok=True)
    if (project / SETTINGS).is_file():
        settings = read_settings(project)
        if settings['instances'].pop(name, None) is not None:
            save_settings(project, settings)


def archive_project(project, *, archives=None, by='cli', reason='', out=None):
    """Archive a whole project: its endpoint must be stopped and no instance in use. Each instance with a database gets
    a final backup, then the folder (project.json, apps/, instances/, .evlet/) moves to the archive root. .venv and
    .evlet/builds are left out and rebuilt on restore. The endpoint's Caddy routes are removed. Returns the Archive."""
    from .endpoint import exists as has_endpoint, running
    from ..writes import file_lock
    out = out or (lambda line: None)
    if by not in BY:
        raise ValueError('by is ' + ', '.join(BY))
    project = Path(project).absolute()
    record = project_id(project)
    if record is None or not (project / 'apps').is_dir() or not (project / 'instances').is_dir():
        raise ValueError(f'{project} is not an Evlet project with a project.json')
    base = _root(archives)
    _prepare_root(base, project)
    if has_endpoint(project) and running(project):
        raise ValueError('The project endpoint is running. Stop it first (its service, or the agent stops it)')
    names = [path.name for path in sorted((project / 'instances').iterdir())
             if path.is_dir() and not path.name.startswith('.') and (path / 'config.py').is_file()]
    from .setup import environment_version
    evlet = environment_version(project)
    with ExitStack() as stack:
        _guarded([project / 'instances' / name for name in names], stack)  # every instance stopped
    for name in names:
        _final_backup(project, name, out)
    _drop_project_routes(project, record, out)
    entry = _entry_name(base, 'project', project.name, record['id'])
    entry.mkdir(mode=0o700)
    meta = {'kind': 'project', 'id': record['id'], 'name': project.name, 'folder': project.name, 'original': str(project),
            'archived_at': _now(), 'by': by, 'reason': reason or '', 'evlet': evlet,
            'instances': {name: (instance_id(project / 'instances' / name) or {}).get('id') for name in names}}
    (project / '.evlet').mkdir(exist_ok=True)
    try:
        with ExitStack() as stack:
            stack.enter_context(file_lock(project / '.evlet' / 'project.lock'))
            _guarded([project / 'instances' / name for name in names], stack)
            how = move(project, entry / project.name, skip=REBUILT, out=out)
    except BaseException:
        if not (entry / project.name).exists():
            shutil.rmtree(entry, ignore_errors=True)
        raise
    kept = entry / project.name
    for folder in REBUILT:
        if (kept / folder).is_dir() and not (kept / folder).is_symlink():
            shutil.rmtree(kept / folder)
    meta['size'] = size_of(kept)
    _write_meta(entry, meta)
    out(f'Project {project.name} ({record["id"]}) archived in {entry}' + (' (copied across disks)' if how == 'copy' else '')
        + f' with {len(names)} instance{"" if len(names) == 1 else "s"}')
    return read(entry)


# ---------- unarchive ----------

def live_project_ids(folder):
    """{id: path} of the projects directly inside folder: the server's projects where no agent lists them."""
    found = {}
    if Path(folder).is_dir():
        for item in sorted(Path(folder).iterdir()):
            record = project_id(item) if item.is_dir() and not item.is_symlink() else None
            if record is not None:
                found[record['id']] = item
    return found


def unarchive(archive_id, *, archives=None, to=None, live=None, out=None):
    """Move an archive back to where it came from, or to `to`. Returns the restored path.

    Refuses when that path exists or the same id is live: live is {project id: path} of the server's projects (the agent
    passes its own; without it, the projects beside the destination). An instance goes back into a live project (to
    is then <project>/instances/<name>); while its project is archived, it says to restore the project first. A project
    gets a fresh .venv with this Evlet after the move."""
    out = out or (lambda line: None)
    found = find(archive_id, archives)
    if found.kind == 'unknown' or found.content is None:
        raise ValueError(f'{found.path} is not an archive Evlet can restore')
    destination = Path(to).expanduser().absolute() if to else Path(found.original or '')
    if not found.original and not to:
        raise ValueError(f'Archive {found.id} does not say where it came from. Give --to PATH')
    if destination.exists() or destination.is_symlink():
        raise ValueError(f'{destination} already exists. Move it away, or restore elsewhere with --to PATH')
    if found.kind == 'instance':
        path = _restore_instance(found, destination, archives, out)
    else:
        path = _restore_project(found, destination, live, out)
    if found.state == 'mismatch':
        out(f'Note: {found.warning}')
    return path


def _restore_instance(found, destination, archives, out):
    from .project import child, project_root, valid_name
    valid_name(destination.name)
    project = destination.parent.parent
    if destination.parent.name != 'instances':
        raise ValueError(f'An instance goes into a project\'s instances/ folder, not {destination.parent}')
    try:
        project = project_root(project)
    except ValueError:
        waiting = [item for item in scan(archives) if item.kind == 'project' and item.id == found.project]
        if waiting:
            raise ValueError(f'Its project {found.project} is archived. Restore the project first: evlet archives restore {found.project}') from None
        raise ValueError(f'There is no project at {project}. Restore its project first, or give --to <project>/instances/<name>') from None
    record = project_id(project)
    if found.project and record and record['id'] != found.project:
        out(f'Note: the instance came from project {found.project}; it now joins project {record["id"]}')
    child(project, 'instances', destination.name)
    for other in sorted((project / 'instances').iterdir()):
        identity = instance_id(other) if other.is_dir() and not other.name.startswith('.') else None
        if identity is not None and identity['id'] == found.id:
            raise ValueError(f'Instance {found.id} is already live as {other}. Restoring it would serve one id twice')
    move(found.content, destination, out=out)
    _clear_entry(found)
    out(f'Instance {found.id} restored to {destination}. Start it as before (the endpoint, or evlet serve {destination.name})')
    return destination


def _restore_project(found, destination, live, out):
    from . import setup
    live = live_project_ids(destination.parent) if live is None else live
    if found.id in live:
        raise ValueError(f'Project {found.id} is already live at {live[found.id]}. Restoring it would serve one id twice')
    destination.parent.mkdir(parents=True, exist_ok=True)
    recorded = _meta(found.path).get('evlet')
    move(found.content, destination, out=out)
    _clear_entry(found)
    out(f'Project {found.id} restored to {destination}')
    try:
        setup.create_environment(destination, None)
    except Exception as exc:  # the folder is back; only its environment is missing
        raise ValueError(f'Project {found.id} is back in {destination}, but its .venv could not be made: {exc}. '
                         f'Make it again with python3 -m venv {destination / ".venv"} and pip install evlet') from None
    out('Its .venv was made again with Evlet ' + (setup.environment_version(destination) or 'from this installation'))
    if recorded and recorded != setup.environment_version(destination):
        out(f'It was archived with Evlet {recorded}: run evlet migrate for each instance before serving it')
    return destination


def _clear_entry(found):
    """The entry's archive.json and its now empty folder, once the content is back."""
    (found.path / FILE).unlink(missing_ok=True)
    try:
        found.path.rmdir()
    except OSError:
        pass  # something else was left beside it: keep it for a person to look at


# ---------- trash: the shell only ----------

def trash(archive_id, *, confirm, archives=None, by='cli', log=None, out=None):
    """Remove one archive for good. confirm must be its full id (typed, or --yes ID). The removal is written to the
    archive root's trash.log, and passed to log(entry) when given, before anything is removed. Returns the Archive.

    Only the server shell calls this: no API, MCP tool, portal page or Cloud call reaches it."""
    out = out or (lambda line: None)
    found = find(archive_id, archives)
    if found.kind == 'unknown':
        raise ValueError(f'{found.path} is not an archive Evlet knows; it is left as it is')
    if str(confirm or '').strip().lower() != found.id:
        raise ValueError(f'Not removed: type the full id {found.id} to confirm')
    base = _root(archives)
    line = {'at': _now(), 'action': 'trash', 'kind': found.kind, 'id': found.id, 'name': found.name, 'folder': found.path.name,
            'original': found.original, 'size': found.size or size_of(found.path), 'by': by}
    with open(base / LOG, 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(line, sort_keys=True) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    if log is not None:
        log(line)
    shutil.rmtree(found.path)
    out(f'{found.kind.capitalize()} {found.name} ({found.id}) removed for good from {base}')
    return found


def read_log(archives=None):
    """The trash.log lines, oldest first."""
    try:
        text = (_root(archives) / LOG).read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]

