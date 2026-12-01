# Attachments and images

Records can keep private files. Images can sit inside rich text, or in an `Image` field. All of
them go through the same permission checks as the record.

## Private attachments

Enable attachments explicitly with `attachments=(Project,)`. The detail panel lets
readers download files and users with update access upload or remove them.

`GET/POST /api/project/{id}/attachments` lists or uploads files. Upload JSON has
`name` and a base64 `content` value. `GET/DELETE .../attachments/{attachment_id}`
downloads or removes a file. Each file is nonempty and at most 1 MiB; each record
has at most ten files. Filenames cannot contain paths or control characters.
`Model.Meta.attachments = Attachments(max_files=..., max_size=...)` also enables
attachments and lowers these limits per model; see [Attachments](../concepts/model-meaning.md#attachments).

Content is stored as a BLOB in the same SQLite database. There is no public file
folder or filesystem path supplied by the client. Download and deletion check both
the owner record and attachment ID. Downloads use application/octet-stream, an
attachment disposition, nosniff, and a restrictive content security policy. Parent
deletions remove attachments in the same transaction. Back up the entire database
to preserve accounts, records, and files together. Virus scanning and external/object
storage are not implemented.

## Images in rich text

A model with a `RichText` field takes images in its text, without enabling attachments. Each image
is a private attachment of the record (`evlet_attachments` with purpose `image`), and the stored
HTML holds only its id: `<figure class="rt-md"><img data-attachment="12" alt="..."></figure>`, never
a URL or a `data:` URI ([Rich text: design note](../internal/rich-text.md)).

- `POST /api/{model}/{id}/attachments` with `{"name", "content", "purpose": "image"}` adds an image
  to a saved record; it needs update access and write access to one of its rich text fields.
  `POST /api/{model}/_images` holds an image for a record not saved yet, for the person who added
  it (`GET /api/{model}/_images/{image id}` shows it to them only); it needs create access.
- The type comes from the bytes: PNG, JPEG, GIF or WebP. SVG and anything else are refused. The
  browser shrinks images to at most 2,000 px on the long side and re-encodes them before upload.
  Size and count limits are Controls settings (`files.image_max_kb`, default 2 MiB, at most 8 MiB;
  `files.images_per_record`, default 50, at most 200), separate from the file limits.
- `GET /api/{model}/{id}/attachments/{image id}` serves an image inline with its own type,
  `nosniff`, a sandbox policy and private caching, to whoever can read the record. Images do not
  appear in the record's file list or count towards its files.
- Saving a record links the held images its rich text refers to and deletes the record's images no
  rich text refers to any more, in the save transaction. A reference to another record's image, to
  someone else's held image or to a purged one is refused with a field error. Images belong to the
  record's own fields; a child table row's rich text takes none.
- Held images nobody saved are purged after 24 hours: on every upload, and by the hourly framework
  task `evlet_image_purge` when the application runs jobs. It runs outside a transaction (an
  external task), commits its delete and then lets the storage reclaim files nothing references.
  Its schedule is created when the application first initializes with jobs.
- Print Design embeds a record's images in its PDF, and `Mailboxes.send_mail(..., html=..., record=...)`
  sends them inline (`cid:`), never as links.

## Image fields

```python
from evlet import Image, Model, Text

class Product(Model):
    class Meta:
        image = "photo"          # the record's avatar or thumbnail
    product_code = Text(required=True)
    photo = Image(label="Photo")
    logo = Image()
```

An `Image` field holds one image. The image is a private attachment of the record, stored with
the application's file storage like every other attachment (`evlet/images.py`, the same store as
rich text images). The field's value is that attachment's id: an `int` in Python, text such as
`"12"` in JSON. There is no parallel file store and no public URL.

- **Types and size.** PNG, JPEG, GIF and WebP only, decided by the bytes, never by the file name or
  a declared type. SVG is refused, because an SVG can carry script. The size limit is Controls,
  `files.image_max_kb` (2 MiB by default, 64 KiB to 8 MiB), and a record holds at most
  `files.images_per_record` images across its rich text and Image fields (50 by default).
- **Setting an image.** Upload, then save the id. For a saved record,
  `POST /api/{model}/{id}/attachments` with `{"name", "content" (base64), "purpose": "image"}`
  answers `201 {"id", "type", "size", "held": false}`. For a new record, `POST /api/{model}/_images`
  with the same body holds the image for the person for a day (`"held": true`); the person can
  preview it at `GET /api/{model}/_images/{image id}`. Then create or update the record with
  `{"photo": "<image id>"}`. Saving links a held image to the record in the save transaction.
  Uploading needs write access to one of the model's Image or RichText fields; saving needs write
  access to the field, like any value.
- **Replacing and clearing.** Save another id, or `null`. The record's old image is deleted in
  the same transaction. Images have no DELETE route of their own.
- **Reading.** `GET /api/{model}/{id}/attachments/{image id}` serves the image inline, with its
  sniffed type, `nosniff` and a sandboxing content security policy. It runs the record's account,
  tenant and row checks, and a person who cannot read the Image field holding the image gets 404.
  A role that cannot read the field gets no value in record payloads either.
- **What is refused.** An id that is not a positive integer, an image of another record, a held
  image of another person, an image that was purged, and the same image in two fields of one record,
  each with a `ValidationError` on the field (422). A database without the application's file
  storage (a bare `Database`) refuses any image value.
- **Duplicate.** `copy=` is always `False`: the browser's Duplicate leaves the image out, because
  an image belongs to one record. `copy=True` is refused with a `ValueError`.
- **Activity and audit.** A change is recorded in Activity like any value, as the old and new ids.
- **Deleting the record** deletes its images, from the HTTP route and from trusted Python
  (`tx.delete`). Files on disk or in object storage are reclaimed by the storage's `collect()`.
- **Trusted Python and the Connector.** A trusted session may save any held image's id (it has no
  person); the other rules are the same. The Connector uses the HTTP routes above.
- **Options.** `label`, `help_text`, `tooltip`, `required`, `hidden`, `read_only`, `panel` and the
  rules (`required_when`, `locked_when`, `applies_when`, `visible_when`). Images have no `default`, `compute`,
  `query` or `fetch`, and cannot be unique or indexed.
- **Migrations.** One nullable integer column, added with `AddField("product", "photo", Image())`.

`Meta.image` names the Image field shown as the record's avatar or thumbnail. It is checked when
the class is made: naming anything but an Image field of the model raises a `ValueError`. The model's
`/api/schema` entry carries `"image": "photo"`, left out when unset or when the role cannot read
that field. Each Image field's schema `type` is `"image"`.

