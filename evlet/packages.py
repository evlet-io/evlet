"""Static package metadata. Reading or fetching an app never imports it."""

from dataclasses import dataclass
import hashlib
import json
import os
from importlib import metadata
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit
from urllib.request import url2pathname

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version


# The folder of an instance that holds its own apps. apps.lock marks each installed one with "custom": true.
CUSTOM_APPS = 'custom_apps'


@dataclass(frozen=True)
class Package:
    path: Path
    name: str
    version: str
    title: str
    dependencies: tuple
    layout: str = 'legacy'
    # [tool.evlet] proprietary = true: evlet export refuses a project or instance holding it (evlet/cli/export.py).
    proprietary: bool = False
    # The app belongs to one instance and lives in its custom_apps folder (docs/guides/custom-apps.md).
    custom: bool = False

    @property
    def label(self):
        """Where the app lives, for messages and apps.lock: apps/NAME, or custom_apps/NAME inside its instance."""
        return f'{CUSTOM_APPS if self.custom else "apps"}/{self.name}'

    @property
    def source_root(self):
        return self.path if self.layout == 'flat' else self.path / self.name

    def source_files(self):
        if self.layout == 'legacy':
            # Keep the original selection so existing apps.lock digests stay valid.
            for path in [self.path / 'pyproject.toml', *sorted(self.source_root.rglob('*'))]:
                if '__pycache__' in path.parts or path.suffix == '.pyc':
                    continue
                if path.is_symlink():
                    raise ValueError(f'App source cannot contain symbolic links: {path}')
                if path.is_file():
                    yield path
            return
        # Flat apps live at the project root: skip tooling, dotfiles (such as .env) and virtual environments.
        excluded = {'__pycache__', 'node_modules'}
        found = []
        for directory, folders, files in os.walk(self.path):
            here = Path(directory)
            if here != self.path and 'pyvenv.cfg' in files:
                folders[:] = []
                continue
            kept = []
            for name in sorted(folders):
                if name in excluded or name.startswith('.') or name.endswith('.egg-info') or here == self.path and name in ('build', 'dist', 'tests'):
                    continue
                if (here / name).is_symlink():
                    raise ValueError(f'App source cannot contain symbolic links: {here / name}')
                kept.append(name)
            folders[:] = kept
            for name in files:
                path = here / name
                if name.startswith('.') or path.suffix in ('.pyc', '.pyo'):
                    continue
                if path.is_symlink():
                    raise ValueError(f'App source cannot contain symbolic links: {path}')
                found.append(path)
        yield from sorted(found)

    def source_digest(self):
        digest = hashlib.sha256()
        for path in self.source_files():
            digest.update(str(path.relative_to(self.path)).encode() + b'\0')
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def locked(self):
        digest = self.source_digest()
        source, commit = self.label, None
        if (self.path / '.git').exists():
            commit = git(self.path, 'rev-parse', 'HEAD').strip()
            if not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', commit):
                raise ValueError('Git did not return a full commit SHA')
            # A custom app keeps its folder as the source, so connecting it to a repository needs no migrate.
            result = None if self.custom else \
                subprocess.run(['git', '-C', str(self.path), 'config', '--get', 'remote.origin.url'], capture_output=True, text=True)
            if result is not None and result.returncode == 0:
                source = result.stdout.strip()
        return {'version': self.version, 'source': source, 'commit': commit, 'sha256': digest,
                **({'custom': True} if self.custom else {})}


def portable_lock_entry(name, entry):
    """Read older local locks without requiring their original absolute location."""
    source = entry['source']
    path = PureWindowsPath(source) if PureWindowsPath(source).is_absolute() else Path(source)
    if path.is_absolute() and path.name == name and path.parent.name == 'apps':
        return {**entry, 'source': 'apps/' + name}
    return entry


def git(path, *args):
    result = subprocess.run(['git', '-C', str(path), *args], capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise ValueError('Git failed: ' + result.stderr.strip())
    return result.stdout


def validate_url(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ('https', 'ssh') or not parsed.hostname or not parsed.path.strip('/') or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Use an HTTPS or ssh:// Git URL without a password, query or fragment')
    if parsed.scheme == 'https' and parsed.username:
        raise ValueError('Keep Git credentials out of application URLs; use an ssh:// URL and SSH authentication for private repositories')
    if any(ord(char) < 33 for char in url):
        raise ValueError('Invalid Git URL')
    return url


def owned_distribution(name, path):
    """Only the same editable checkout may occupy an app's import name."""
    distributions = metadata.packages_distributions().get(name, ())
    for distribution_name in distributions:
        distribution = metadata.distribution(distribution_name)
        try:
            direct = json.loads(distribution.read_text('direct_url.json') or '{}')
            parsed = urlsplit(direct.get('url', ''))
            if (not direct.get('dir_info', {}).get('editable') or parsed.scheme != 'file'
                    or parsed.netloc not in ('', 'localhost')
                    or Path(url2pathname(parsed.path)).resolve() != path):
                return False
        except (ValueError, TypeError):
            return False
    return bool(distributions)


def read_package(path, *, custom=False):
    from .cli.project import valid_name
    path = Path(path).resolve()
    file = path / 'pyproject.toml'
    if file.is_symlink() or not file.is_file() or file.stat().st_size > 1024 * 1024:
        raise ValueError(f'Missing or invalid pyproject.toml in {path}')
    with file.open('rb') as stream:
        document = tomllib.load(stream)
    project = document.get('project', {})
    tool = document.get('tool', {})
    if not isinstance(project, dict) or not isinstance(tool, dict):
        raise ValueError('project and tool metadata must be TOML tables')
    options = tool.get('evlet', {})
    if not isinstance(options, dict):
        raise ValueError('tool.evlet metadata must be a TOML table')
    if options.get('app') is not True:
        raise ValueError('App metadata must declare [tool.evlet] app = true')
    if set(options) - {'app', 'title', 'proprietary'}:
        raise ValueError('Unknown tool.evlet option; supported options are app, title and proprietary')
    if not isinstance(options.get('proprietary', False), bool):
        raise ValueError('[tool.evlet] proprietary must be true or false')
    name = valid_name(project.get('name'))
    reserved = {'evlet', 'uvicorn', 'packaging', 'boto3', 'botocore'}
    if name in reserved or name in sys.stdlib_module_names or (name in metadata.packages_distributions() and not owned_distribution(name, path)):
        raise ValueError('Application name conflicts with the framework, Python standard library or an installed Python package')
    version = project.get('version')
    if not isinstance(version, str):
        raise ValueError('App metadata requires a static project.version')
    Version(version)
    requires_python = project.get('requires-python')
    if not isinstance(requires_python, str) or not requires_python:
        raise ValueError('App metadata requires project.requires-python')
    if not SpecifierSet(requires_python).contains('.'.join(map(str, sys.version_info[:3])), prereleases=True):
        raise ValueError(f'{name} requires Python {requires_python}')
    dependencies = project.get('dependencies', [])
    if not isinstance(dependencies, list) or any(not isinstance(item, str) for item in dependencies):
        raise ValueError('project.dependencies must be an array of requirement strings')
    requirements = tuple(Requirement(item) for item in dependencies)
    if not any(canonicalize_name(item.name) == 'evlet' and not item.url and (not item.marker or item.marker.evaluate()) for item in requirements):
        raise ValueError('Apps must declare an active Evlet dependency, such as evlet>=0.4.0')
    for requirement in requirements:
        if requirement.url:
            raise ValueError('Direct URL dependencies are not supported; fetch apps separately and declare version constraints')
        if canonicalize_name(requirement.name) == 'evlet' and (not requirement.marker or requirement.marker.evaluate()):
            if not requirement.specifier.contains(metadata.version('evlet'), prereleases=True):
                raise ValueError(f'{name} requires {requirement}; installed Evlet is {metadata.version("evlet")}')
    if (path / name).is_symlink():
        raise ValueError('App package directory cannot be a symbolic link')
    layout = 'flat' if (path / '__init__.py').is_file() else 'legacy'
    if layout == 'flat' and (path / name / '__init__.py').exists():
        raise ValueError('Ambiguous app layout: use one package root')
    for relative in (('__init__.py',) if layout == 'flat' else (f'{name}/__init__.py', f'{name}/hooks.py')):
        target = path / relative
        if not target.is_file() or target.is_symlink() or not target.resolve().is_relative_to(path):
            raise ValueError(f'App is missing a regular {relative}')
    title = options.get('title', name)
    if not isinstance(title, str) or not title.strip():
        raise ValueError('App title must be nonempty text')
    package = Package(path, name, version, title, requirements, layout, options.get('proprietary', False), custom=custom)
    package.locked()  # Inspect source paths without importing Python.
    return package


def custom_sources(root, path, locked):
    """{name: folder} of the custom apps of the instance at path, for resolve_packages.

    An app apps.lock marks as custom always comes from custom_apps. A folder there that is not installed yet counts
    too, unless the project's apps/ has an app of that name."""
    folder = Path(path) / CUSTOM_APPS
    if folder.is_symlink():
        raise ValueError(f'{CUSTOM_APPS} cannot be a symbolic link')
    found = {name: folder / name for name, entry in locked['apps'].items() if entry.get('custom')}
    for item in sorted(folder.iterdir()) if folder.is_dir() else ():
        if item.is_dir() and not item.name.startswith('.') and item.name not in locked['apps'] and not (Path(root) / 'apps' / item.name).exists():
            found[item.name] = item
    for item in found.values():
        if item.is_symlink():
            raise ValueError(f'{CUSTOM_APPS}/{item.name} cannot be a symbolic link')
    return found


def local_app(requirement, package, custom, available):
    """The local app a requirement of package names, or None when it is an installed Python package.

    A custom app can use the instance's other custom apps and the project's apps; an app of the project only those."""
    name = canonicalize_name(requirement.name)
    if package.custom:
        found = next((item for item in custom if canonicalize_name(item) == name), None)
        if found is not None:
            return found
    found = available.get(name)
    if found is not None and found in custom:
        raise ValueError(f'{package.name} needs the project\'s app {found}, but this instance has a custom app of that name')
    return found


def project_apps(root):
    """{canonical name: folder name} of the apps in the project's apps/."""
    return {canonicalize_name(path.name): path.name for path in sorted((Path(root) / 'apps').iterdir())
            if path.is_dir() and not path.name.startswith('.')}


def app_source(root, name, custom):
    """The package of an app: from custom (custom_sources) when it is listed there, else from the project's apps/."""
    from .cli.project import child
    package = read_package(custom[name], custom=True) if name in custom else read_package(child(root, 'apps', name))
    if package.name != name:
        raise ValueError(f'App directory {name} does not match package name {package.name}')
    return package


def resolve_packages(root, names, *, check_installed=True, custom=None):
    """Resolve local apps in dependency order and check installed Python dependencies.

    custom is {name: folder} of the instance's own apps (custom_sources)."""
    custom, available = custom or {}, project_apps(root)
    result, visiting = {}, set()

    def visit(name):
        if name in visiting:
            raise ValueError(f'Circular app dependency involving {name}')
        if name in result:
            return result[name]
        visiting.add(name)
        package = app_source(root, name, custom)
        for requirement in package.dependencies:
            if requirement.marker and not requirement.marker.evaluate():
                continue
            normalized = canonicalize_name(requirement.name)
            local = local_app(requirement, package, custom, available)
            if local is not None:
                if requirement.extras:
                    raise ValueError('Optional extras on local app dependencies are not supported')
                version = visit(local).version
            else:
                if not check_installed and normalized != 'evlet': continue
                try:
                    version = metadata.version(requirement.name)
                except metadata.PackageNotFoundError:
                    raise ValueError(f'Missing dependency {requirement}; fetch the app or install this Python dependency in the current environment') from None
                check_extras(requirement)
            if not requirement.specifier.contains(version, prereleases=True):
                raise ValueError(f'Unsatisfied dependency {requirement}; found {version}')
        visiting.remove(name)
        result[name] = package
        return package

    for name in names:
        visit(name)
    return tuple(result.values())


def check_extras(requirement, seen=None):
    seen = set() if seen is None else seen
    key = (canonicalize_name(requirement.name), tuple(sorted(requirement.extras)))
    if key in seen:
        return
    seen.add(key)
    distribution = metadata.distribution(requirement.name)
    if not requirement.extras <= set(distribution.metadata.get_all('Provides-Extra') or []):
        raise ValueError(f'Unknown dependency extras in {requirement}')
    for value in distribution.requires or ():
        item = Requirement(value)
        if item.marker and not any(item.marker.evaluate({'extra': extra}) for extra in ('', *requirement.extras)):
            continue
        if item.url:
            raise ValueError(f'Cannot validate direct dependency {item}')
        try:
            version = metadata.version(item.name)
        except metadata.PackageNotFoundError:
            raise ValueError(f'Missing dependency {item} required by {requirement}') from None
        if not item.specifier.contains(version, prereleases=True):
            raise ValueError(f'Unsatisfied dependency {item} required by {requirement}')
        check_extras(item, seen)
