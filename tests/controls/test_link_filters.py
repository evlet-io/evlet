"""Link filters: Refs to the form, groups of alternatives, Refs through Links and Tables, and target operators."""

import json
from urllib.parse import quote

import pytest

from evlet import Boolean, Child, Link, Model, Ref, Registry, Rule, Select, State, Table, Text
from support import client
from support_controls import add_user, start

ALL = ('read', 'create', 'update', 'delete')


def etag(call, url):
    return {b'if-match': call('GET', url)[2][b'etag']}


def patch(call, url, body):
    return call('PATCH', url, body, headers=etag(call, url))


def offered(call, model, link, values=None):
    query = f'link={link}' + (f'&values={quote(json.dumps(values))}' if values is not None else '')
    status, body, _ = call('GET', f'/api/{model}/search?{query}')
    assert status == 200, body
    return sorted(item['title'] for item in body['items'])


# ---------- Refs to other fields of the same form ----------

class Company(Model):
    # Editors see one company only; viewers read companies but not their titles.
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read',), scope=lambda user: {'title': 'Harbor Trading'}),
                   'viewer': Rule(('read',), read_fields=('code',))}
    title = Text(required=True)
    code = Text(default='')


class Branch(Model):
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read',)), 'viewer': Rule(('read',))}
    title = Text(required=True)
    company = Link(Company, required=True)
    open = Boolean(default=True)


class Floor(Model):
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read',)), 'viewer': Rule(('read',))}
    title = Text(required=True)
    branch = Link(Branch, required=True)


class Visit(Model):
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read', 'create', 'update'))}
    title = Text(default='Visit')
    company = Link(Company)
    branch = Link(Branch, filters={'company': Ref('company')})
    floor = Link(Floor, filters={'branch': Ref('branch')})
    # Two filters: the message stays general.
    open_branch = Link(Branch, label='Open branch', filters={'company': Ref('company'), 'open': True})

    class Stop(Child):
        permissions = {'admin': Rule(ALL), 'editor': Rule(ALL), 'viewer': Rule(ALL)}
        branch = Link(Branch, filters={'company': Ref('parent.company')})

    stops = Table(Stop)


@pytest.fixture(scope='module')
def visits(tmp_path_factory):
    """Companies, branches and floors; tests only add visits, which no test counts."""
    app = start(tmp_path_factory.mktemp('visits'), Company, Branch, Floor, Visit)
    add_user(app, 'editor', 'editor')
    add_user(app, 'viewer', 'viewer')
    admin = client(app)
    ids = {title: admin('POST', '/api/company', {'title': title})[1]['id'] for title in ('Harbor Trading', 'Summit Services')}
    for title, company, is_open in (('Port office', 'Harbor Trading', True), ('Hill office', 'Summit Services', True),
                                    ('Old office', 'Harbor Trading', False)):
        ids[title] = admin('POST', '/api/branch', {'title': title, 'company': ids[company], 'open': is_open})[1]['id']
    for title, branch in (('Port floor 1', 'Port office'), ('Hill floor 1', 'Hill office')):
        ids[title] = admin('POST', '/api/floor', {'title': title, 'branch': ids[branch]})[1]['id']
    yield app, admin, ids
    app.database.close()


def test_the_message_names_both_records_and_fitting_values_save(visits):
    _, admin, ids = visits
    status, body, _ = admin('POST', '/api/visit', {'company': ids['Summit Services'], 'branch': ids['Port office']})
    assert status == 422 and body['fields'] == {'branch': 'Port office is not in Summit Services.'}
    # A chain names each link with its own parent.
    status, body, _ = admin('POST', '/api/visit', {'company': ids['Harbor Trading'], 'branch': ids['Port office'], 'floor': ids['Hill floor 1']})
    assert status == 422 and body['fields'] == {'floor': 'Hill floor 1 is not in Port office.'}
    assert admin('POST', '/api/visit', {'company': ids['Harbor Trading'], 'branch': ids['Port office'], 'floor': ids['Port floor 1']})[0] == 201
    # An empty referenced field asks for it first.
    assert admin('POST', '/api/visit', {'branch': ids['Port office']})[1]['fields'] == {'branch': 'Choose Company first.'}
    # Several filters give the general message.
    status, body, _ = admin('POST', '/api/visit', {'company': ids['Harbor Trading'], 'open_branch': ids['Old office']})
    assert status == 422 and body['fields'] == {'open_branch': "This Open branch doesn't fit the other values on this form."}
    assert admin('POST', '/api/visit', {'company': ids['Harbor Trading'], 'open_branch': ids['Port office']})[0] == 201


def test_child_rows_read_the_parent_and_the_draft_preview_says_the_same(visits):
    _, admin, ids = visits
    status, body, _ = admin('POST', '/api/visit', {'company': ids['Harbor Trading'], 'children': {'stops': [{'branch': ids['Hill office']}]}})
    assert status == 422 and list(body['fields'].values()) == ['Hill office is not in Harbor Trading.']
    status, body, _ = admin('POST', '/api/_draft/visit', {'values': {'company': ids['Summit Services'], 'branch': ids['Port office']}})
    assert status == 200 and body['errors'] == {'branch': 'Port office is not in Summit Services.'}


def test_titles_the_role_cannot_read_are_never_shown(visits):
    app, _, ids = visits
    # Viewers read companies but not their titles.
    status, body, _ = client(app, 'viewer')('POST', '/api/visit', {'company': ids['Summit Services'], 'branch': ids['Port office']})
    assert status == 422 and body['fields'] == {'branch': "This Branch doesn't fit the other values on this form."}
    # Editors cannot read Summit Services at all: the company is refused and its title stays private.
    status, body, _ = client(app, 'editor')('POST', '/api/visit', {'company': ids['Summit Services'], 'branch': ids['Port office']})
    assert status in (403, 404, 422) and 'Summit' not in str(body)


# ---------- groups of alternatives, Refs to a Table column and through a Link ----------

class Unit(Model):
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read',)), 'viewer': Rule(('read',))}
    title = Text(required=True)


class Item(Model):
    # The editor reads one item only; the viewer reads items but neither their base unit nor their packs.
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read',), scope=lambda user: {'title': 'Flour'}),
                   'viewer': Rule(('read',), read_fields=('title',))}
    title = Text(required=True)
    unit = Link(Unit)

    class Pack(Child):
        permissions = {'admin': Rule(ALL), 'editor': Rule(('read',))}
        unit = Link(Unit)
        title = Text(default='')

    packs = Table(Pack)
    # The base unit or one of the item's pack units, unsaved rows included.
    sale_unit = Link(Unit, filters=[{'id': Ref('unit')}, {'id__in': Ref('packs.unit')}])


class Order(Model):
    permissions = {'admin': Rule(ALL), 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read', 'create', 'update'))}
    title = Text(default='Order')

    class Line(Child):
        permissions = {'admin': Rule(ALL), 'editor': Rule(ALL), 'viewer': Rule(ALL)}
        item = Link(Item)
        # The line's item's base unit or one of its pack units.
        unit = Link(Unit, filters=[{'id': Ref('item.unit')}, {'id__in': Ref('item.packs.unit')}])

    lines = Table(Line)


@pytest.fixture(scope='module')
def units(tmp_path_factory):
    """Units and two items (Flour in kg or bags, Milk in litres or boxes); tests only add records no test counts."""
    app = start(tmp_path_factory.mktemp('units'), Unit, Item, Order)
    add_user(app, 'editor', 'editor')
    add_user(app, 'viewer', 'viewer')
    admin = client(app)
    unit = {title: admin('POST', '/api/unit', {'title': title})[1]['id'] for title in ('kg', 'bag', 'box', 'litre')}
    items = {}
    for title, base, packs in (('Flour', 'kg', ('bag',)), ('Milk', 'litre', ('box',))):
        status, body, _ = admin('POST', '/api/item', {'title': title, 'unit': unit[base], 'children': {'packs': [{'unit': unit[pack]} for pack in packs]}})
        assert status == 201, body
        items[title] = body['id']
    yield app, admin, unit, items
    app.database.close()


def test_the_item_picker_offers_its_base_and_pack_units_unsaved_rows_included(units):
    _, admin, unit, _ = units
    assert offered(admin, 'unit', 'item.sale_unit', {'unit': unit['kg']}) == ['kg']
    assert offered(admin, 'unit', 'item.sale_unit', {'unit': unit['kg'], 'packs.unit': [unit['bag'], unit['box']]}) == ['bag', 'box', 'kg']
    assert offered(admin, 'unit', 'item.sale_unit', {'packs.unit': [unit['bag']]}) == ['bag']
    assert offered(admin, 'unit', 'item.sale_unit', {}) == []
    # A Table column takes a list; one value is refused.
    status, body, _ = admin('GET', f"/api/unit/search?link=item.sale_unit&values={quote(json.dumps({'packs.unit': unit['bag']}))}")
    assert status == 422 and 'values' in body['fields'], body


def test_an_item_save_refuses_a_unit_that_is_not_its_own(units):
    _, admin, unit, items = units
    status, body, _ = admin('POST', '/api/item', {'title': 'Rice', 'unit': unit['kg'], 'sale_unit': unit['box']})
    assert status == 422 and 'sale_unit' in body['fields'], body
    # The pack is in the same save: its unit counts.
    status, body, _ = admin('POST', '/api/item', {'title': 'Rice', 'unit': unit['kg'], 'sale_unit': unit['box'],
                                                 'children': {'packs': [{'unit': unit['box']}]}})
    assert status == 201, body
    assert patch(admin, f"/api/item/{items['Flour']}", {'sale_unit': unit['bag']})[0] == 200
    status, body, _ = patch(admin, f"/api/item/{items['Flour']}", {'sale_unit': unit['litre']})
    assert status == 422 and 'sale_unit' in body['fields'], body


def test_the_line_picker_and_save_read_the_items_units_through_the_link(units):
    _, admin, unit, items = units
    assert offered(admin, 'unit', 'order_lines.unit', {'item': items['Flour']}) == ['bag', 'kg']
    assert offered(admin, 'unit', 'order_lines.unit', {'item': items['Milk']}) == ['box', 'litre']
    assert offered(admin, 'unit', 'order_lines.unit', {}) == []
    # Only the Link's value is a form value: the rest is read on the server.
    status, body, _ = admin('GET', f"/api/unit/search?link=order_lines.unit&values={quote(json.dumps({'item.unit': unit['kg']}))}")
    assert status == 422 and 'values' in body['fields'], body
    line = lambda item, name: {'children': {'lines': [{'item': items[item], 'unit': unit[name]}]}}  # noqa: E731
    for item, name in (('Flour', 'kg'), ('Flour', 'bag'), ('Milk', 'box')):
        assert admin('POST', '/api/order', line(item, name))[0] == 201
    assert admin('POST', '/api/order', line('Flour', 'box'))[0] == 422
    created = admin('POST', '/api/order', line('Milk', 'litre'))[1]
    assert patch(admin, f"/api/order/{created['id']}", line('Milk', 'kg'))[0] == 422


def test_a_ref_through_a_link_reads_only_what_the_person_may_read(units):
    app, _, unit, items = units
    editor, viewer = client(app, 'editor'), client(app, 'viewer')
    # The editor reads Flour, not Milk: Milk's units are never offered.
    assert offered(editor, 'unit', 'order_lines.unit', {'item': items['Flour']}) == ['bag', 'kg']
    assert offered(editor, 'unit', 'order_lines.unit', {'item': items['Milk']}) == []
    assert editor('POST', '/api/order', {'children': {'lines': [{'item': items['Flour'], 'unit': unit['bag']}]}})[0] == 201
    # The viewer reads the item's title only: neither its base unit nor its packs reach the picker or the save.
    assert offered(viewer, 'unit', 'order_lines.unit', {'item': items['Flour']}) == []
    assert viewer('POST', '/api/order', {'children': {'lines': [{'item': items['Flour'], 'unit': unit['kg']}]}})[0] == 422


def test_the_schema_sends_the_groups_as_declared(units):
    _, admin, _, _ = units
    models = {model['name']: model for model in admin('GET', '/api/schema')[1]['models']}
    ref = lambda path: {'$expr': 'ref', 'args': [path]}  # noqa: E731
    assert models['item']['behavior']['sale_unit']['filters'] == [{'id': ref('unit')}, {'id__in': ref('packs.unit')}]
    assert models['order_lines']['behavior']['unit']['filters'] == [{'id': ref('item.unit')}, {'id__in': ref('item.packs.unit')}]


# ---------- operators on the target's own fields ----------

class Location(Model):
    permissions = {'admin': Rule(ALL)}
    title = Text(required=True)
    kind = Select(('store', 'shop', 'transit'), default='store')
    zone = Text(default='')


class Transfer(Model):
    permissions = {'admin': Rule(ALL)}
    title = Text(default='Transfer')
    zone = Text(default='')
    # Never a transit location; and, from the form, one in the transfer's zone.
    origin = Link(Location, filters={'kind__ne': 'transit'})
    target = Link(Location, filters={'kind__in': ['store', 'shop'], 'zone': Ref('zone')})
    docstate = State(State.Step('draft'), State.Step('sent'), rules=(State.Move('draft', 'sent', 'Send', key='send'),))


@pytest.fixture
def transfers(tmp_path):
    app = start(tmp_path, Location, Transfer)
    admin = client(app)
    ids = {title: admin('POST', '/api/location', {'title': title, 'kind': kind, 'zone': 'north'})[1]['id']
           for title, kind in (('Main store', 'store'), ('Corner shop', 'shop'), ('Truck 4', 'transit'))}
    yield admin, ids
    app.database.close()


def test_the_picker_and_every_save_leave_out_records_the_filter_refuses(transfers):
    admin, ids = transfers
    assert offered(admin, 'location', 'transfer.origin') == ['Corner shop', 'Main store']
    assert offered(admin, 'location', 'transfer.target', {'zone': 'north'}) == ['Corner shop', 'Main store']
    for body, field in (({'origin': ids['Truck 4']}, 'origin'), ({'zone': 'north', 'target': ids['Truck 4']}, 'target')):
        status, payload, _ = admin('POST', '/api/transfer', body)
        assert status == 422 and field in payload['fields'], payload
    status, created, _ = admin('POST', '/api/transfer', {'zone': 'north', 'origin': ids['Main store'], 'target': ids['Corner shop']})
    assert status == 201, created
    status, payload, _ = patch(admin, f"/api/transfer/{created['id']}", {'origin': ids['Truck 4']})
    assert status == 422 and 'origin' in payload['fields'], payload


def test_a_move_checks_the_filter_again(transfers):
    admin, ids = transfers
    url = f"/api/transfer/{admin('POST', '/api/transfer', {'origin': ids['Main store']})[1]['id']}"
    # The location became a transit one after it was chosen: the next move is refused, as a save would be.
    assert patch(admin, f"/api/location/{ids['Main store']}", {'kind': 'transit'})[0] == 200
    status, body, _ = admin('POST', f'{url}/moves/send', {}, headers=etag(admin, url))
    assert status == 422 and 'origin' in body['fields'], body


def test_wrong_link_filters_fail_when_the_registry_is_built():
    class Plain(Model):
        unit = Link(Unit)
        packs = Table(Item.Pack)
        bad = Link(Unit, filters=[{'id': Ref('packs.unit')}])
    with pytest.raises(ValueError, match='compare it with id__in'):
        Registry(Unit, Item, Plain)

    class Through(Model):
        item = Link(Item)
        bad = Link(Unit, filters={'id': Ref('item.colour')})
    with pytest.raises(ValueError, match='has no stored field colour'):
        Registry(Unit, Item, Through)
    with pytest.raises(ValueError, match='list of non-empty dicts'):
        Link(Unit, filters=[{}])

    class Near(Model):
        place = Link(Location, filters={'kind__near': 'x'})
    with pytest.raises(ValueError):
        Registry(Location, Near)

    class Missing(Model):
        place = Link(Location, filters={'colour__ne': 'red'})
    with pytest.raises(ValueError, match='Link filters must name stored target fields'):
        Registry(Location, Missing)
