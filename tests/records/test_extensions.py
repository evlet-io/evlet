"""evlet.Extend: @validate checks one app adds to another app's model (docs/guides/extend-a-model.md)."""

import textwrap

import pytest

from evlet import Child, Database, Decimal, Extend, Model, Registry, Rule, Table, Text, ValidationError, validate
from support import client
from support_web import forget_modules, start

ORDER = []


class Line(Child):
    qty = Decimal(scale=2)


class Quote(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    customer = Text()
    notes = Text()
    lines = Table(Line)

    @validate
    def own(self):
        ORDER.append('own')


class First(Extend):
    @validate
    def po_needed(self):
        ORDER.append('first')
        if self.customer == 'Acme' and not self.notes:
            raise ValidationError({'notes': 'Acme needs a PO number'})

    class Meta:
        model = 'quote'


class Second(Extend):
    @validate
    def last(self):
        ORDER.append('second')

    class Meta:
        model = 'quote'


def test_extensions_check_after_the_model_in_install_order(tmp_path):
    app = start(Database(tmp_path / 'db.sqlite3', Registry(Quote, extensions=(First, Second))))
    try:
        c = client(app)
        ORDER.clear()
        status, body, _ = c('POST', '/api/quote', {'customer': 'Acme'})
        assert status == 422 and body['fields']['notes'] == 'Acme needs a PO number'
        assert ORDER == ['own', 'first']
        ORDER.clear()
        assert c('POST', '/api/quote', {'customer': 'Acme', 'notes': 'PO 7'})[0] == 201
        assert ORDER == ['own', 'first', 'second']
    finally:
        app.database.close()


def test_the_schema_does_not_show_an_extension():
    plain, extended = Registry(Quote), Registry(Quote, extensions=(First,))
    assert plain.extensions == {} and extended.extensions == {Quote: (First,)}
    assert plain.ui_schema() == extended.ui_schema()


@pytest.mark.parametrize('model, message', [
    ('invoice', "First.Meta.model: there is no model 'invoice'"),
    ('quote_lines', 'Line is a Table row; extend its document'),
])
def test_a_model_that_cannot_be_extended_fails_at_start_up(monkeypatch, model, message):
    monkeypatch.setattr(First.Meta, 'model', model)
    with pytest.raises(ValueError, match=message):
        Registry(Quote, extensions=(First,))


@pytest.mark.parametrize('body, message', [
    ("    title = Text()\n", 'First.title: an Extend adds only @validate checks'),
    ("    def helper(self):\n        pass\n", 'First.helper: an Extend adds only'),
    ("    class Meta:\n        model = 'quote'\n        layout = ()\n", 'First.Meta supports model, not layout'),
    ("    class Meta:\n        model = 'quote'\n        script = 'quote.js'\n", 'First.Meta supports model, not script'),
    ("    pass\n", 'name the model it extends'),
])
def test_an_extension_only_adds(body, message):
    source = 'class First(Extend):\n' + body + ("    class Meta:\n        model = 'quote'\n" if 'Meta' not in body and body.strip() != 'pass' else '')
    with pytest.raises(ValueError, match=message):
        exec(source, {'Extend': Extend, 'Text': Text})


def test_a_flat_app_extends_another_apps_model(tmp_path):
    from evlet.cli.app import create_app
    from evlet.cli.install import install
    from evlet.cli.instance import create_instance
    from evlet.instances import load_runtime
    project = tmp_path / 'project'
    (project / 'apps').mkdir(parents=True)
    (project / 'instances').mkdir()
    create_app(project, 'sales')
    acme = create_app(project, 'acme')
    # The extending app needs no model of its own.
    (acme / 'models/item.py').unlink()
    (acme / 'models/extend.py').write_text(textwrap.dedent('''
        from evlet import Extend, ValidationError, validate


        class AcmeItem(Extend):
            @validate
            def no_blanks(self):
                if self.title.startswith(' '):
                    raise ValidationError({'title': 'Acme titles start with a letter'})

            class Meta:
                model = 'sales.SalesItem'
        '''))
    create_instance(project, 'acme')
    install(project, 'acme', app_name='sales', trust=True)
    install(project, 'acme', app_name='acme', trust=True)
    app = load_runtime(project, 'acme')
    try:
        model = app.database.registry.resolve('sales.SalesItem')
        extension, = app.database.registry.extensions[model]
        assert extension.__name__ == 'AcmeItem'
    finally:
        app.database.close()
        forget_modules('sales', 'acme')
