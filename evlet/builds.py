"""Trusted, deterministic application discovery and immutable source generations."""

from dataclasses import replace
from importlib import import_module, metadata
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

from .models import Child, Model, Registry
from .permissions import Policy, Rule

VERSION = 1
# roles.py, frontends.py, connectors.py and prints.py hold what an AppDefinition passes as roles=, frontends= and
# api_scopes=, connectors= and prints=, so a flat app reaches the same registrations without a hooks file.
AREAS = ('models', 'reports', 'services', 'migrations', 'workspaces', 'roles', 'frontends', 'connectors', 'prints', 'pages')


def compiler_fingerprint():
    digest = hashlib.sha256()
    root = Path(__file__).parent
    for path in sorted(root.rglob('*')):
        if '__pycache__' not in path.parts and path.suffix in ('.py', '.tpl', '.js', '.css', '.html'):
            digest.update(str(path.relative_to(root)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def module_names(package):
    names = [package.name]
    for path in package.source_files():
        if path.suffix != '.py' or not path.is_relative_to(package.source_root):
            continue
        relative = path.relative_to(package.source_root)
        parts = list(relative.with_suffix('').parts)
        # An area is a package (models/) or, for a small app, a single module (models.py).
        if parts[0] not in AREAS:
            continue
        if parts[-1] == '__init__':
            parts.pop()
        if any(not part.isidentifier() for part in parts):
            raise ValueError(f'Unsupported source module: {relative}')
        names.append('.'.join((package.name, *parts)))
    return sorted(set(names), key=lambda name: (name.count('.'), name))


def unfinished_migrations(package):
    """Refuse a migration file that still has a line evlet makemigration could not finish, before importing it."""
    from .migrations import UNFINISHED
    for path in package.source_files():
        if path.suffix != '.py' or not path.is_relative_to(package.source_root):
            continue
        relative = path.relative_to(package.source_root)
        if relative.parts[0] not in ('migrations', 'migrations.py'):
            continue
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if UNFINISHED in line:
                raise ValueError(f'{package.label}/{path.relative_to(package.path)}:{number}: finish this line before migrating; replace ... with '
                                 f'what the field has in models.py and delete the "{UNFINISHED[2:]}" comment')


def discover(package, modules=None):
    from .instances import AppDefinition
    from .migrations import Migration
    from .forms import Report
    from .workspaces import Workspace
    from .declarations import Extend
    unfinished_migrations(package)
    from .connectors import Connector
    from .printing import PrintDesign
    from .routing import ApiScope, Frontend
    models, migrations, seen, reports, endpoints, tasks, schedules, workspaces, extensions = [], [], set(), [], [], [], [], [], []
    roles, frontends, api_scopes, connectors, prints, pages = {}, [], [], [], [], []
    collected_ids = set()
    for name in modules if modules is not None else module_names(package):
        module = import_module(name)
        area = name.removeprefix(package.name + '.').split('.')[0] if name != package.name else ''
        if area == 'roles':
            # roles = {'pm': 'editor', 'client': 'portal'}: new role ids and their bases (docs/app-layout.md).
            declared_roles = getattr(module, 'roles', {})
            if not isinstance(declared_roles, dict):
                raise ValueError(f'{name}.roles must map new role ids to their base: editor, viewer or portal')
            roles.update(declared_roles)
        if area == 'pages':
            # Page objects: an app's own pages drawn inside the desk (docs/reference/ui-shell.md#app-pages).
            from .workspaces import Page
            foreign = imported_names(package, module)
            pages.extend(value for key, value in vars(module).items() if isinstance(value, Page) and key not in foreign
                         and all(value is not other for other in pages))
        if area in ('frontends', 'connectors', 'prints'):
            foreign = imported_names(package, module)
            for key, value in vars(module).items():
                if key in foreign:
                    continue
                if area == 'frontends' and isinstance(value, Frontend) and all(value is not other for other in frontends):
                    frontends.append(value)
                elif area == 'frontends' and isinstance(value, ApiScope) and all(value is not other for other in api_scopes):
                    api_scopes.append(value)
                elif area == 'connectors' and isinstance(value, Connector) and all(value is not other for other in connectors):
                    connectors.append(value)
                elif (area == 'prints' and isinstance(value, type) and issubclass(value, PrintDesign) and value is not PrintDesign
                      and value.__module__ == name and value not in prints):
                    prints.append(value)
        if name == package.name + '.workspaces' or name.startswith(package.name + '.workspaces.'):
            # Workspaces keep the order they are defined in, which is the order the switcher lists them.
            # One imported from another app belongs to that app, as models and reports do, so it is not collected here.
            foreign = imported_names(package, module)
            workspaces.extend(value for key, value in vars(module).items() if isinstance(value, Workspace) and key not in foreign
                              and all(value is not other for other in workspaces))
        if name == package.name + '.services' or name.startswith(package.name + '.services.'):
            from .services import collect_service
            collected = collect_service(package, module)
            endpoints.extend(collected[0]); tasks.extend(collected[1]); schedules.extend(collected[2])
            declared = background(package, module, collected_ids)
            tasks.extend(declared[0]); schedules.extend(declared[1])
        for key, value in sorted(vars(module).items()):
            if isinstance(value, type) and issubclass(value, Model) and value is not Model and value.__module__ == name:
                if issubclass(value, Report) and value is not Report:
                    value.__resource_id__ = resource_identity(package, value)
                    reports.append(value)
                    continue
                if getattr(value, '__transient__', False): continue
                if getattr(value, '__abstract__', False): continue  # A shared base: no table, schema entry or migration.
                if issubclass(value, Child): continue  # A row model, reached through a document's Table(...).
                if name == package.name or name.startswith(package.name + '.models.') or name == package.name + '.models':
                    value.__resource_id__ = resource_identity(package, value)
                    value.__declaration_mode__ = True
                    models.append(value)
            elif isinstance(value, type) and issubclass(value, Extend) and value is not Extend and value.__module__ == name:
                extensions.append(value)
            if isinstance(value, Migration) and name.startswith(package.name + '.migrations') and id(value) not in seen:
                seen.add(id(value))
                migrations.append(value)
    from .instances import AppSchedule
    own = {task.name for task in tasks}
    for schedule in schedules:
        if isinstance(schedule, AppSchedule) and schedule.task not in own:
            raise ValueError(f'Schedule {schedule.name} in app {package.name} runs task {schedule.task!r}, '
                             f'which is not a Task declared in {package.name}/services')
    rules = {}
    # A model may name the framework roles, the portal role and the roles this app declares in roles.py.
    known = {'admin', 'editor', 'viewer', 'portal', 'public', *roles}
    for model in models:
        declarations = getattr(model, 'permissions', {})
        if not isinstance(declarations, dict):
            raise ValueError(f'{model.__resource_id__}.permissions must map roles to Rule objects')
        for role in ('admin', 'editor', 'viewer'):
            rules[role, model] = declarations.get(role, Rule(()))
        for role in declarations.keys() - {'admin', 'editor', 'viewer'}:
            if role not in known:
                raise ValueError(f'Unknown permission role {role!r} in {model.__resource_id__}: declare it in {package.name}/roles.py')
            rules[role, model] = declarations[role]
    return AppDefinition(models=models, reports=reports, apis=endpoints, tasks=tasks, schedules=schedules, extensions=extensions,
                         permissions=rules, migrations=sorted(migrations, key=lambda migration: migration.name), workspaces=workspaces,
                         roles=roles, frontends=frontends, api_scopes=api_scopes, connectors=connectors, prints=prints, pages=pages,
                         proprietary=package.proprietary)


def qualified(package, kind, value):
    """A task or schedule name, which must start with the app's name and an underscore.

    clash() still checks uniqueness: app fin may name fin_ops_sync."""
    if not value.startswith(package.name + '_'):
        raise ValueError(f'{kind} {value!r} in app {package.name} must be named after its app, such as {package.name}_{value}')
    if value.startswith('eva_task'):
        raise ValueError(f'{kind} names starting with eva_task belong to Eva: rename {value!r}')
    return value


def background(package, module, seen):
    """Module-level Task and Schedule objects of a services module.

    seen holds ids already collected, so an object bound to two names registers once."""
    from .instances import AppSchedule, Schedule
    from .jobs import Task
    tasks, schedules = [], []
    for value in vars(module).values():
        if id(value) in seen or not isinstance(value, (Task, Schedule)) or isinstance(value, AppSchedule):
            continue
        seen.add(id(value))
        if isinstance(value, Task):
            qualified(package, 'Task', value.name)
            tasks.append(value)
        else:
            qualified(package, 'Schedule', value.name)
            schedules.append(AppSchedule(value.name, value.task, value.every, dict(value.payload), app=package.name))
    return tasks, schedules


def background_work(package):
    """Background work a flat app's services/ declares, read from source without importing it.

    Returns (names, uses): literal Task(...)/Schedule(...) names, and whether Task or Schedule is used at all.
    The install trust prompt shows them."""
    import ast
    names, uses = [], False
    if package.layout != 'flat':
        return names, uses
    for path in package.source_files():
        relative = path.relative_to(package.source_root) if path.is_relative_to(package.source_root) else None
        if path.suffix != '.py' or relative is None or relative.parts[0] not in ('services', 'services.py'):
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except (SyntaxError, UnicodeError):
            continue
        kinds = {'Task': 'task', 'Schedule': 'schedule'}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in ('Task', 'Schedule'):
                        uses = True
                        kinds[alias.asname or alias.name] = alias.name.lower()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Name, ast.Attribute)) and (getattr(node, 'id', None) or getattr(node, 'attr', None)) in ('Task', 'Schedule'):
                uses = True
            if isinstance(node, ast.Call):
                callee = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ''
                label = next((keyword.value for keyword in node.keywords if keyword.arg == 'name'), node.args[0] if node.args else None)
                if callee in kinds and isinstance(label, ast.Constant) and isinstance(label.value, str):
                    names.append(f'{kinds[callee]} {label.value}')
    return names, uses


def trust_question(packages, changed):
    """The install trust prompt: the apps whose code runs, and the background work that runs with full database access."""
    question = 'Trust and execute these local Python apps: ' + ', '.join(changed) + '?'
    work = []
    for package in packages:
        if package.name in changed:
            names, uses = background_work(package)
            if uses:
                work.append(f"{package.name} ({', '.join(names)})" if names else f'{package.name} (names set in code)')
    if work:
        question += (' Their background tasks and schedules in services/ run as trusted code with full database access, '
                     "outside any user's permissions: " + '; '.join(work) + '. Names built in code are not listed.')
    return question


def clash(definitions, attribute, kind):
    """Refuse two registrations with one name, naming both apps, before anything is activated."""
    owners = {}
    for app, definition in definitions:
        for item in getattr(definition, attribute):
            if item.name in owners:
                first = owners[item.name]
                where = f'app {first}' if first == app else f'apps {first} and {app}'
                raise ValueError(f'{kind} name {item.name!r} is declared twice, in {where}; give each a unique name')
            owners[item.name] = app


def imported_names(package, module):
    """Module-level names a module imports from outside its own app (from other import NAME)."""
    import ast
    tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
    return {alias.asname or alias.name for node in tree.body if isinstance(node, ast.ImportFrom) and node.level == 0
            and node.module != package.name and not (node.module or '').startswith(package.name + '.') for alias in node.names}


def resource_identity(package, definition):
    import re
    value = vars(definition).get('resource_id', package.name + '.' + definition.__name__)
    if not isinstance(value, str) or not value.startswith(package.name + '.') or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+', value):
        raise ValueError('Resource identities must belong to their declaring app')
    return value


def describe(packages):
    from .instances import load_definitions
    modules = {package.name: module_names(package) for package in packages if package.layout == 'flat'}
    definitions = load_definitions(packages, modules=modules)
    registry = Registry(*(model for _, definition in definitions for model in definition.models),
                        extensions=tuple(extension for _, definition in definitions for extension in definition.extensions))
    roles = {role: role for role in ('admin', 'editor', 'viewer', 'portal')}
    for _, definition in definitions:
        roles.update(definition.roles)
    policy = Policy(registry, rules={key: value for _, definition in definitions for key, value in definition.permissions.items()}, roles=roles)
    from .forms import Forms, metadata as form_metadata
    from types import SimpleNamespace
    forms = Forms(SimpleNamespace(registry=registry, policy=policy, actions={(model, name): value for model in registry.models.values() for name, value in vars(model).items() if hasattr(value, '__action__')}),
                  [report for _, definition in definitions for report in definition.reports])
    from .documents import argument_schema
    for model in registry.models.values():
        for value in vars(model).values():
            # Actions with declared inputs are validated by their fields; others need typed signatures.
            if hasattr(value, '__action__') and value.__action__.get('inputs') is None: argument_schema(value, skip=1)
    import inspect
    from typing import get_type_hints
    endpoints = [endpoint for _, definition in definitions for endpoint in definition.apis]
    schedules = [schedule for _, definition in definitions for schedule in definition.schedules]
    if len({endpoint.name for endpoint in endpoints}) != len(endpoints): raise ValueError('Duplicate endpoint identity')
    clash(definitions, 'tasks', 'Task')
    clash(definitions, 'schedules', 'Schedule')
    for endpoint in endpoints:
        registry.resolve(endpoint.permission[0])
        if endpoint.permission[1] not in ('read', 'create', 'update', 'delete'): raise ValueError('Unknown API permission')
    return {
        'version': VERSION, 'modules': modules,
        'apis': [{'name': endpoint.name, 'method': endpoint.method, 'callable': endpoint.function.__module__ + ':' + endpoint.function.__name__,
                  'inputs': {parameter.name: {'type': get_type_hints(endpoint.function)[parameter.name].__name__, 'required': parameter.default is inspect.Parameter.empty}
                             for parameter in list(inspect.signature(endpoint.function).parameters.values())[1:]},
                  'output': 'JSON value, finite numbers, maximum 1 MiB',
                  'permission': [registry.name_for(registry.resolve(endpoint.permission[0])), endpoint.permission[1]],
                  'route': '/api/_services/' + endpoint.name} for endpoint in endpoints],
        'schedules': [{'name': schedule.name, 'task': schedule.task, 'expression': getattr(schedule, 'expression', None),
                       'every': getattr(schedule, 'every', None), 'timezone': getattr(schedule, 'timezone', None)} for schedule in schedules],
        'reports': [getattr(report, '__resource_id__', report.__name__) for _, definition in definitions for report in definition.reports],
        'report_definitions': [{**form_metadata(report, name), 'autorun': report.autorun, 'permissions': report.permissions,
                                'columns': [vars(column) for column in report.columns]} for name, report in forms.reports.items()],
        'client': registry.ui_schema(),
        'policies': [{'role': role, 'model': registry.name_for(model), 'operations': rule.operations,
                      'read_fields': rule.read_fields, 'write_fields': rule.write_fields,
                      'scope': None if rule.scope is None else rule.scope.__module__ + ':' + rule.scope.__qualname__}
                     for (role, model), rule in policy.rules.items()],
        'models': [{'resource': getattr(model, '__resource_id__', name), 'storage': name,
                    'callable': model.__module__ + ':' + model.__qualname__,
                    'fields': [field.metadata() for field in model.__fields__.values()]}
                   for name, model in registry.models.items()],
    }


def prepare(root, packages):
    """Caller must authorize execution first. Never opens an instance database."""
    from .cli.project import atomic_json
    root = Path(root).resolve()
    inputs = {'compiler': VERSION, 'compiler_sha256': compiler_fingerprint(), 'framework': metadata.version('evlet'),
              'python': list(sys.version_info[:2]),
              'apps': {package.name: package.locked() for package in packages},
              'dependencies': dependency_fingerprint(packages)}
    fingerprint = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    base = root / '.evlet'
    builds = base / 'builds'
    for path in (base, builds, builds / fingerprint):
        if path.is_symlink():
            raise ValueError('Build paths cannot be symbolic links')
    builds.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = builds / fingerprint
    if not (target / 'manifest.json').is_file():
        with tempfile.TemporaryDirectory(prefix='.build-', dir=builds) as directory:
            stage = Path(directory)
            copied = []
            for package in packages:
                destination = stage / 'sources' / package.name
                for source in package.source_files():
                    output = destination / source.relative_to(package.path)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, output)
                copied.append({'path': str(destination), 'origin': str(package.path), 'name': package.name, 'version': package.version,
                               'title': package.title, 'layout': package.layout, 'proprietary': package.proprietary,
                               'custom': package.custom,
                               'dependencies': [str(item) for item in package.dependencies]})
            request = stage / 'request.json'
            request.write_text(json.dumps(copied))
            # -P keeps the caller's working directory off sys.path so local files cannot shadow modules.
            result = subprocess.run([sys.executable, '-P', '-m', 'evlet.builds', str(request), str(stage / 'manifest.json')],
                                    capture_output=True, text=True, timeout=120)
            if result.returncode:
                raise ValueError('Application build failed:\n' + result.stderr.strip())
            manifest = json.loads((stage / 'manifest.json').read_text())
            manifest['outputs'] = {str(path.relative_to(stage)): hashlib.sha256(path.read_bytes()).hexdigest()
                                   for path in sorted((stage / 'sources').rglob('*')) if path.is_file() and '__pycache__' not in path.parts}
            manifest.update(fingerprint=fingerprint, inputs=inputs)
            atomic_json(stage / 'manifest.json', manifest)
            request.unlink()
            if {package.name: package.locked() for package in packages} != inputs['apps']:
                raise ValueError('App sources changed during build; retry with stable sources')
            try:
                os.rename(stage, target)
            except OSError:
                # Another process published the same generation first (EEXIST or ENOTEMPTY).
                if not (target / 'manifest.json').is_file():
                    raise
    manifest = json.loads((target / 'manifest.json').read_text())
    if manifest.get('inputs') != inputs or manifest.get('version') != VERSION:
        raise ValueError('Build generation is incompatible or damaged')
    for name, digest in manifest.get('outputs', {}).items():
        file = target / name
        if not file.resolve().is_relative_to(target) or file.is_symlink() or not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise ValueError('Build generation content differs from its manifest: ' + name)
    pinned = tuple(replace(package, path=target / 'sources' / package.name) for package in packages)
    SOURCES.update({str(copy.path): str(package.path) for copy, package in zip(pinned, packages)})
    try:
        same = json.loads((base / 'current.json').read_text()).get('fingerprint') == fingerprint
    except (OSError, ValueError):
        same = False
    if not same:
        try:
            atomic_json(base / 'current.json', {'fingerprint': fingerprint})
        except PermissionError:
            pass  # only a note of the last build; a sandboxed instance may not write it (evlet/sandbox.py)
    return pinned, manifest


# Build copy folder -> app folder, for every generation this process prepared. evlet dev and evlet serve use it
# to show app paths in tracebacks (evlet.cli.serve.show_source_paths).
SOURCES = {}


def source_path_text(text, origins=None):
    """`text` (a traceback, say) with build copy paths replaced by the app paths they were copied from."""
    for copy, origin in sorted((origins if origins is not None else SOURCES).items(), key=lambda item: -len(item[0])):
        text = text.replace(copy, origin)
    return text


def source_path(filename, origins):
    """An app file's own path for a path in a build copy (`origins` maps copy folders to app folders)."""
    for copy, origin in origins.items():
        if filename == copy or filename.startswith(copy.rstrip(os.sep) + os.sep):
            return origin + filename[len(copy.rstrip(os.sep)):]
    return filename


def build_error(exc, origins):
    """An app's import or definition error as `file:line: Type: message`, with app paths, not build copy paths.

    EVLET_DEBUG=1 adds the full traceback."""
    import traceback
    frames = [frame for frame in traceback.extract_tb(exc.__traceback__)
              if source_path(frame.filename, origins) != frame.filename]
    if isinstance(exc, SyntaxError) and exc.filename:
        where = f'{source_path(exc.filename, origins)}:{exc.lineno}: '
    else:
        where = f'{source_path(frames[-1].filename, origins)}:{frames[-1].lineno}: ' if frames else ''
    message = source_path_text(exc.msg if isinstance(exc, SyntaxError) and exc.filename else str(exc), origins)
    text = f'{where}{type(exc).__name__}: {message}'
    if os.environ.get('EVLET_DEBUG') == '1':
        text = source_path_text(''.join(traceback.format_exception(exc)), origins) + text
    return text


def dependency_fingerprint(packages):
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    apps = {canonicalize_name(package.name) for package in packages}
    result, visited = {}, set()
    def visit(requirement):
        name = canonicalize_name(requirement.name)
        key = (name, tuple(sorted(requirement.extras)))
        if name in apps or key in visited: return
        visited.add(key)
        distribution = metadata.distribution(requirement.name)
        result[name] = {'version': distribution.version,
                        'metadata_sha256': hashlib.sha256((distribution.read_text('METADATA') or '').encode()).hexdigest(),
                        'source_sha256': hashlib.sha256((distribution.read_text('direct_url.json') or '').encode()).hexdigest()}
        for value in distribution.requires or ():
            child = Requirement(value)
            if not child.marker or any(child.marker.evaluate({'extra': extra}) for extra in ('', *requirement.extras)):
                visit(child)
    for package in packages:
        for requirement in package.dependencies:
            if not requirement.marker or requirement.marker.evaluate(): visit(requirement)
    return result


if __name__ == '__main__':
    from packaging.requirements import Requirement
    from .packages import Package
    request, output = map(Path, sys.argv[1:])
    items = json.loads(request.read_text())
    origins = {item['path']: item.pop('origin', item['path']) for item in items}
    packages = tuple(Package(**{**item, 'path': Path(item['path']),
                               'dependencies': tuple(Requirement(value) for value in item['dependencies'])})
                     for item in items)
    try:
        output.write_text(json.dumps(describe(packages), sort_keys=True))
    except Exception as exc:
        print(build_error(exc, origins), file=sys.stderr)
        raise SystemExit(1) from None
