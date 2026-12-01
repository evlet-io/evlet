"""Images: Image fields and images in rich text, stored as private attachments the record refers to by id."""

import base64
import time

import pytest

from evlet import (AddField, Activity, Database, Image, Migration, Model, Policy, Registry, RichText, Rule, State, Text,
                   ValidationError)
from evlet.images import HOLD_SECONDS, PURGE_TASK, embed, for_email, image_type, purge
from evlet.identity import RecordId
from evlet.jobs import JobQueue
from evlet.richtext import sanitise
from support import PASSWORD, client, http
from support_records import build, etag, patch

PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01' + b'\x00' * 24
JPEG = b'\xff\xd8\xff\xe0\x00\x04\x00\x00\xff\xc0\x00\x11\x08\x00\x01\x00\x01' + b'\x00' * 30
GIF = b'GIF89a\x01\x00\x01\x00' + b'\x00' * 16
WEBP = b'RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00\x00\x00\x00\x9d\x01\x2a\x01\x00\x01\x00' + b'\x00' * 10
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>'
EVERY = ('read', 'create', 'update', 'delete')


class Item(Model):
    class Meta:
        image = 'photo'
        activity = Activity()
    label = Text(required=True)
    photo = Image(label='Photo')
    logo = Image()


class Card(Model):
    """A State document with an image."""
    class Meta:
        image = 'photo'
    permissions = {'admin': Rule(EVERY)}
    label = Text(default='')
    photo = Image()
    docstate = State(State.Step('draft'), State.Step('issued', lock=True),
                     rules=(State.Move('draft', 'issued', 'Issue', key='issued'),))


class Memo(Model):
    """A document with rich text: its images are linked on save like a plain model's."""
    class Meta:
        activity = Activity()
    permissions = {'admin': Rule(EVERY)}
    label = Text(default='')
    body = RichText()


class Note(Model):
    title = Text(required=True)
    body = RichText()


class Plain(Model):
    label = Text(default='')


MODELS = (Item, Card, Memo, Note, Plain)


def policy(registry):
    return Policy(registry, roles={'clerk': 'editor', 'guest': 'editor'}, rules={
        ('editor', Item): Rule(EVERY), ('editor', Plain): Rule(EVERY), ('editor', Note): Rule(EVERY), ('viewer', Note): Rule(()),
        # Reads every field but may change only the label: no image uploads.
        ('clerk', Item): Rule(('read', 'create', 'update'), write_fields=('label',)),
        # Never sees the photo, so never loads it; may change the logo.
        ('guest', Item): Rule(('read', 'update'), read_fields=('label', 'logo'), write_fields=('logo',)),
    })


@pytest.fixture
def app(serve):
    return serve(*MODELS, users=('editor', 'viewer', 'clerk', 'guest'), policy=policy)


def upload(content=PNG, name='photo.png'):
    return {'name': name, 'content': base64.b64encode(content).decode(), 'purpose': 'image'}


def figure(image_id, alt='A photo'):
    return f'<figure class="rt-md"><img data-attachment="{image_id}" alt="{alt}"></figure>'


def images(app):
    with app.database.transaction() as tx:
        return [dict(row) for row in tx.connection.execute(
            "SELECT id, model, record_id, owner, purpose FROM evlet_attachments WHERE purpose='image' ORDER BY id")]


def held(call, content=PNG, model='item'):
    status, added, _ = call('POST', f'/api/{model}/_images', upload(content))
    assert status == 201 and added['held'] is True, added
    return added['id']


def new_item(call, **values):
    status, record, _ = call('POST', '/api/item', {'label': 'Shelf', **values})
    assert status == 201, record
    return record, f"/api/item/{record['id']}"


def note(call, body='<p>Hello</p>'):
    status, created, _ = call('POST', '/api/note', {'title': 'N', 'body': body})
    assert status == 201, created
    return created, f"/api/note/{created['id']}"


def content(reply):
    return bytes(reply.content if hasattr(reply, 'content') else reply)


# Declarations and types

def test_image_field_declarations():
    field = Image()
    assert field.kind == 'image' and field.copy is False and field.metadata()['type'] == 'image'
    for options in ({'copy': True}, {'index': True}, {'unique': True}, {'default': 1}):
        with pytest.raises(ValueError):
            Image(**options)
    assert field.validate('12') == 12 and field.validate(12) == 12 and field.serialize(12) == '12'
    for bad in ('x', '0', 0, -1, True, 1.5, 2**63):
        with pytest.raises(ValueError):
            field.validate(bad)
    with pytest.raises(ValueError, match=r'Meta.image: name an Image field of Bad, not .name.; it declares none'):
        type('Bad', (Model,), {'name': Text(), 'Meta': type('Meta', (), {'image': 'name'})})
    with pytest.raises(ValueError, match=r'it has photo'):
        type('Bad', (Model,), {'name': Text(), 'photo': Image(), 'Meta': type('Meta', (), {'image': 'logo'})})
    assert Item.__image__ == 'photo' and Plain.__image__ is None


def test_types_are_sniffed_and_svg_is_refused():
    assert image_type(PNG) == 'image/png' and image_type(JPEG) == 'image/jpeg'
    assert image_type(GIF) == 'image/gif' and image_type(WEBP) == 'image/webp'
    assert image_type(SVG) is None and image_type(b'<?xml version="1.0"?><svg/>') is None and image_type(b'') is None


def test_the_sanitiser_keeps_only_attachment_references():
    stored, text = sanitise('<p>a</p><img src="https://evil.example/x.png" data-attachment="5" alt="x" onerror="alert(1)">'
                            '<img src="data:image/svg+xml,<svg onload=alert(1)>"><figure class="rt-full huge"><img data-attachment="6"></figure>')
    assert stored == ('<p>a</p><figure class="rt-md"><img data-attachment="5" alt="x"></figure>'
                      '<figure class="rt-full"><img data-attachment="6" alt=""></figure>')
    assert 'src' not in stored and text == 'a\nx'


def test_image_settings_are_bounded():
    from evlet.controls import IMAGE_LIMITS, strictest
    assert IMAGE_LIMITS['files.image_max_kb'] == (64, 8192)
    assert strictest('files.image_max_kb', 99999, ()) == 8192
    assert strictest('files.images_per_record', 'x', ()) == 50


def test_the_schema_has_the_image_type_and_the_model_image(app):
    schema = client(app, 'editor')('GET', '/api/schema')[1]
    item = next(model for model in schema['models'] if model['name'] == 'item')
    photo = next(field for field in item['fields'] if field['name'] == 'photo')
    assert photo['type'] == 'image' and photo['operators'] == ['isnull'] and item['image'] == 'photo'
    assert 'image' not in next(model for model in schema['models'] if model['name'] == 'plain')
    # A role that cannot read the photo gets neither the field nor the model's image key.
    guest = next(model for model in client(app, 'guest')('GET', '/api/schema')[1]['models'] if model['name'] == 'item')
    assert 'image' not in guest and [field['name'] for field in guest['fields'] if field['type'] == 'image'] == ['logo']


# Upload checks

@pytest.mark.parametrize('content, message', [(SVG, 'SVG'), (b'not an image', 'PNG, JPEG, GIF or WebP'),
                                              (b'GIF89a' + b'\x00' * (2048 * 1024), '2 MiB')])
def test_uploads_are_checked_on_the_server(app, content, message):
    status, error, _ = client(app, 'editor')('POST', '/api/item/_images', upload(content, 'x.png'))
    assert status == 422 and message in error['fields']['image']


def test_controls_lower_the_size_and_count_limits(app):
    editor = client(app, 'editor')
    record, url = note(editor)
    app.business.controls.settings = {**app.business.controls.settings, 'files.image_max_kb': 64, 'files.images_per_record': 2}
    status, error, _ = editor('POST', f'{url}/attachments', upload(b'GIF89a' + b'\x00' * (65 * 1024)))
    assert status == 422 and '64 KiB' in error['fields']['image']
    assert editor('POST', f'{url}/attachments', upload())[0] == 201 and editor('POST', f'{url}/attachments', upload(WEBP))[0] == 201
    status, error, _ = editor('POST', f'{url}/attachments', upload())
    assert status == 422 and 'at most 2 images' in error['fields']['image']


def test_only_models_and_roles_that_write_images_take_uploads(app):
    editor = client(app, 'editor')
    # A field value must be an image id; a model without image or rich text fields takes no uploads.
    status, error, _ = editor('POST', '/api/item', {'label': 'X', 'photo': 'photo.png'})
    assert status == 422 and 'photo' in error['fields']
    assert editor('POST', '/api/plain/_images', upload())[0] == 422
    plain = editor('POST', '/api/plain', {'label': 'P'})[1]
    assert editor('POST', f"/api/plain/{plain['id']}/attachments", upload())[0] == 404
    _, url = note(editor)
    assert client(app, 'viewer')('POST', f'{url}/attachments', upload())[0] in (403, 404)


# Image fields

def test_a_new_record_links_a_held_image_and_serves_it(app):
    editor = client(app, 'editor')
    image_id = held(editor)
    # Before save, the person who uploaded it can preview it from the holding area.
    status, reply, headers = editor('GET', f'/api/item/_images/{image_id}')
    assert status == 200 and content(reply) == PNG and dict(headers)[b'content-type'] == b'image/png'
    record, url = new_item(editor, photo=image_id)
    assert record['photo'] == image_id and record['logo'] is None
    [linked] = images(app)
    assert linked['id'] == int(image_id) and linked['model'] == 'item' and linked['record_id'] != 0
    status, reply, headers = editor('GET', f'{url}/attachments/{image_id}')
    headers = dict(headers)
    assert status == 200 and content(reply) == PNG
    assert headers[b'content-disposition'] == b'inline' and b'sandbox' in headers[b'content-security-policy']
    assert editor('GET', url)[1]['photo'] == image_id


def test_replacing_or_clearing_an_image_deletes_the_old_one(app):
    editor = client(app, 'editor')
    record, url = new_item(editor, photo=held(editor))
    status, added, _ = editor('POST', f'{url}/attachments', upload(WEBP, 'new.webp'))
    assert status == 201 and added['held'] is False
    status, updated, _ = patch(editor, url, {'photo': added['id']})
    assert status == 200 and updated['photo'] == added['id']
    assert [row['id'] for row in images(app)] == [int(added['id'])]
    assert editor('GET', f"{url}/attachments/{record['photo']}")[0] == 404
    # Images are removed by clearing the field and saving, not with DELETE.
    assert editor('DELETE', f"{url}/attachments/{added['id']}")[0] in (404, 405)
    status, updated, _ = patch(editor, url, {'photo': None})
    assert status == 200 and updated['photo'] is None and images(app) == []
    # The activity records the image ids, as text, like any other value.
    changed, replaced, created = client(app)('GET', f'{url}/activity')[1]['items'][:3]
    assert replaced['data']['fields']['photo'] == {'old': record['photo'], 'new': added['id']}
    assert created['data']['fields']['photo'] == {'old': None, 'new': record['photo']}


def test_images_of_other_records_and_people_are_refused(app):
    editor = client(app, 'editor')
    one, _ = new_item(editor, photo=held(editor))
    # Duplicate leaves the image out (copy=False); a create that sends another record's image is refused.
    status, error, _ = editor('POST', '/api/item', {'label': 'Copy', 'photo': one['photo']})
    assert status == 422 and 'another record' in error['fields']['photo']
    image_id = held(editor)
    status, error, _ = editor('POST', '/api/item', {'label': 'Twice', 'photo': image_id, 'logo': image_id})
    assert status == 422 and 'logo' in error['fields']
    status, error, _ = editor('POST', '/api/item', {'label': 'Other', 'photo': held(client(app))})
    assert status == 422 and 'another record' in error['fields']['photo']
    status, error, _ = editor('POST', '/api/item', {'label': 'Gone', 'photo': '999999'})
    assert status == 422 and 'no longer available' in error['fields']['photo']


def test_field_rules_apply_to_the_image_routes(app):
    editor = client(app, 'editor')
    record, url = new_item(editor, photo=held(editor))
    # A role that cannot read the photo field gets no value and cannot load the image.
    guest = client(app, 'guest')
    assert 'photo' not in guest('GET', url)[1]
    assert guest('GET', f"{url}/attachments/{record['photo']}")[0] == 404
    # It may still set the logo it can write.
    status, added, _ = guest('POST', f'{url}/attachments', upload())
    assert status == 201, added
    status, updated, _ = patch(guest, url, {'logo': added['id']})
    assert status == 200 and updated['logo'] == added['id']
    assert guest('GET', f"{url}/attachments/{added['id']}")[0] == 200
    # A role that cannot write any image field cannot upload, and cannot set one.
    clerk = client(app, 'clerk')
    assert clerk('POST', f'{url}/attachments', upload())[0] == 422
    assert clerk('POST', '/api/item/_images', upload())[0] == 422
    assert patch(clerk, url, {'photo': None})[0] in (403, 422)
    assert clerk('GET', f"{url}/attachments/{record['photo']}")[0] == 200


def test_deleting_the_record_deletes_its_images(app):
    editor = client(app, 'editor')
    record, url = new_item(editor, photo=held(editor), logo=held(editor))
    assert len(images(app)) == 2
    assert editor('DELETE', url, headers=etag(editor, url))[0] == 204
    assert images(app) == []
    record, _ = new_item(editor, photo=held(editor))
    with app.database.transaction() as tx:
        tx.delete(Item, record['id'])
    assert images(app) == []


def test_trusted_session_writes_follow_the_same_rules(app):
    editor = client(app, 'editor')
    image_id = held(editor)
    other, _ = new_item(editor, photo=held(editor))
    with app.database.transaction() as tx:
        created = tx.create(Item, label='Trusted', photo=image_id)
    assert created.photo == int(image_id)
    assert [row['record_id'] for row in images(app) if row['id'] == int(image_id)] == [int(created.id)]
    with pytest.raises(ValidationError) as error:
        with app.database.transaction() as tx:
            tx.update(Item, created.id, photo=other['photo'])
    assert 'another record' in error.value.errors['photo']
    with app.database.transaction() as tx:
        tx.update(Item, created.id, photo=None)
    assert int(image_id) not in [row['id'] for row in images(app)]


def test_a_bare_database_has_no_image_storage(tmp_path):
    database = Database(tmp_path / 'bare.sqlite3', Registry(Item, Plain))
    database.initialize()
    assert database.create(Item, label='No photo').photo is None
    with pytest.raises(ValidationError, match='file storage'):
        database.create(Item, label='Photo', photo=1)
    database.close()


def test_adding_an_image_field_migrates(tmp_path):
    path = tmp_path / 'migrate.sqlite3'
    old = Database(path, Registry(type('Product', (Model,), {'name': Text(required=True)})))
    old.initialize()
    kept = old.create(old.registry.models['product'], name='Kept')
    old.close()
    after = type('Product', (Model,), {'name': Text(required=True), 'photo': Image(), 'Meta': type('Meta', (), {'image': 'photo'})})
    new = Database(path, Registry(after))
    assert new.migrate([Migration('0001_photo', AddField('product', 'photo', Image()))]) == ['0001_photo']
    new.initialize()
    assert new.get(after, kept.id).photo is None
    new.close()


# Images in rich text

def test_rich_text_images_serve_inline_to_readers_only(app):
    editor = client(app, 'editor')
    record, url = note(editor)
    status, added, _ = editor('POST', f'{url}/attachments', upload(JPEG, 'scan.png'))
    assert status == 201 and added['type'] == 'image/jpeg' and added['held'] is False
    status, body, headers = editor('GET', f"{url}/attachments/{added['id']}")
    headers = dict(headers)
    assert status == 200 and content(body) == JPEG
    assert headers[b'content-type'] == b'image/jpeg' and headers[b'content-disposition'] == b'inline'
    assert headers[b'x-content-type-options'] == b'nosniff' and b'sandbox' in headers[b'content-security-policy']
    assert client(app, 'viewer')('GET', f"{url}/attachments/{added['id']}")[0] in (403, 404)


def test_held_rich_text_images_link_on_save(app):
    editor = client(app, 'editor')
    image_id = held(editor, model='note')
    # Only the person who added it can see a held image.
    assert editor('GET', f'/api/note/_images/{image_id}')[0] == 200
    assert client(app)('GET', f'/api/note/_images/{image_id}')[0] == 404
    created, url = note(editor, '<p>Before</p>' + figure(image_id))
    assert created['body'] == '<p>Before</p>' + figure(image_id)
    [row] = images(app)
    assert row['record_id'] == int(RecordId(created['id']))
    # Linked: served through the record's route now, no longer from the holding area.
    assert editor('GET', f'{url}/attachments/{image_id}')[0] == 200
    assert editor('GET', f'/api/note/_images/{image_id}')[0] == 404
    # Documents link their rich text images the same way.
    admin = client(app)
    image_id = held(admin, model='memo')
    status, memo, _ = admin('POST', '/api/memo', {'label': 'M', 'body': figure(image_id)})
    assert status == 201, memo
    assert [row['record_id'] != 0 for row in images(app) if row['id'] == int(image_id)] == [True]
    assert patch(admin, f"/api/memo/{memo['id']}", {'body': '<p>No image</p>'})[0] == 200
    assert int(image_id) not in [row['id'] for row in images(app)]


def test_rich_text_refuses_images_of_others(app):
    editor, admin = client(app, 'editor'), client(app)
    image_id = held(editor, model='note')
    status, error, _ = admin('POST', '/api/note', {'title': 'Steal', 'body': figure(image_id)})
    assert status == 422 and 'another record' in error['fields']['body']
    _, url = note(editor)
    owned = editor('POST', f'{url}/attachments', upload())[1]
    status, error, _ = editor('POST', '/api/note', {'title': 'Copy', 'body': figure(owned['id'])})
    assert status == 422 and 'another record' in error['fields']['body']


def test_removing_an_image_from_the_text_deletes_it_in_the_save_transaction(app):
    editor = client(app, 'editor')
    record, url = note(editor)
    one = editor('POST', f'{url}/attachments', upload())[1]
    two = editor('POST', f'{url}/attachments', upload(GIF, 'b.gif'))[1]
    with app.database.transaction() as tx:
        tx.update(Note, record['id'], body='<p>x</p>' + figure(one['id']) + figure(two['id']))
    assert len(images(app)) == 2
    with app.database.transaction() as tx:
        tx.update(Note, record['id'], body='<p>x</p>' + figure(two['id']))
    assert [row['id'] for row in images(app)] == [int(two['id'])]
    # A failed save keeps the image.
    with pytest.raises(RuntimeError):
        with app.database.transaction() as tx:
            tx.update(Note, record['id'], body='<p>none</p>')
            raise RuntimeError('rolled back')
    assert [row['id'] for row in images(app)] == [int(two['id'])]


def test_held_images_are_purged_after_a_day(app):
    editor = client(app, 'editor')
    image_id = held(editor, model='note')
    with app.database.transaction() as tx:
        assert purge(tx, int(time.time())) == 0
        assert purge(tx, int(time.time()) + HOLD_SECONDS + 1) == 1
    assert images(app) == []
    assert editor('GET', f'/api/note/_images/{image_id}')[0] == 404
    # A draft restored after the purge says the image is gone, rather than storing a dead reference.
    status, error, _ = editor('POST', '/api/note', {'title': 'Late', 'body': figure(image_id)})
    assert status == 422 and 'no longer available' in error['fields']['body']


def test_the_hourly_purge_runs_through_the_jobs_runner(tmp_path):
    database = Database(tmp_path / 'jobs.sqlite3', Registry(Note, Plain))
    jobs = JobQueue(database, [])
    app = build(database, jobs=jobs)
    http(app, 'POST', '/api/auth/setup', {'username': 'admin', 'password': PASSWORD})
    held(client(app), model='note')
    # The image was held more than a day ago; the purge reads the clock itself.
    with database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_attachments SET created_at=created_at-?', (HOLD_SECONDS + 60,))
    # The framework schedule runs the task as the worker does: tick, claim and execute.
    assert jobs.run_one(now=int(time.time()) + 3600) is True
    with database.transaction() as tx:
        job = tx.connection.execute('SELECT state, error FROM evlet_jobs WHERE task=?', (PURGE_TASK,)).fetchone()
    assert (job['state'], job['error']) == ('succeeded', None)
    assert images(app) == []
    database.close()


def test_print_embeds_the_records_own_images_only(app):
    editor = client(app, 'editor')
    (first, first_url), (second, second_url) = note(editor), note(editor)
    mine = editor('POST', f'{first_url}/attachments', upload())[1]
    other = editor('POST', f'{second_url}/attachments', upload(GIF, 'g.gif'))[1]
    with app.database.transaction() as tx:
        printed = embed(app.business, tx, Note, int(RecordId(first['id'])), figure(mine['id']) + figure(other['id']))
    assert f'<img src="data:image/png;base64,{base64.b64encode(PNG).decode()}" data-attachment="{mine["id"]}"' in printed
    # Another record's image is never pulled into this record's print.
    assert f'<img data-attachment="{other["id"]}" alt="' in printed and 'image/gif' not in printed


def test_email_sends_the_records_images_inline(app, monkeypatch):
    import evlet.connectors as connectors
    editor = client(app, 'editor')
    record, url = note(editor)
    added = editor('POST', f'{url}/attachments', upload())[1]
    with app.database.transaction() as tx:
        html, parts = for_email(app.business, tx, Note, int(RecordId(record['id'])), '<p>See</p>' + figure(added['id']))
    assert f'src="cid:image{added["id"]}@evlet"' in html and len(parts) == 1
    sent = []

    class Client:
        def send_message(self, message):
            sent.append(message)

        def quit(self):
            pass
    monkeypatch.setattr(connectors, '_smtp', lambda values: Client())
    connectors.Connectors.deliver({'address': 'desk@example.test'}, ['b@example.test'], 'Note', 'See the note', html=html, inline=parts)
    [message] = sent
    related = [part for part in message.walk() if part.get_content_type() == 'image/png']
    assert len(related) == 1 and related[0]['Content-ID'] == f'<image{added["id"]}@evlet>'
    assert related[0].get_payload(decode=True) == PNG
