"""Builds of local apps (evlet.builds): flat discovery, atomic generations, source hashing, abstract models, and the
amendment reference app installed and used end to end over HTTP."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from importlib import import_module
import os
import re
import shutil
import sys

import pytest

from evlet import Application, Database, Link, LocalAuth, Model, Registry, Rule, Text, User
from evlet.builds import discover, prepare
from evlet.cli.app import create_app
from evlet.cli.instance import create_instance
from evlet.cli.install import install
from evlet.instances import activate_generation, load_definitions, load_runtime
from evlet.packages import Package, read_package, resolve_packages
from support import PASSWORD, ROOT, client, http
from support_cli import forget


@pytest.fixture
def bare(tmp_path):
    """A project folder with apps/ and instances/ but no .venv or project.json."""
    root = tmp_path / 'project'
    (root / 'apps').mkdir(parents=True)
    (root / 'instances').mkdir()
    return root


def started(database):
    """An initialized application with an admin account."""
    app = Application(database, auth=LocalAuth(database, origins=('http://127.0.0.1:8000',), secure_cookies=False, allow_setup=True))
    app.initialize()
    http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})
    return app


def test_a_flat_app_is_discovered_and_a_failed_build_keeps_the_published_generation(bare, monkeypatch, tmp_path):
    create_app(bare, 'notes')
    package = read_package(bare / 'apps/notes')
    assert package.layout == 'flat' and not (package.path / 'hooks.py').exists()
    monkeypatch.chdir(tmp_path)
    packages = resolve_packages(bare, ['notes'])
    _, first = prepare(bare, packages)
    assert first['models'][0]['resource'] == 'notes.NotesItem'
    assert prepare(bare, packages)[1]['fingerprint'] == first['fingerprint']
    pointer = (bare / '.evlet/current.json').read_bytes()
    model = package.path / 'models/item.py'
    model.write_text(model.read_text() + '\nraise ValueError("broken build")\n')
    with pytest.raises(ValueError, match='broken build'):
        prepare(bare, packages)
    assert (bare / '.evlet/current.json').read_bytes() == pointer
    assert not list((bare / 'instances').rglob('*.sqlite3')) and not list((bare / '.evlet/builds').glob('.build-*'))


def test_an_unchanged_generation_is_prepared_without_writing(bare, monkeypatch):
    """So a process that may only read the project's code can start an instance built by another user."""
    from evlet.cli import project
    create_app(bare, 'notes')
    packages = resolve_packages(bare, ['notes'])
    _, first = prepare(bare, packages)

    def refuse(*args, **kwargs):
        raise PermissionError('read-only project')
    with monkeypatch.context() as patch:
        patch.setattr(project, 'atomic_json', refuse)
        assert prepare(bare, packages)[1]['fingerprint'] == first['fingerprint']
    (bare / '.evlet/current.json').write_text('{"fingerprint": "older"}')
    prepare(bare, packages)
    assert first['fingerprint'] in (bare / '.evlet/current.json').read_text()


def test_build_errors_name_the_app_file_not_the_build_copy(bare):
    create_app(bare, 'notes')
    model = bare / 'apps/notes/models/item.py'
    model.write_text(model.read_text() + '\nfrom evlet import Nope\n')
    with pytest.raises(ValueError) as caught:
        prepare(bare, resolve_packages(bare, ['notes']))
    message = str(caught.value)
    assert f'{bare}/apps/notes/models/item.py:' in message and 'ImportError' in message
    assert '.build-' not in message and '<frozen' not in message


def test_a_flat_app_may_have_a_single_models_module(bare, monkeypatch, tmp_path):
    package = read_package(create_app(bare, 'notes'))
    shutil.rmtree(package.path / 'models')
    (package.path / 'models.py').write_text('from evlet import Model, Rule, Text\n\n\nclass Note(Model):\n'
                                            "    permissions = {'admin': Rule(('read',))}\n    title = Text()\n")
    monkeypatch.chdir(tmp_path)
    _, manifest = prepare(bare, resolve_packages(bare, ['notes']))
    assert [model['resource'] for model in manifest['models']] == ['notes.Note']


def test_source_hashes_skip_generated_files_dotfiles_and_environments_and_reject_links(bare, tmp_path):
    package = read_package(create_app(bare, 'notes'))
    root = package.path
    before = package.locked()
    (root / '__pycache__').mkdir()
    (root / '__pycache__/ignored.pyc').write_bytes(b'cache')
    (root / 'build').mkdir()
    (root / 'build/ignored.py').write_text('raise RuntimeError()')
    assert package.locked() == before
    (root / '.env').write_text('SECRET=1')
    venv = root / 'venv'
    (venv / 'lib').mkdir(parents=True)
    (venv / 'pyvenv.cfg').write_text('home = /usr/bin')
    (venv / 'lib64').symlink_to(venv / 'lib')
    (root / 'tests/test_item.py').write_text('')
    (root / 'services/build').mkdir(parents=True)
    (root / 'services/build/steps.py').write_text('')
    files = {str(path.relative_to(root)) for path in read_package(root).source_files()}
    assert '.env' not in files and not any(name.startswith(('venv', 'tests')) for name in files)
    assert 'services/build/steps.py' in files and 'models/item.py' in files
    (root / 'models/escape.py').symlink_to(tmp_path / 'elsewhere.py')
    with pytest.raises(ValueError, match='symbolic'):
        package.locked()


def test_a_legacy_lock_digest_keeps_its_original_file_selection(tmp_path):
    root = tmp_path / 'legy'
    (root / 'legy/build').mkdir(parents=True)
    (root / 'pyproject.toml').write_text('[project]\nname = "legy"\n')
    (root / 'legy/__init__.py').write_text('')
    (root / 'legy/build/__init__.py').write_text('')
    (root / 'legy/.DS_Store').write_bytes(b'x')
    digest = hashlib.sha256()
    for path in [root / 'pyproject.toml', *sorted((root / 'legy').rglob('*'))]:
        if path.is_file():
            digest.update(str(path.relative_to(root)).encode() + b'\0')
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    assert Package(root, 'legy', '1.0', 'Legy', ()).locked()['sha256'] == digest.hexdigest()


def test_a_concurrent_build_reuses_the_published_generation(bare, monkeypatch, tmp_path):
    from evlet import builds
    create_app(bare, 'notes')
    monkeypatch.chdir(tmp_path)
    packages = resolve_packages(bare, ['notes'])
    _, first = prepare(bare, packages)
    published = bare / '.evlet/builds' / first['fingerprint']
    hidden = published.with_name('hidden')
    published.rename(hidden)
    real_rename = os.rename

    def racing_rename(source, target):
        # The other process publishes just before this one renames its stage.
        real_rename(hidden, target)
        return real_rename(source, target)
    monkeypatch.setattr(builds.os, 'rename', racing_rename)
    assert prepare(bare, packages)[1]['fingerprint'] == first['fingerprint']


def test_the_build_subprocess_ignores_modules_in_the_working_directory(bare, monkeypatch, tmp_path):
    create_app(bare, 'notes')
    cwd, marker = tmp_path / 'elsewhere', tmp_path / 'shadowed'
    cwd.mkdir()
    (cwd / 'decimal.py').write_text(f'open({str(marker)!r}, "w").close()\nraise SystemExit("shadow module imported")\n')
    monkeypatch.chdir(cwd)
    prepare(bare, resolve_packages(bare, ['notes']))
    assert not marker.exists()


def test_the_active_generation_pins_late_imports_and_rejects_a_replacement(flat):
    (flat / 'apps/notes/support.py').write_text('value = "original"\n')
    install(flat, 'acme', trust=True)
    app = load_runtime(flat, 'acme')
    with activate_generation(app):
        (flat / 'apps/notes/support.py').write_text('value = "changed"\n')
        pinned, manifest = prepare(flat, resolve_packages(flat, ['notes']))
        with pytest.raises(ValueError, match='generation is active'):
            load_definitions(pinned, modules=manifest['modules'])
        assert import_module('notes.support').value == 'original'
    definitions = load_definitions(pinned, modules=manifest['modules'])
    assert import_module('notes.support').value == 'changed'
    assert load_definitions(pinned, modules=manifest['modules'])[0][1].models[0] is definitions[0][1].models[0]
    app.database.close()


ABSTRACT = '''from evlet import Child, Decimal, Integer, Model, Rule, Table, Text
from evlet.calc import F


class TradeDocument(Model):
    """A shared base in models/: fields, a Table and derive(), but no table of its own."""
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}

    class Meta:
        abstract = True
        calculation_language = 'finite-v1'

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Decimal(scale=2, default=0)
        amount = Decimal(scale=2, compute=F('qty') * F('rate'))

    party = Text()
    lines = Table(Line)
    total = Decimal(scale=2, compute=lines.sum('amount'))
    line_count = Integer(derived=True)

    def derive(self):
        self.line_count = len(self.lines)


class SalesOrder(TradeDocument):
    class Meta:
        calculation_language = 'finite-v1'


class PurchaseOrder(TradeDocument):
    """Inherits the base's Meta without repeating abstract: concrete."""
'''


def flat_models(bare, monkeypatch, files):
    """The notes app with these models/ files instead of the scaffold's, importable from this process."""
    package = read_package(create_app(bare, 'notes'))
    shutil.rmtree(package.path / 'models')
    (package.path / 'models').mkdir()
    for name, text in {'__init__.py': '', **files}.items():
        (package.path / 'models' / name).write_text(text)
    monkeypatch.syspath_prepend(str(package.path.parent))
    return discover(package)


def test_abstract_models_are_bases_without_tables(bare, monkeypatch, tmp_path):
    definition = flat_models(bare, monkeypatch, {'trade.py': ABSTRACT})
    assert [model.__name__ for model in definition.models] == ['PurchaseOrder', 'SalesOrder']
    module = sys.modules['notes.models.trade']
    base = module.TradeDocument
    assert base.__abstract__ and not module.SalesOrder.__abstract__ and not module.PurchaseOrder.__abstract__
    registry = Registry(*definition.models)
    tables = {entry['name'] for entry in registry.schema()['models']}
    assert {'salesorder', 'purchaseorder'} <= tables and not any('tradedocument' in name for name in tables)
    app = started(Database(tmp_path / 'abstract.sqlite3', registry))
    try:
        with app.business.context(User(1, 'admin', 'admin')) as context:
            for model in (module.SalesOrder, module.PurchaseOrder):
                record = context.get(model, context.create(model, party='Acme', children={'lines': [{'qty': '2', 'rate': '5'}, {}]}).id)
                assert (str(record.total), record.line_count) == ('10.00', 2)
        assert app.database.count(module.SalesOrder) == app.database.count(module.PurchaseOrder) == 1
        with app.business.context(User(1, 'admin', 'admin')) as context, \
                pytest.raises(ValueError, match=r'TradeDocument is abstract \(Meta.abstract = True\) and has no table'):
            context.create(base, party='Acme')
    finally:
        app.database.close()
    with pytest.raises(ValueError, match=r'TradeDocument is abstract .*; register the models built from it'):
        Registry(base)

    class Payment(Model):
        permissions = {'admin': Rule(('read',))}
        document = Link(base)
    with pytest.raises(ValueError, match=r'Link Payment.document: TradeDocument is abstract'):
        Registry(module.SalesOrder, Payment)
    # Class-creation checks still run on an abstract class.
    with pytest.raises(ValueError):
        class Broken(Model):
            class Meta:
                abstract = True
            x_field = Text()


SHARED_LINE = '''from evlet import Child, Decimal, Text


class LineBase(Child):
    """A shared row base in models/: not a model of its own, and not marked abstract."""
    qty = Decimal(scale=2, default=1)
    rate = Decimal(scale=2, default=0)


class PurchaseLine(LineBase):
    """A concrete row that two documents' Tables use."""
    item = Text(max_length=80)
'''

LINE_DOCUMENTS = '''from evlet import Model, Rule, Table, Text

from .lines import PurchaseLine


class PurchaseOrder(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    supplier = Text()
    lines = Table(PurchaseLine)


class PurchaseReturn(Model):
    permissions = {'admin': Rule(('read', 'create', 'update', 'delete'))}
    supplier = Text()
    lines = Table(PurchaseLine)
'''


def test_discovery_skips_child_rows_declared_in_models(bare, monkeypatch, tmp_path):
    definition = flat_models(bare, monkeypatch, {'lines.py': SHARED_LINE, 'documents.py': LINE_DOCUMENTS})
    assert [model.__name__ for model in definition.models] == ['PurchaseOrder', 'PurchaseReturn']
    documents = sys.modules['notes.models.documents']
    app = started(Database(tmp_path / 'lines.sqlite3', Registry(*definition.models)))
    try:
        with app.business.context(User(1, 'admin', 'admin')) as context:
            for model in (documents.PurchaseOrder, documents.PurchaseReturn):
                record = context.create(model, supplier='Gulf', children={'lines': [{'item': 'Bolt', 'qty': '3', 'rate': '2'}]})
                rows = context.get(model, record.id).lines
                assert [(row.item, str(row.qty), str(row.rate)) for row in rows] == [('Bolt', '3.00', '2.00')]
    finally:
        app.database.close()


# ---------- the amendment reference app ----------

@pytest.fixture(scope='module')
def _amendment(tmp_path_factory):
    from support_cli import forget
    root = tmp_path_factory.mktemp('amendment') / 'project'
    (root / 'instances').mkdir(parents=True)
    shutil.copytree(ROOT / 'examples/amendment', root / 'apps/amendment',
                    ignore=shutil.ignore_patterns('__pycache__', '*.egg-info', 'build', 'dist'))
    create_instance(root, 'acme')
    assert install(root, 'acme', app_name='amendment', trust=True)['apps'] == ['amendment']
    forget()
    return root


@pytest.fixture
def amendment(tmp_path, _amendment):
    return shutil.copytree(_amendment, tmp_path / 'project')


def test_first_admin_setup_over_http_is_development_only(amendment):
    """Under evlet serve the Administrator is set with evlet users set-password, never by the first local caller."""
    served = load_runtime(amendment, 'acme')
    served.initialize()
    try:
        assert http(served, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 403
    finally:
        served.database.close()


@pytest.mark.slow
def test_the_reference_app_full_public_flow(amendment):
    project = amendment
    app = load_runtime(project, 'acme', development=True)
    app.initialize()
    assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
    c = client(app)
    company = c('POST', '/api/company', {'title': 'Example'})[1]['id']
    warehouse = c('POST', '/api/warehouse', {'title': 'Stores', 'company': company})[1]['id']
    item = c('POST', '/api/itemmaster', {'title': 'Sample', 'description': 'Reference item'})[1]['id']
    bom = c('POST', '/api/bom', {'title': 'Standard', 'item': item, 'company': company})[1]['id']
    assert c('POST', '/api/stockbalance', {'item': item, 'warehouse': warehouse, 'actual_qty': '12'})[0] == 201
    values = {'title': 'SO-1', 'company': company, 'warehouse': warehouse, 'children': {'items': [{'_key': 'r1', 'item': item, 'qty': '3', 'rate': '2.25'}]}}
    preview = c('POST', '/api/_draft/salesorder', {'values': values, 'revision': 1})
    assert preview[0] == 200, preview
    assert preview[1]['values']['children']['items'][0]['available_qty'] == '12.0000'
    status, order, _ = c('POST', '/api/salesorder', values)
    assert status == 201, order
    assert order['total'] == '6.75' and order['children']['items'][0]['description'] == 'Reference item'
    source = c('GET', '/api/salesorder/' + str(order['id']))
    headers = {b'if-match': source[2][b'etag']}
    opened = c('POST', '/api/salesorder/' + str(order['id']) + '/actions/create_work_orders', {}, headers=headers)
    assert opened[0] == 200, opened
    prompt = opened[1]['_outcome']['prompt']
    row = prompt['values']['children']['items'][0]
    submission = {'values': {'children': {'items': [{'_key': row['_key'], 'selected': True, 'qty': '2', 'bom': bom}]}}}
    planned = c('POST', f"/api/_prompts/{prompt['ticket']}/submit", submission)
    assert planned[0] == 200, planned[1]
    assert c('POST', f"/api/_prompts/{prompt['ticket']}/submit", submission)[1] == planned[1]
    assert c('GET', '/api/workorder')[1]['total'] == 1
    assert c('GET', '/api/salesorder/' + str(order['id']))[2][b'etag'] == headers[b'if-match']
    # The order's key fields and its work orders, listed through the declared relation.
    schema = {model['name']: model for model in c('GET', '/api/schema')[1]['models']}
    assert schema['salesorder']['key_fields'] == ['company', 'warehouse', 'status', 'total']
    assert schema['salesorder']['relations'][0] == {'name': 'workorder.sales_order', 'label': 'Work orders', 'model': 'workorder',
                                                    'link': 'sales_order', 'limit': 5, 'order': ['-production_date', '-id']}
    related = c('GET', f"/api/salesorder/{order['id']}/related/workorder.sales_order")[1]
    assert related['total'] == 1 and related['limit'] == 5 and related['items'][0]['qty'] == '2.0000'
    report = c('POST', '/api/_reports/amendment.SalesRegister', {'filters': {'company': company}})
    assert report[0] == 200 and report[1]['rows'][0]['total'] == '6.75', report
    assert c('GET', f'/api/_services/amendment.services.integrations.warehouse.checks.balance_count?warehouse={warehouse}')[1] == {'count': 1}
    c('PATCH', f'/api/company/{company}', {'payment_days': 45}, headers={b'if-match': c('GET', f'/api/company/{company}')[2][b'etag']})
    quote = {'title': 'Q-1', 'inclusive': True, 'company': company, 'issued_on': '2026-11-01', 'discount_rate': '3.33',
             'children': {'lines': [{'_key': 'a', 'qty': '1', 'rate': '105'}, {'_key': 'b', 'qty': '2', 'rate': '10', 'taxable': False}]}}
    status, saved, _ = c('POST', '/api/quote', quote)
    assert status == 201, saved
    assert (saved['net_total'], saved['vat_total'], saved['taxable_net'], saved['grand_total']) == ('120.00', '5.00', '100.00', '125.00')
    # 120.00 * 3.33% = 3.996 is rounded half up to the Currency scale; the due date follows the company Link.
    assert (saved['discount'], saved['payable'], saved['valid_until']) == ('4.00', '121.00', '2026-12-16')
    assert c('POST', '/api/quote', {'title': 'Q-2'})[1]['valid_until'] is None
    url = f"/api/quote/{saved['id']}"

    def edit(body):
        return c('PATCH', url, body, headers={b'if-match': c('GET', url)[2][b'etag']})

    def move(target, to):
        return c('POST', f'{target}/moves/{to}', {}, headers={b'if-match': c('GET', target)[2][b'etag']})

    def act(body):
        return c('POST', url + '/actions/extend_validity', body, headers={b'if-match': c('GET', url)[2][b'etag']})
    assert saved['payment_days'] == 45 and edit({'payment_days': 10})[1]['valid_until'] == '2026-11-11'
    # The stage is a State: ordinary writes cannot set it, and the lost reason does not apply to a draft.
    assert edit({'docstate': 'sent'})[1]['fields'] == {'docstate': 'This changes only through its rules'}
    assert edit({'lost_reason': 'Ignored', 'labels': ['gold']})[1]['lost_reason'] is None
    # Row changes: add one line at the top without resending the others.
    kept = [row['id'] for row in c('GET', url)[1]['children']['lines']]
    added = edit({'children': {'lines': {'create': [{'_key': 'c', 'qty': '1', 'rate': '10', 'taxable': False}], 'order': ['c', *kept]}}})[1]
    assert added['grand_total'] == '135.00' and [row['id'] for row in added['children']['lines']] == [added['_row_ids']['c'], *kept]
    assert [(item['to'], item['allowed']) for item in added['_moves']] == [('sent', True)]
    assert act({'extra_days': 5})[1]['error'] == 'Extend validity is not available: the condition for this action is not met'
    # The quote number is null until the quote is sent, and only the engine writes it.
    assert saved['number'] is None and edit({'number': 'Q-1'})[1]['fields'] == {'number': 'This number is assigned by the system'}
    sent = move(url, 'sent')[1]
    assert sent['docstate'] == 'sent' and [item['to'] for item in sent['_moves']] == ['won', 'lost', 'draft', 'void']
    assert re.fullmatch(r'Q-[0-9]{4}-0001', sent['number'])
    # The quote's activity: the move and its number, then a note added on the locked quote.
    number_entry, moved = c('GET', url + '/activity')[1]['items'][:2]
    assert moved['kind'] == 'moved' and moved['data']['from'] == 'draft' and moved['data']['to'] == 'sent' and moved['data']['move'] == 'Send'
    assert number_entry['data'] == {'field': 'number', 'number': sent['number']}
    status, note, _ = c('POST', url + '/activity', {'kind': 'note', 'text': 'Customer asked for the PDF'})
    assert status == 201 and note['kind'] == 'note' and c('GET', url + '/activity')[1]['items'][0]['id'] == note['id']
    assert sent['_activity']['open_follow_ups'] == 0 and c('GET', url)[1]['_activity']['count'] == sent['_activity']['count'] + 1
    assert edit({'discount_rate': '5'})[1]['fields'] == {'discount_rate': 'This record is sent, so it is locked'}
    assert act({'extra_days': 0})[1]['fields'] == {'extra_days': 'Must be at least 1'}
    extended = act({'extra_days': 5})[1]
    assert (extended['payment_days'], extended['valid_until']) == (15, '2026-11-16')
    won = move(url, 'won')[1]
    assert won['docstate'] == 'won' and move(url, 'draft')[0] == 409
    # Winning posted one read-only ledger row through the Quote's @release hook.
    ledger = c('GET', '/api/salesledger')[1]['items']
    assert [(row['amount'], row['memo'], row['source']) for row in ledger] == [(won['payable'], 'Q-1', {'model': 'quote', 'id': won['id']})]
    assert c('POST', '/api/salesledger', {'amount': '1'})[0] == 403
    assert edit({'discount_rate': '5'})[1]['fields'] == {'discount_rate': 'This record is won, so it is locked'}
    # A lost quote takes a reason while locked; reopening it clears the reason, and a resent quote keeps its number.
    lost = c('POST', '/api/quote', {'title': 'Q-3', 'children': {'lines': [{'qty': '1', 'rate': '10'}]}})[1]
    lost_url = f"/api/quote/{lost['id']}"
    assert move(lost_url, 'sent')[0] == 200 and move(lost_url, 'lost')[1]['docstate'] == 'lost'
    assert c('GET', lost_url)[1]['number'] == sent['number'][:-1] + '2'
    reason = c('PATCH', lost_url, {'lost_reason': 'Price'}, headers={b'if-match': c('GET', lost_url)[2][b'etag']})[1]
    assert reason['lost_reason'] == 'Price'
    reopened = move(lost_url, 'draft')[1]
    assert reopened['lost_reason'] is None
    assert move(lost_url, 'sent')[1]['number'] == reopened['number'] == sent['number'][:-1] + '2'
    quote_schema = next(model for model in c('GET', '/api/schema')[1]['models'] if model['name'] == 'quote')
    assert [step['key'] for step in quote_schema['state']['steps'] if step['final']] == ['won', 'void']
    assert quote_schema['actions'][0]['inputs'][0]['name'] == 'extra_days'
    # A sent quote is voided with a remark; it keeps its id and its number.
    sent_quote = c('POST', '/api/quote', {'title': 'Q-4', 'children': {'lines': [{'qty': '2', 'rate': '10'}, {'qty': '1', 'rate': '4'}]}})[1]
    sent_url = f"/api/quote/{sent_quote['id']}"
    sent_number = move(sent_url, 'sent')[1]['number']
    assert sent_number == sent['number'][:-1] + '3'

    def void(body):
        return c('POST', sent_url + '/moves/void', body, headers={b'if-match': c('GET', sent_url)[2][b'etag']})
    assert void({})[1]['fields'] == {'remark': 'Void needs a remark'}
    voided = void({'remark': 'Customer cancelled'})[1]
    assert (voided['docstate'], voided['number']) == ('void', sent_number)
    assert quote_schema['key_fields'] == ['company', 'docstate', 'payable', 'valid_until'] and 'relations' not in quote_schema
    number = next(field for field in quote_schema['fields'] if field['name'] == 'number')
    assert (number['type'], number['read_only'], number['sequence']) == (
        'sequence', True, {'format': 'Q-{year}-{n:04}', 'scope': [], 'assign_on': 'sent', 'date': None})
    # Declared measures: Q-1 is won, Q-3 is sent, Q-2 is a draft and Q-4 is void; Count() has no condition.
    assert [item['name'] for item in quote_schema['measures']] == ['open_total', 'won_total', 'quotes']
    assert c('GET', '/api/quote/measures')[1] == {'measures': {'open_total': '10.50', 'won_total': '135.00', 'quotes': 4}}
    by_stage = c('GET', '/api/quote/aggregate?measures=quotes,total:sum:grand_total&group_by=docstate')[1]
    assert sorted((item['docstate'], item['quotes'], item['total']) for item in by_stage['items']) == [
        ('draft', 1, '0.00'), ('sent', 1, '10.50'), ('void', 1, '25.20'), ('won', 1, '135.00')]
    calculation = quote_schema['calculation']
    assert calculation['plan']['root_resource'] == 'amendment.Quote' and saved['_calculation']['model_schema_hash'] == calculation['model_schema_hash']
    manifest = app.business.build_manifest
    # One @cron calendar and the nightly stock check declared as a module-level Schedule.
    assert len(manifest['apis']) == 1 and len(manifest['schedules']) == 2 and 'amendment_stock_check' in app.business.jobs.tasks
    with app.database.transaction() as tx:
        assert tx.connection.execute("SELECT count(*) FROM evlet_schedules WHERE name<>'evlet_unsaved_purge'").fetchone()[0] == 2
        assert tx.connection.execute('SELECT count(*) FROM evlet_jobs').fetchone()[0] == 0
    install(project, 'acme', trust=True)
    # Two prompts start from the same source revision with one remaining unit: one plan wins.
    action = '/api/salesorder/' + str(order['id']) + '/actions/create_work_orders'
    prompts = [c('POST', action, {}, headers=headers)[1]['_outcome']['prompt'] for _ in range(2)]

    def plan_one(prompt):
        row = prompt['values']['children']['items'][0]
        return c('POST', f"/api/_prompts/{prompt['ticket']}/submit",
                 {'values': {'children': {'items': [{'_key': row['_key'], 'selected': True, 'qty': '1', 'bom': bom}]}}})[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(plan_one, prompts)) == [200, 422]
    assert c('GET', '/api/workorder')[1]['total'] == 2
    app.database.close()


# ---------- flat app declarations ----------

FLAT_DECLARATIONS = {
    'roles.py': "roles = {'pm': 'editor', 'client': 'portal'}\n",
    'models/item.py': (
        'from evlet import Model, Rule, Text, action\n\n\n'
        'class NotesItem(Model):\n'
        "    permissions = {'admin': Rule(('read', 'create', 'update', 'delete')), 'editor': Rule(('read',)),\n"
        "                   'pm': Rule(('read', 'create', 'update')), 'portal': Rule(('read',), read_fields=('title',))}\n"
        '    title = Text(required=True)\n\n'
        "    @action(roles=('pm',))\n"
        '    def close(self):\n'
        '        return None\n'),
    'frontends.py': ('from evlet import ApiScope, Frontend\n'
                     "from .models.item import NotesItem\n\n"
                     "SITE = Frontend('notes_site', kind='static', dist='site', path='/notes-site', title='Notes site', api=('notes.notes_api',))\n"
                     "SCOPE = ApiScope('notes_api', models=(NotesItem,))\n"),
    'reports/notes.py': ('from evlet import Column, Report\n\n\n'
                         'class NotesCount(Report):\n'
                         "    roles = ('admin', 'pm')\n"
                         "    columns = (Column('count', type='integer'),)\n\n"
                         '    def run(self):\n'
                         "        return [{'count': 0}]\n"),
    'site/index.html': '<!doctype html><title>Notes</title>\n',
    'connectors.py': "from evlet import Connector\n\nHOOK = Connector('notes_hook', title='Notes hook')\n",
    'prints.py': ('from evlet import PrintDesign\n'
                  'from evlet.printing import Fields\n'
                  'from .models.item import NotesItem\n\n\n'
                  'class NotePrint(PrintDesign):\n'
                  '    model = NotesItem\n'
                  "    title = 'Note'\n"
                  "    main = (Fields('title'),)\n"),
}


def flat_app_with_declarations(root, **changes):
    path = create_app(root, 'notes')
    for name, text in {**FLAT_DECLARATIONS, **changes}.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    create_instance(root, 'acme')
    install(root, 'acme', app_name='notes', trust=True)
    return path


def test_flat_app_declares_roles_frontends_scopes_connectors_and_prints(bare):
    flat_app_with_declarations(bare)
    app = load_runtime(bare, 'acme', development=True)
    app.initialize()
    try:
        _check_declarations(app)
    finally:
        app.database.close()


def _check_declarations(app):
    from evlet.permissions import Rule as PermissionRule
    business = app.business
    model = business.registry.models['notesitem']
    assert {role: business.policy.roles[role] for role in ('pm', 'client')} == {'pm': 'editor', 'client': 'portal'}
    assert business.policy.rules['pm', model].operations == ('read', 'create', 'update')
    assert business.policy.rules['portal', model] == PermissionRule(('read',), read_fields=('title',))
    # A custom role the model leaves out gets its base role's rule; nothing more.
    assert business.policy.rules['client', model] == business.policy.rules['portal', model]
    assert business.actions[model, 'close'].roles == ('pm',)
    assert business.forms.reports['notes.NotesCount'].roles == ('admin', 'pm')
    # The site's API scope resolved, so it was discovered: the routes refuse a frontend naming an unknown scope.
    assert [(identity, frontend.api) for identity, frontend in app.routes.frontends()] == [('notes.notes_site', ('notes.notes_api',))]
    # The static frontend serves the site folder inside the app, from the build's copy of it.
    status, body, _ = http(app, 'GET', '/notes-site/')
    assert status == 200 and b'<title>Notes</title>' in body
    assert 'notes_hook' in business.connectors.declared
    assert list(business.prints.designs) == ['NotePrint']


def test_flat_app_roles_no_app_declares_stop_the_build(bare):
    # A model, an action or a report that names an undeclared role stops the build and names it.
    def rebuild(name, text, match):
        forget('notes')
        shutil.rmtree(bare / 'apps/notes', ignore_errors=True)
        shutil.rmtree(bare / 'instances/acme', ignore_errors=True)
        with pytest.raises(ValueError, match=match):
            flat_app_with_declarations(bare, **{name: text})
    bad_permission = FLAT_DECLARATIONS['models/item.py'].replace("'pm': Rule", "'pmm': Rule")
    rebuild('models/item.py', bad_permission, r"Unknown permission role 'pmm' in notes.NotesItem: declare it in notes/roles.py")
    ghost_action = FLAT_DECLARATIONS['models/item.py'].replace("@action(roles=('pm',))", "@action(roles=('ghost',))")
    rebuild('models/item.py', ghost_action, 'Action NotesItem.close names roles no app declares: ghost')
    # A report is a desk page: a portal-based role is refused like an undeclared one.
    portal_report = FLAT_DECLARATIONS['reports/notes.py'].replace("('admin', 'pm')", "('admin', 'client')")
    rebuild('reports/notes.py', portal_report, 'Report notes.NotesCount names roles no app declares as desk roles: client')


def test_flat_app_pages_open_inside_the_desk(bare):
    """pages.py declares Page objects; the desk serves /app/_page/<app>.<name>, the schema lists them, the script is served."""
    flat_app_with_declarations(bare, **{
        'pages.py': ("from evlet import Page\n\n"
                     "overview = Page('overview', 'pages/overview.js', icon='layout-dashboard')\n"
                     "board = Page('board', 'pages/overview.js', 'Board', roles=('pm',))\n"),
        'pages/overview.js': 'export default function overview(el, page) { el.textContent = page.key; }\n'})
    app = load_runtime(bare, 'acme', development=True)
    app.initialize()
    try:
        assert list(app.business.pages) == ['notes.overview', 'notes.board']
        assert http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})[0] == 201
        c = client(app)
        pages = c('GET', '/api/schema')[1]['pages']
        assert [(page['key'], page['title'], page['icon']) for page in pages] == [
            ('notes.overview', 'Overview', 'layout-dashboard'), ('notes.board', 'Board', None)]
        status, body, headers = c('GET', pages[0]['url'])
        assert status == 200 and b'page.key' in body and b'javascript' in headers[b'content-type']
        # The desk shell opens a declared page, with or without an item; an undeclared one is not found.
        for path in ('/app/_page/notes.overview', '/app/_page/notes.board/AbC_12-x'):
            assert http(app, 'GET', path)[0] == 200, path
        assert http(app, 'GET', '/app/_page/notes.missing')[0] == 404
        assert http(app, 'GET', '/app/_page/notes.overview/a/b')[0] == 404
    finally:
        app.database.close()


def test_flat_app_page_scripts_must_be_files_in_the_app(bare):
    with pytest.raises(ValueError, match="Page notes.overview: pages/missing.js is not a file in the app"):
        flat_app_with_declarations(bare, **{'pages.py': "from evlet import Page\n\noverview = Page('overview', 'pages/missing.js')\n"})
