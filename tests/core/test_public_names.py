"""The evlet package's names: lazy exports, renamed names that warn once, and what a bare `import evlet` sets up."""

import ast
import subprocess
import sys
import textwrap
import warnings

import pytest

import evlet
import evlet.fields
import evlet.ui.application
from evlet import AnyLink, Application, DevApp, LocalAuth, Database, Registry, State
from evlet.migrations import field_code

RENAMED = [('App', lambda: evlet.App, DevApp), ('Reference', lambda: evlet.Reference, AnyLink),
           ('State.Rule', lambda: evlet.State.Rule, State.Move), ('App', lambda: evlet.ui.application.App, DevApp)]


def test_new_names_are_exported_and_old_names_are_not_listed():
    for old, new in (('App', 'DevApp'), ('Reference', 'AnyLink')):
        assert new in evlet.__all__ and old not in evlet.__all__
    assert State.Move is evlet.declarations.Move and isinstance(AnyLink(), evlet.fields.Field)
    assert issubclass(DevApp, Application) and evlet.ui.application.DevApp is DevApp
    assert State.Move('draft', 'done').to == 'done'
    assert set(evlet.__all__) <= set(dir(evlet)) and all(hasattr(evlet, name) for name in evlet.__all__)


@pytest.mark.parametrize('old, read, new', RENAMED, ids=['evlet.App', 'evlet.Reference', 'State.Rule', 'ui.application.App'])
def test_an_old_name_warns_once_at_the_caller_and_is_the_same_object(monkeypatch, old, read, new):
    monkeypatch.setattr(evlet.fields, '_WARNED', set())
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        first, second = read(), read()
    assert first is second is new
    found = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert len(found) == 1 and new.__name__ in str(found[0].message) and found[0].filename == __file__


def test_from_import_of_an_old_name_still_works():
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', DeprecationWarning)
        from evlet import App, Reference
        rule = State.Rule('draft', 'done')
    assert App is DevApp and Reference is AnyLink and isinstance(rule, State.Move) and isinstance(AnyLink(), Reference)


def test_pytest_does_not_turn_deprecation_warnings_into_errors():
    # Tests may use the old names; a filter that errors on DeprecationWarning would break them.
    assert not any(action == 'error' and issubclass(DeprecationWarning, category)
                   for action, _message, category, _module, _line in warnings.filters)


def test_makemigration_writes_the_new_field_name():
    field = AnyLink(index=True)
    field.name = 'source'
    code, names = field_code(field)
    assert code.startswith('AnyLink(') and names == {'AnyLink'}


def test_type_checkers_see_every_lazy_export_from_its_module():
    tree = ast.parse(open(evlet.__file__).read())
    block = next(node for node in tree.body if isinstance(node, ast.If) and getattr(node.test, 'id', None) == 'TYPE_CHECKING')
    assert {alias.name: node.module for node in block.body if isinstance(node, ast.ImportFrom) for alias in node.names} == evlet._LAZY_EXPORTS
    from evlet import AI
    from evlet.eva import AI as OriginalAI
    assert AI is OriginalAI and evlet.AI is AI


def test_dev_app_checks_its_name_and_takes_an_explicit_database(tmp_path):
    with pytest.raises(ValueError, match='application name'):
        DevApp('bad name')
    database = Database(tmp_path / 'dev.sqlite3', Registry())
    with pytest.raises(ValueError, match='Register models on the supplied database registry'):
        DevApp('demo', models=(evlet.Model,), database=database)
    app = DevApp('demo', database=database)
    assert isinstance(app.business.auth, LocalAuth) and app.database is database
    with pytest.raises(AttributeError):
        evlet.ui.application.Missing  # noqa: B018


@pytest.mark.slow
@pytest.mark.parametrize('first_import', ['import evlet', 'import evlet.models'])
def test_a_bare_import_sets_up_every_build_step_and_loads_no_optional_integration(first_import):
    # Importing a submodule runs evlet/__init__.py first, so the steps are set whichever import comes first.
    script = first_import + textwrap.dedent('''
        import dataclasses
        import sys
        import warnings
        warnings.simplefilter('error')
        import evlet
        from evlet import models
        optional = {'evlet.eva', 'evlet.tenancy', 'evlet.printing', 'evlet.mcp'}
        assert not optional & set(sys.modules), optional & set(sys.modules)
        seen = []
        wrap = lambda name, function: lambda *args: (seen.append(name), function(*args))[1]
        models.STEPS = dataclasses.replace(models.STEPS, **{field.name: wrap(field.name, getattr(models.STEPS, field.name))
                                                            for field in dataclasses.fields(models.STEPS)})

        class Entry(evlet.Model):
            class Meta:
                ledger = True
            amount = evlet.Integer()

        class Note(evlet.Model):
            class Meta:
                activity = evlet.Activity()
            title = evlet.Text()
            docstate = evlet.State(evlet.State.Step('draft'), evlet.State.Step('done'),
                                   rules=(evlet.State.Move('draft', 'done', 'Done'),))

        evlet.Registry(Entry, Note).schema()
        # kept_plan and posted_reads need a calculation plan or a release step.
        missing = {field.name for field in dataclasses.fields(models.STEPS)} - set(seen) - {'kept_plan', 'posted_reads'}
        assert not missing, missing
        from evlet import AI, PrintDesign, TenantApplication, LambdaHTTP, Mail, AppDefinition
        print('ok')
    ''')
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)
    assert result.stdout.strip() == 'ok', result.stderr
