"""Package layers: a module imports only from its own layer or a lower one (docs/internal/architecture.md).

evlet/ui/, evlet/cli/ and evlet/resources/ sit above the layers; a layered module that imports them is listed
in ALLOWED_TOP.
"""

import ast

import pytest

from support import ROOT

PACKAGE = ROOT / 'evlet'
THIS = 'tests/guards/test_layers.py'

# Lowest first.
LAYERS = {
    'core': 'adapter qb identity fields models declarations expressions calc reactivity currencies richtext naming indexes '
            'query audit sections periods templates model_keyed',
    'access': 'auth permissions',
    'data': 'database sqlite migrations ledger writes storage object_storage secrets sequences images',
    'engine': 'documents statemanager guards activity measures unsaved mentions meaning prompts',
    'web': 'app runtime oidc routing business forms workspaces services events jobs framework devlink discovery search imports hosts sites site_pages',
    'admin': 'controls controls_export controls_system customization settings printing manage',
    'ai': 'eva tools app_tools mcp connector connectors assistants mailboxes',
    'site': 'sandbox instances packages builds deployment tenancy serverless testing',
}
LAYER = {module: number for number, modules in enumerate(LAYERS.values()) for module in modules.split()}
NAME = dict(enumerate(LAYERS))
TOP = ('ui', 'cli')  # packages above every layer; imports of them are named 'ui.metadata', 'cli.project', ...

# Function-level imports that still point upward, as (importing module, imported module). Only shrinks.
ALLOWED_UPWARD = {
    # core
    ('currencies', 'auth'),
    ('declarations', 'auth'),
    ('naming', 'migrations'),
    ('periods', 'controls'),
    ('sections', 'documents'),
    ('sections', 'permissions'),
    # access
    ('auth', 'controls'),
    ('auth', 'migrations'),
    ('auth', 'routing'),
    # data
    ('database', 'activity'),
    ('database', 'documents'),
    ('database', 'measures'),
    ('images', 'business'),
    ('migrations', 'activity'),
    ('migrations', 'controls'),
    ('migrations', 'controls_export'),
    ('migrations', 'documents'),
    ('migrations', 'framework'),
    ('migrations', 'statemanager'),
    ('sequences', 'activity'),
    ('sequences', 'documents'),
    # engine
    ('documents', 'jobs'),
    ('documents', 'printing'),
    ('mentions', 'connectors'),
    ('unsaved', 'controls'),
    ('unsaved', 'jobs'),
    # web
    ('app', 'eva'),
    ('app', 'instances'),
    ('app', 'printing'),
    ('business', 'assistants'),
    ('business', 'connectors'),
    ('business', 'controls'),
    ('business', 'mailboxes'),
    ('business', 'printing'),
    ('business', 'settings'),
    ('business', 'tools'),
    ('devlink', 'controls'),
    ('framework', 'controls'),
    ('framework', 'tools'),
    # admin
    ('controls', 'connectors'),
    ('controls', 'eva'),
    ('controls', 'tools'),
    ('controls_system', 'instances'),
    ('controls_system', 'packages'),
}

# Imports of evlet.ui / evlet.cli from layered modules, at module or function level. Only shrinks.
ALLOWED_TOP = {
    # core
    ('models', 'ui.metadata'),
    ('models', 'ui.scripts'),
    ('query', 'ui.metadata'),
    # engine
    ('documents', 'ui.metadata'),
    ('guards', 'ui.metadata'),
    ('meaning', 'ui.metadata'),
    ('measures', 'ui.metadata'),
    ('mentions', 'ui.metadata'),
    ('prompts', 'ui.metadata'),
    ('prompts', 'ui.scripts'),
    # web
    ('app', 'ui.routes'),
    ('business', 'ui.metadata'),
    ('forms', 'ui.metadata'),
    ('search', 'ui.metadata'),
    # admin
    ('controls_export', 'ui.metadata'),
    ('controls_system', 'cli.proxy'),
    ('customization', 'ui.metadata'),
    ('printing', 'ui.metadata'),
    ('settings', 'ui.metadata'),
    # ai
    ('assistants', 'ui.routes'),
    ('assistants', 'ui.serving'),
    # site
    ('builds', 'cli.project'),
    ('deployment', 'ui.serving'),
    ('instances', 'cli.project'),
    ('packages', 'cli.project'),
}




def layered_modules():
    return sorted(path.stem for path in PACKAGE.glob('*.py') if path.stem not in ('__init__', '__main__'))


def imported_modules(node):
    """The evlet modules one import statement in a package-root module names."""
    if isinstance(node, ast.ImportFrom):
        if node.level == 1 or (node.level == 0 and node.module and node.module.split('.')[0] == 'evlet'):
            parts = (node.module or '').split('.')[node.level == 0:]
            if parts and parts[0] in TOP:
                if len(parts) > 1:
                    return ['.'.join(parts[:2])]  # from .ui.metadata import x
                return [f'{parts[0]}.{alias.name}' for alias in node.names]  # from .ui import metadata
            if parts and parts[0]:
                return [parts[0]]
            return [alias.name for alias in node.names]  # from . import qb, models
        return []
    if isinstance(node, ast.Import):
        names = [alias.name.split('.')[1:] for alias in node.names if alias.name.startswith('evlet.')]
        return ['.'.join(parts[:2]) if parts[0] in TOP else parts[0] for parts in names]
    return []


def is_top(target):
    return target.split('.')[0] in TOP


def imports(module):
    """(imported module, line, inside a function) for every evlet import in a layered module."""
    tree = ast.parse((PACKAGE / f'{module}.py').read_text(), filename=f'evlet/{module}.py')

    def walk(node, in_function):
        for child in ast.iter_child_nodes(node):
            nested = in_function or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            for target in imported_modules(child):
                if target in LAYER or is_top(target):
                    yield target, child.lineno, in_function
            yield from walk(child, nested)
    yield from walk(tree, False)


@pytest.fixture(scope='module')
def found():
    """Every evlet import of every layered module, parsed once."""
    return {module: list(imports(module)) for module in layered_modules()}


def upward(found):
    return [(module, target, line, nested) for module, rows in found.items() if module in LAYER
            for target, line, nested in rows if not is_top(target) and LAYER[target] > LAYER[module]]


def top(found):
    return [(module, target, line) for module, rows in found.items() for target, line, _ in rows if is_top(target)]


def where(module, target, line):
    above = NAME[LAYER[target]] if target in LAYER else 'above the layers'
    return f'evlet/{module}.py:{line} ({NAME[LAYER[module]]}) imports {target} ({above})'


def test_every_module_has_a_layer(found):
    missing = [module for module in found if module not in LAYER]
    assert not missing, f'Put each new module in a layer in {THIS} LAYERS: {missing}'
    gone = sorted(set(LAYER) - set(found))
    assert not gone, f'Remove modules that no longer exist from {THIS} LAYERS: {gone}'


def test_no_module_level_import_points_upward(found):
    wrong = [where(module, target, line) for module, target, line, nested in upward(found) if not nested]
    assert not wrong, 'Module-level imports must point to the same or a lower layer:\n' + '\n'.join(wrong)


def test_function_level_upward_imports_are_listed(found):
    new = [where(module, target, line) for module, target, line, nested in upward(found)
           if nested and (module, target) not in ALLOWED_UPWARD]
    assert not new, 'Imports must point to the same or a lower layer; move the code instead:\n' + '\n'.join(new)


def test_no_layered_module_imports_ui_or_cli(found):
    new = [f'evlet/{module}.py:{line} imports evlet.{target}' for module, target, line in top(found)
           if module in LAYER and (module, target) not in ALLOWED_TOP]
    assert not new, 'Layered modules must not import evlet.ui or evlet.cli; move the code below:\n' + '\n'.join(new)


@pytest.mark.parametrize('name', ['ALLOWED_UPWARD', 'ALLOWED_TOP'])
def test_allowlists_only_shrink(found, name):
    present = ({(module, target) for module, target, _, _ in upward(found)} if name == 'ALLOWED_UPWARD'
               else {(module, target) for module, target, _ in top(found)})
    stale = sorted(globals()[name] - present)
    assert not stale, f'These imports are gone; delete them from {name} in {THIS}: {stale}'


def test_the_parser_sees_module_and_function_level_imports(found):
    database = {(target, nested) for target, _, nested in found['database']}
    assert ('images', False) in database and ('qb', False) in database
    assert any(target == 'documents' and nested for target, nested in database)
    assert ('ui.metadata', False) in {(target, nested) for target, _, nested in found['business']}
    assert ('cli.project', True) in {(target, nested) for target, _, nested in found['instances']}
