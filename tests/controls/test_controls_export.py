"""Export as code: every override becomes Python that, pasted into the app or instance files, gives the same result."""

from dataclasses import replace

import pytest

import evlet
from evlet import ControlsAccess, Decimal, Model, Text, ValidationError
from evlet.auth import User
from evlet.controls_export import Exporter, export, literal
from support import client
from support_controls import DESK, build, models, on_host, overrides, save

PUBLIC = {name: getattr(evlet, name) for name in evlet.__all__}
FOLDER = 'support_controls'
SECTIONS = [{'title': 'Main', 'fields': [{'name': 'title', 'width': 6}, {'name': 'source', 'width': 6}], 'flow': 'columns'},
            {'title': 'More', 'fields': [{'name': 'value', 'width': 6}, {'name': 'customer', 'width': 6}, {'name': 'notes', 'width': 12}],
             'collapsible': True, 'collapsed': 'empty'}]


def exported(call, query=''):
    status, blocks, _ = call('GET', '/api/_controls/overrides/export' + query)
    assert status == 200, blocks
    return {item['file']: item['code'] for item in blocks}


def test_export_compiles_and_loading_it_gives_the_same_effective_values(tmp_path):
    app = build(tmp_path, *models())
    admin = client(app)
    series = [{'id': 'large', 'label': 'Large', 'format': 'LG-{YYYY}-{####}', 'when': 'total >= 1000'},
              {'id': 'default', 'label': 'Invoices', 'format': 'INV-{YYYY}-{####}', 'when': ''}]
    perm = {'ops': ['read', 'update'], 'read': None, 'write': ['title', 'value'], 'scope': None}
    listing = {'columns': ['title', 'value'], 'page_size': 25, 'sort': 'title', 'open_in': 'panel', 'list_tabs': 'source', 'list_tab': 'web'}
    assert admin('POST', '/api/_controls/fields/Lead', {'name': 'lpo', 'type': 'Text', 'label': 'LPO number'})[0] == 201
    status, payload, _ = save(admin, ('perm', 'editor|Lead', perm), ('perm', 'viewer|Customer', {'ops': [], 'read': None, 'write': None, 'scope': None}),
                              ('field', 'Lead.value', {'required': True, 'label': 'Expected value'}),
                              ('field', 'Lead.source', {'options_add': ['exhibition'], 'default': 'web'}),
                              ('field', 'Lead.x_lpo', {'help_text': 'From the purchase order', 'tooltip': 'Ask the customer if it is missing'}),
                              ('layout', 'Lead', SECTIONS), ('list', 'Lead', listing), ('naming', 'Invoice', series),
                              ('setting', 'security.controls_ips', ['127.0.0.0/8']), ('setting', 'security.lockout', 4))
    assert status == 200, payload
    files = exported(admin)
    assert sorted(files) == ['instances/<name>/config.py', 'instances/<name>/routes.py', f'{FOLDER}.py', f'{FOLDER}/permissions.py']
    for file, code in files.items():
        compile(code, file, 'exec')

    Customer, Lead, Invoice, _ = (app.registry.models[name] for name in ('customer', 'lead', 'invoice', 'order'))
    names = {**PUBLIC, 'Customer': Customer, 'Lead': Lead, 'Invoice': Invoice}
    rules = {}
    exec(files[f'{FOLDER}/permissions.py'], names | {'rules': None}, rules)
    controls = app.business.controls
    assert controls.value(Lead, rules['rules'][('editor', Lead)]) == perm
    assert controls.value(Customer, rules['rules'][('viewer', Customer)])['ops'] == []

    fields = {}
    # Apps can't declare x_ names: the code says to rename the field while moving it.
    exec(files[f'{FOLDER}.py'].replace('x_lpo', 'lpo'), names, fields)
    lead, invoice = vars(fields['Lead']), fields['Invoice']
    assert (lead['value'].label, lead['value'].required, lead['value'].scale) == ('Expected value', True, 2)
    assert lead['source'].choices == ('web', 'walk_in', 'referral', 'exhibition') and lead['source'].default == 'web'
    assert (type(lead['lpo']).__name__, lead['lpo'].label, lead['lpo'].help_text) == ('Text', 'LPO number', 'From the purchase order')
    assert lead['lpo'].tooltip == 'Ask the customer if it is missing'
    assert list(invoice.Meta.naming.series) == series and invoice.Meta.naming.date_field == 'posting_date'
    # A section that can't collapse keeps the default collapsed, which does not apply to it.
    meta = lead['Meta']
    assert [(item.title, item.fields, item.collapsible, item.collapsed, item.flow) for item in meta.layout] == [
        ('Main', ('title', 'source'), False, True, 'columns'), ('More', ('value', 'customer', 'notes'), True, 'empty', 'rows')]
    assert (meta.list_fields, meta.open_in, meta.list_tabs, meta.list_tab) == (('title', 'value'), 'panel', 'source', 'web')
    assert not hasattr(meta, 'tabs') and not hasattr(meta, 'default_tab')

    routes = {}
    exec(files['instances/<name>/routes.py'], names, routes)
    assert routes['controls'].allow_ips == ('127.0.0.0/8',)
    assert 'security = Security(lockout=4)' in files['instances/<name>/config.py']

    assert exported(admin, '?kind=list&key=Lead') == {f'{FOLDER}.py': (
        "class Lead(Model):\n    class Meta:\n        list_fields = ('title', 'value')\n        open_in = 'panel'\n"
        "        list_tabs = 'source'\n        list_tab = 'web'\n"
        "        # Page size 25 and sort 'title' have no Meta option; they stay instance overrides.\n")}
    custom = next(item for item in overrides(admin).values() if item['kind'] == 'custom')
    assert custom['key'] == 'Lead' and custom['value'][0]['name'] == 'x_lpo' and custom['changed_by'] == 'admin'
    assert admin('GET', '/api/_controls/overrides/export?kind=perm')[0] == 200
    assert admin('GET', '/api/_controls/overrides/export?other=1')[0] == 422
    app.database.close()


def test_exported_layout_and_list_pasted_into_the_model_give_the_same_screens(tmp_path):
    app = build(tmp_path, *models())
    admin = client(app)
    listing = {'columns': ['title', 'source', 'value'], 'page_size': 25, 'sort': 'title', 'open_in': 'panel', 'list_tabs': 'source', 'list_tab': 'referral'}
    assert save(admin, ('layout', 'Lead', SECTIONS), ('list', 'Lead', listing))[0] == 200
    keys = ('layout', 'list_fields', 'open_in', 'list_tabs')

    def lead(call):
        entry = next(entry for entry in call('GET', '/api/schema')[1]['models'] if entry['name'] == 'lead')
        return {key: entry.get(key) for key in keys}
    overridden = lead(admin)
    code = admin('GET', '/api/_controls/overrides/export?kind=layout&key=Lead')[1][0]['code']
    code += admin('GET', '/api/_controls/overrides/export?kind=list&key=Lead')[1][0]['code'].split('class Meta:\n', 1)[1]
    assert '# Page size 25 and sort' in code
    pasted = {}
    exec(code, dict(PUBLIC), pasted)
    fresh = build(tmp_path, *models(lead_meta=pasted['Lead'].Meta), name='pasted.sqlite3')
    # The fresh app has no layout or list overrides: the pasted Meta alone shapes its screens.
    assert not [item for item in overrides(client(fresh)).values() if item['kind'] in ('layout', 'list') and item['value'] is not None]
    # Widths have no Meta form; these are the defaults the browser derives (LongText is full width).
    assert [group.pop('wide') for group in overridden['layout']] == [[], ['notes']]
    assert lead(client(fresh)) == overridden
    assert overridden['list_tabs']['default'] == 'referral' and [group['label'] for group in overridden['layout']] == ['Main', 'More']
    app.database.close()
    fresh.database.close()


class Gadget(Model):
    caption = Text(default=lambda: 'x', validator=lambda value: None)
    weight = Decimal(scale=2)


def test_export_writes_callables_as_set_in_code_and_names_the_real_file(tmp_path):
    app = build(tmp_path, Gadget)
    admin = client(app)
    assert save(admin, ('field', 'Gadget.caption', {'label': 'Title'}))[0] == 200
    parts = Gadget.__module__.split('.')
    code = exported(admin)['/'.join(parts) + '.py']
    compile(code, 'models.py', 'exec')
    assert "caption = Text(default=..., validator=..., label='Title')  # ... is set in code in models.py: copy it from there" in code
    # A calculated field's expression has no Python form here either.
    assert literal(object()) == '...' and literal((len, lambda: 1)) == '(..., ...)'
    controls = app.business.controls
    exporter = Exporter(controls)
    for layout, module, init, expected in (('flat', 'notes.models.item', False, 'apps/notes/models/item.py'),
                                           ('legacy', 'notes.models', True, 'apps/notes/notes/models/__init__.py')):
        controls.apps = [{'id': 'notes', 'layout': layout}]
        controls.app_of['Gadget'] = 'notes'
        assert exporter.models_file(Gadget, module, init) == expected
    assert exporter.folder(Gadget) == f'apps/notes/{parts[0]}'
    app.database.close()


def test_every_setting_exports_under_its_own_prefix_and_round_trips(secured):
    admin = client(secured)
    secured.business.jobs.schedule('nightly', 'project_progress', {'project_id': 404}, every=3600)
    values = {'security.password_min': 20, 'security.session_hours': 4, 'security.lockout': 4, 'security.two_step': True,
              'security.two_step_roles': ['editor'], 'security.controls_two_step': False, 'security.controls_ips': ['127.0.0.0/8'],
              'mcp.enabled': False, 'mcp.allow_writes': True, 'mcp.rate': 30, 'mcp.disabled_tools': ['delete_record'],
              'mcp.hidden_models': ['Customer'], 'mail.personal': True, 'schedule.nightly.active': False}
    status, payload, _ = save(admin, *(('setting', key, value) for key, value in values.items()))
    assert status == 200, payload
    files = exported(admin)
    config, routes = files['instances/<name>/config.py'], files['instances/<name>/routes.py']
    assert 'security = Security(session_hours=4, lockout=4, password_min=20, two_step=True)' in config and 'Security() is not read' not in config
    assert 'password_min applies to admins as well' in config and 'Two-step roles are not read from config.py yet' in config
    names, found = {'Security': lambda **options: options, 'ControlsAccess': lambda **options: options}, {}
    exec(config, names, found)
    exec(routes, names, found)
    back = {f'security.{key}': value for key, value in found['security'].items()} | {'security.two_step_roles': list(found['two_step_roles'])}
    back |= {'security.controls_two_step': found['controls_two_step']}
    back |= found['assistants'] | found['mail'] | {'security.controls_ips': list(found['controls']['allow_ips'])}
    assert files['hooks.py'] == '# nightly is paused on this instance. Remove its Schedule here to stop it everywhere.\n'
    assert back | {'schedule.nightly.active': False} == values
    # Nothing loses its prefix: a Security() argument is never an assistant or mail setting.
    assert set(found['security']) == {'password_min', 'session_hours', 'lockout', 'two_step'}
    assert config.count("'mail.personal': True") == 1


def test_export_writes_the_own_customer_preset_with_the_public_function(hosts):
    from examples.playground.models import Customer, Project
    admin = on_host(hosts, 'admin', DESK)
    value = {'ops': ['read'], 'read': None, 'write': None, 'scope': 'own_customer'}
    assert save(admin, ('perm', 'editor|Project', value), ('perm', 'editor|Customer', value))[0] == 200
    code = next(code for file, code in exported(admin).items() if file.endswith('permissions.py'))
    assert "('editor', Project): Rule(operations=('read',), read_fields=None, write_fields=None, scope=own_customer())," in code
    assert "('editor', Customer): Rule(operations=('read',), read_fields=None, write_fields=None, scope=own_customer(field='id'))," in code
    loaded = {}
    exec(code, {**PUBLIC, 'Customer': Customer, 'Project': Project}, loaded)
    # The exported scopes are the ones Controls applies, over the user's links.
    user = User(5, 'rep', 'editor', links=(('customer', 7),))
    for model in (Project, Customer):
        assert loaded['rules'][('editor', model)].scope(user) == hosts.business.controls.compile_scope('own_customer', model)(user) != {}
    assert evlet.own_customer()(user) == {'customer__in': [7]}


NETWORK = '?kind=setting&key=security.controls_ips'
ADDRESSES = ('127.0.0.1', '127.2.3.4', '10.0.0.1', '192.168.1.1', '::1', '2001:db8::1', '2001:db8:1::1', '2001:db9::1', '::ffff:127.0.0.1')


def save_networks(admin, values, address='127.0.0.1'):
    status, result, _ = save(admin, ('setting', 'security.controls_ips', values), client=address)
    assert status == 200, result


@pytest.mark.parametrize('file, saved, address, expected', [
    (('127.0.0.1/32',), ['127.0.0.0/8'], '127.0.0.1', ('127.0.0.1/32',)),
    (('127.0.0.0/8',), ['127.0.0.1'], '127.0.0.1', ('127.0.0.1/32',)),
    (('127.0.0.0/8', '10.0.0.0/8'), ['127.0.0.0/16', '192.168.0.0/16'], '127.0.0.1', ('127.0.0.0/16',)),
    (('127.0.0.0/8', '2001:db8::/32'), ['127.0.0.1/32', '2001:db8:1::/48'], '127.0.0.1', ('127.0.0.1/32', '2001:db8:1::/48')),
    (('2001:db8::/32',), ['2001:db8:1::/48'], '2001:db8:1::1', ('2001:db8:1::/48',)),
    ((), ['127.0.0.0/8', '2001:db8::/32'], '127.0.0.1', ('127.0.0.0/8', '2001:db8::/32')),
    (('127.0.0.0/8', '2001:db8::/32'), [], '127.0.0.1', ('127.0.0.0/8', '2001:db8::/32')),
    ((), [], '127.0.0.1', ()),
    (('127.0.0.0/8',), ['127.0.0.0/9', '127.128.0.0/9', '127.0.0.1/32'], '127.0.0.1', ('127.0.0.0/8',)),
])
def test_network_export_keeps_access_the_same_after_deploy_and_reset(secured, tmp_path, file, saved, address, expected):
    secured.business.secret_key = tmp_path / 'secret.key'
    admin = client(secured)
    save_networks(admin, saved)
    controls = secured.business.controls
    controls.routes = routes = replace(controls.routes, controls=ControlsAccess(allow_ips=file, require_two_step=True))
    before = [admin('GET', '/api/_controls/state', client=value)[0] for value in ADDRESSES]
    blocks = admin('GET', '/api/_controls/overrides/export' + NETWORK, client=address)[1]
    if saved:
        namespace = {'ControlsAccess': ControlsAccess}
        exec(blocks[0]['code'], namespace)
        effective = namespace['controls']
    else:
        # An empty override equals the file default and is removed, so there is no code to migrate.
        assert blocks == []
        effective = routes.controls
    assert effective.allow_ips == expected and effective.require_two_step is True
    controls.routes = replace(routes, controls=effective)
    save_networks(admin, None, address)
    assert [admin('GET', '/api/_controls/state', client=value)[0] for value in ADDRESSES] == before
    assert admin('GET', '/api/_controls/state', client=address, headers={b'host': b'portal.localhost:8000'})[0] == 404
    assert controls.routes.primary == routes.primary and controls.routes._subs == routes._subs
    assert next(item['value'] for item in controls.overrides()['items'] if item['key'] == 'security.controls_ips') is None


@pytest.mark.parametrize('file, saved', [
    (('127.0.0.0/8',), ['10.0.0.0/8']), (('2001:db8::/32',), ['2001:db9::/32']), (('127.0.0.0/8',), ['::1/128']),
])
def test_disjoint_networks_refuse_export_instead_of_becoming_unrestricted(secured, file, saved):
    admin = client(secured)
    save_networks(admin, saved)
    controls = secured.business.controls
    controls.routes = replace(controls.routes, controls=ControlsAccess(allow_ips=file))
    # There is no permitted client address; the exporter must refuse to write code that would allow every address.
    assert all(admin('GET', '/api/_controls/state', client=value)[0] == 404 for value in ADDRESSES)
    with pytest.raises(ValidationError, match='do not overlap'):
        export(controls, {'kind': 'setting', 'key': 'security.controls_ips'})
    assert controls.settings['security.controls_ips'] == saved and controls.routes.controls.allow_ips == file


def test_network_export_keeps_the_two_step_requirement_for_existing_sessions(secured, tmp_path):
    auth = secured.business.auth
    auth.security = replace(auth.security, admin_two_step=False)
    unverified = client(secured)
    secured.business.secret_key = tmp_path / 'secret.key'
    auth.security = replace(auth.security, admin_two_step=True)
    admin = client(secured)
    auth.security = replace(auth.security, admin_two_step=False)
    save_networks(admin, ['127.0.0.0/8'])
    controls = secured.business.controls
    controls.routes = replace(controls.routes, controls=ControlsAccess(allow_ips=('127.0.0.1/32',), require_two_step=True))
    before = unverified('GET', '/api/_controls/state')[:2]
    assert before[0] == 403
    namespace = {'ControlsAccess': ControlsAccess}
    exec(admin('GET', '/api/_controls/overrides/export' + NETWORK)[1][0]['code'], namespace)
    controls.routes = replace(controls.routes, controls=namespace['controls'])
    save_networks(admin, None)
    assert unverified('GET', '/api/_controls/state')[:2] == before
