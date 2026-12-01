"""Every framework table holding model names is registered for DeleteModel (evlet/model_keyed.py).

The scan reads each TableDefinition(...) in evlet/ from the source, so a table defined inside a function counts too.
"""

import ast
import importlib
from pathlib import Path
import subprocess
import sys

from evlet import model_keyed
from evlet.writes import STORE_OF

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / 'evlet'
# Column names that hold a model's storage name.
MODEL_COLUMNS = {'model', 'resource', 'collection', 'context_model'}
# Columns with those names that hold something else, and why.
NOT_MODELS = {
    ('evlet_eva_runs', 'model'): 'the AI model a run used',
    ('evlet_eva_usage', 'model'): 'the AI model a call used',
}


def framework_tables():
    """{table: (module, [column names])} for every TableDefinition of an evlet_* table in evlet/*.py."""
    found = {}
    for path in sorted(PACKAGE.glob('*.py')):
        tree = ast.parse(path.read_text(), filename=str(path))
        constants = {node.targets[0].id: node.value.value for node in tree.body
                     if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                     and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'TableDefinition' and node.args):
                continue
            first = node.args[0]
            name = first.value if isinstance(first, ast.Constant) else constants.get(getattr(first, 'id', None))
            if not isinstance(name, str) or not name.startswith('evlet_'):
                continue
            columns = [item.args[0].value for item in ast.walk(node) if isinstance(item, ast.Call)
                       and getattr(item.func, 'id', None) == 'Column' and item.args and isinstance(item.args[0], ast.Constant)]
            found.setdefault(name, (path.stem, columns))
    return found


def registered():
    return {(entry.table, entry.column): entry for entry in model_keyed.entries()}


def test_the_scan_finds_framework_tables():
    tables = framework_tables()
    # Defined at module level, in a tuple, inside a function and under a constant name.
    for name in ('evlet_activity', 'evlet_user_prefs', 'evlet_releases', 'evlet_sections', 'evlet_eva_conversations'):
        assert name in tables


def test_every_table_with_a_model_column_is_registered():
    entries = registered()
    tables = {entry.table for entry in entries.values()}
    missing = [f'{table}.{column} ({module}.py)' for table, (module, columns) in sorted(framework_tables().items())
               for column in columns if (column in MODEL_COLUMNS or column.endswith('_model'))
               and (table, column) not in NOT_MODELS and table not in tables]
    assert not missing, ('These framework tables hold model names but DeleteModel would leave their rows behind. Register each in '
                         'its module with evlet.model_keyed.register(table, column, ...), or add it to NOT_MODELS with the reason: '
                         + ', '.join(missing))


def test_registered_entries_name_real_tables_columns_and_stores():
    tables = framework_tables()
    for (table, column), entry in registered().items():
        assert table in tables, f'{table} is registered but no TableDefinition makes it'
        assert column in tables[table][1], f'{table} has no column {column}'
        assert entry.store == STORE_OF.get(table, 'main'), f'{table} lives in the {STORE_OF.get(table, "main")} store'
        assert set(entry.clear) <= set(tables[table][1])


def test_import_evlet_loads_every_registering_module():
    # The owners that load on first use register only once imported; DeleteModel asks model_keyed.entries(),
    # which imports them through the hook evlet/__init__.py sets.
    for path in PACKAGE.glob('*.py'):
        source = path.read_text()
        if 'model_keyed.register(' in source:
            importlib.import_module(f'evlet.{path.stem}')
    everything = sorted(registered())
    script = ('import evlet\nfrom evlet import model_keyed\n'
              'print(sorted((entry.table, entry.column) for entry in model_keyed.entries()))')
    fresh = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, check=True, cwd=ROOT).stdout
    assert fresh.strip() == str(everything)
