# Connectors and mailboxes

Connectors hold the settings and secrets for other services, set up in Controls. Email sends
mail for the instance, and personal mailboxes let people read and send their own mail beside
the records it concerns.

## Connectors and secrets

Connectors are connections to other services. Apps declare them; the framework declares
SMTP (email sending) and IMAP (email receiving). Settings and secrets are instance data:
they save at once, with an audit row, and are stored in
`evlet_connectors(id, app, status, settings, secrets, changed_by, changed_at)`.

```python
from evlet import AppDefinition, ConnectionFailed, Connector, ConnectorField

def check(values):
    if not gateway_accepts(values["gateway"], values["api_key"]):
        raise ConnectionFailed("The gateway rejected the API key.")

app = AppDefinition(models=(Lead,), connectors=(
    Connector("whatsapp", title="WhatsApp", category="Messaging", test=check, fields=(
        ConnectorField("gateway", "Gateway URL"),
        ConnectorField("api_key", "API key", "secret"),
        ConnectorField("mode", "Mode", "select", options=("live", "test"), default="live"),
        ConnectorField("lead", "Create a Lead for new numbers", "toggle", default=True, required=False),
    )),
))
```

Field types are `text`, `number`, `select`, `toggle`, `role` (a desk role other than admin)
and `secret`. `Application(connectors=...)` registers them for an application built in code.
Trusted server code reads a saved connector with `business.connectors.values("whatsapp")`
(settings and decrypted secrets, or `None` when it isn't set up).

- **Secrets are write only.** No API returns one, not even to admins: a secret field reads
  `{"saved": true}`. Leaving a secret out keeps the saved value; replacing it needs the new
  value, and an empty one is refused. Secrets never go into audit rows or log lines.
- **A saved secret stays with its server.** A field that says where secrets go is
  *identifying*: by default any field whose name contains url, host, server, port, user,
  address, account, endpoint, gateway, issuer, domain, tenant, region, bucket or security;
  set `ConnectorField(..., identifies=True)` or `False` to say so explicitly. When a test or
  a save changes an identifying setting, the saved secrets are not used: the form asks for
  them again ("Enter the password again. The server details changed..."). So a saved password
  is never sent to a different server, by a test or by a save.
- **Encryption.** Secrets are sealed with `evlet.secrets` (AES-GCM, the `cryptography`
  package), bound to their connector id (purpose `evlet-connector:<id>`), so a changed or moved
  value is detected and refused. It is the same key as two-step secrets and backup codes
  ([The secret key](two-step-sign-in.md#the-secret-key)): `instances/<name>/secret.key`, created with mode
  0600 the first time anything is sealed, or `EVLET_SECRET_KEY` (32 bytes, URL-safe base64) for
  containers. Once anything is sealed, a missing key file is an error and never replaced.
  An application built in code uses `Application(secret_key=path)` for both; without it,
  connector secrets use a key file next to its SQLite file and two-step sign-in stays off.
  The instance refuses to start when the key file is a link, belongs to another user, or
  can be read by anyone but its owner.
- **Rotation.** `evlet secrets rotate <instance>` writes a new key and re-encrypts every
  sealed value listed in `evlet.secrets.SEALED`: connector secrets, two-step secrets, two-step
  set-ups and sign-ins in progress, backup codes, personal mailbox secrets (passwords and
  Microsoft or Google tokens) and mailbox sign-ins in progress. API keys are stored as SHA-256 hashes, not
  sealed, so rotation leaves them alone. The old key stays in the file until all rows are done, so an interruption
  loses nothing. A row that can't be read is reported and left as it is, the others are
  re-encrypted, and the old key stays in the file until that row is entered again and rotation
  runs once more. The command refuses an instance without a database. The key file is read on
  each use, so running processes pick up the new key straight away. With
  `EVLET_SECRET_KEY`, rotate the key outside Evlet: the variable can hold several keys
  separated by commas; the first one encrypts and any of them decrypts.
- **Testing.** `POST /api/_controls/connectors/<id>/test` runs the connector's `test` on the
  saved values, or on draft values sent in the body, and answers within 10 seconds with
  `{"ok": true, "message": ...}` or `{"ok": false, "error": ...}` in plain words. A test of
  exactly the saved values sets the status Controls shows. Tests run on two threads per
  process at most; a third gets 429 until one ends, and each person can run 10 tests a minute.
  A test still running at 10 seconds is abandoned but keeps its thread until it ends, so
  abandoned tests can't pile up. A server that refuses, stays silent or answers something
  else gets the same message, "Couldn't connect to the service...", so tests can't be used to
  map ports.
- **Addresses.** Mail connections resolve the server once, refuse link-local addresses
  (including 169.254.169.254), other cloud metadata addresses, unspecified, multicast and
  reserved addresses, and then connect to the address they checked. Loopback is allowed only
  with security None, and None only reaches loopback. Mail ports are 25, 465 and 587 for SMTP
  and 143 and 993 for IMAP unless security is None (`Connector(ports=...)` sets this for app
  connectors with a `port` field). Admin connectors may use private ranges, so an office mail
  server on 10.x or 192.168.x works when an admin sets it up. App connectors that open
  connections should call `evlet.connectors.safe_address(host, port)` before connecting, and pass
  `public=True` when the address was typed in by someone who is not an admin.
- **Error messages.** Messages from a test are scrubbed of secrets, including quoted,
  escaped, URL-encoded and partial copies, but an app's `ConnectionFailed` messages must
  still never include a secret or a full server reply.
- **Not yet.** Local disk, S3, webhooks and an AI model provider are not declared as framework
  connectors. Each needs code that uses its settings, which arrives with the feature that needs it.

## Email

Email accounts are SMTP (outgoing) and IMAP (incoming) connectors with several named
accounts each: ids `smtp:<name>` and `imap:<name>`, where the name is lowercase letters,
digits, `-` or `_`. Each has an address, server, port, security (STARTTLS, SSL/TLS, or none
for a server on this machine only), an optional username and a password. The first outgoing
account becomes the default; Make default moves it. The default can't be removed while other
outgoing accounts exist. Apps send through an account by name and fall back to the default:

```python
services.connectors.send_mail("customer@example.com", "Invoice INV-0142", text, account="accounts")
```

`send_mail(to, subject, text, *, account=None, html=None, reply_to=None)` takes one address
or up to 50, returns the Message-ID and raises `ConnectionFailed` with a plain message when
the server refuses. `services` is the namespace an app's `actions(services)` receives; in code,
use `app.business.connectors`. Sending a test from the Email page posts `{"to": address}` to
the account's test route. Reading mail from IMAP accounts arrives later; today the IMAP test
signs in and opens the inbox read only.

## Personal mailboxes

People can connect their own mailbox to send from records as themselves and see emails with
the people on their records. It is off until an admin turns on "Let people connect their own
mailbox" on the Email page:

| Key | File value | Rule |
|---|---|---|
| `mail.personal` | false | Off refuses new connections and pauses every personal mailbox: nothing is read and emails go from the shared account. People can still change options and disconnect. Settings, Your email says so and disables every Connect button and the app-password form. |

Images in rich text have their own limits, separate from a model's file attachments (which stay
at 1 MiB and ten files). Set them as setting overrides (`PUT` a `setting` override, audit area Files):

| Key | File value | Rule |
|---|---|---|
| `files.image_max_kb` | 2048 | Largest image after the browser shrinks it, in KiB, 64 to 8192 (8 MiB, what private storage reads back). |
| `files.images_per_record` | 50 | Images per record across its rich text fields, 1 to 200. |

A stored value that no longer validates turns it off. Changes are audited under `Email`.

**Which records mail matches.** Apps opt models in, naming the `Email` fields to match:

```python
from evlet import Email, Activity, Mail, Model, Text

class Contact(Model):
    full_name = Text()
    email = Email()

    class Meta:
        title_field = "full_name"
        activity = Activity()
        mail = Mail(match=("email",), kind="contact")
```

`kind` is `customer`, `contact`, `lead` or `other` (the default). A model without `Meta.mail` is
never matched, whatever fields it has. The fields must be stored `Email` fields; the model can't
be a table row, and it must keep an activity (a model with a State does; others add
`activity = Activity()`), since messages are Activity entries. A CRM app would declare its
organizations or customers, contacts and leads; testCRM declares Contact and Lead (its
Organization has no email field).

**Connecting.**

- *Microsoft 365 and Google* sign in with OAuth: the authorization code flow with PKCE (S256)
  and a single-use state that expires after 10 minutes and belongs to the person who started
  it. Each provider is a connector in Controls (`mail_microsoft`, `mail_google`) holding the
  client ID and secret of the workspace's own app registration. The sign-in, token, IMAP and
  SMTP addresses default to the provider's and can be replaced, which is how tests use a fake
  provider. The provider sends the person back to `/_/mail/callback`. The session cookie is
  SameSite=Strict, so it doesn't come with that cross-site redirect: the callback answers with a
  small page (no inline script; `/_/mail/continue.js` submits it) that posts the code and state
  back to `/_/mail/callback` from this origin, where the cookie is sent. The post must come from
  the instance's origin, the person must be signed in, and the state must be theirs; another
  person's attempt leaves the state in place. It then exchanges the code, reads the address from
  the ID token (which must name the client in `aud`), checks that IMAP accepts the token and
  returns to `/settings/email?mail=connected` (or `denied`, `expired`, `failed`, `mailbox`, `off`,
  `signin`). Mail uses XOAUTH2 on IMAP and SMTP. Tokens are refreshed shortly before they expire,
  one refresh per mailbox at a time.
- Disconnecting a Google mailbox also revokes its sign-in at Google (best effort). Microsoft has
  no revocation address; the tokens are deleted here and expire there.
- *Any other mailbox* uses IMAP and SMTP with a password or app password. Both servers must
  accept it before it is saved.
- Tokens and passwords are sealed with the instance secret key, bound to the person, and never
  returned. Rotation (`evlet secrets rotate`) covers them.
- The servers and token address are fixed when the person connects. A later change to the
  connector can't send someone's tokens to another server; it applies when they connect again.
- A mailbox connected with a password reaches only public mail servers. Private ranges
  (10/8, 172.16/12, 192.168/16, 100.64/10, fc00::/7), loopback, link-local, metadata, multicast,
  unspecified and reserved addresses are refused, security must be SSL/TLS or STARTTLS, and the
  ports must be 143/993 and 25/465/587. The check runs again on every sync and send, so a saved
  mailbox on a private server stops with an error. For a mail server on a private network, an
  admin sets it up as an Email sending or Email receiving connector instead. Microsoft 365 and
  Google mailboxes use the servers the admin set on their connector, with the connector address
  rules. Token addresses must be https, or http on this machine. In
  [shared hosting](../operations/production.md#shared-hosting) every server and token address must be
  public, and security None is refused. Every
  connection has the 10-second time limit, and connecting and Sync now count toward the
  connection test rate.

**Options per person**, saved at once and audited:

| Option | Default | Meaning |
|---|---|---|
| `send_from` | `mine` | `mine` sends from the person's mailbox, `shared` from the default outgoing account. |
| `link_replies` | on | Copy matching emails onto records. Off: nothing is read from the mailbox; it is used only to send. |
| `only_crm` | on | "Only read emails with customers and leads". See below. |

**What is copied.** A sync job (`evlet_mail_sync`, on the jobs queue) reads the inbox read only.
A new mailbox starts with the last 30 days. Each run reads at most 50 messages per mailbox and
20 mailboxes; a mailbox with more queues its next batch at once, and every connected mailbox is
synced every five minutes. Scheduled runs pick only mailboxes that read mail and belong to
active people, the longest unattempted first, and stamp each attempt, so failing mailboxes can't
hold the others back. One mailbox's run stops after two minutes, however slowly its server
answers, and reads at most 2 MB in one piece. A per-mailbox cursor (UIDVALIDITY and the last
UID) and a key per message (its Message-ID and content) make syncing idempotent: reading the same
messages again links nothing twice, and a different message reusing a Message-ID is kept too.
Sync now queues one job per mailbox a minute. Without a jobs queue, it runs the sync in the
request.

For each message, the From, To and Cc addresses other than the person's own are matched,
without regard to case, against the opted-in `Email` fields **as the person**: with their row
scopes and only fields they can read.

- With "Only read emails with customers and leads" on, only models with `kind` `customer`,
  `contact` or `lead` are searched.
- With it off, every opted-in model is searched.

A reply (In-Reply-To or References) to a message this person linked to a record links to that
record as well, while they can still read it, even when the sender isn't on any record yet. A
forged References header only works with the earlier message's Message-ID, which the sender
must have seen.

A message that matches no record and answers none is skipped: its text is never fetched, and
nothing of it is stored, not even its headers or Message-ID. A matching message is linked to each
matching record (10 at most) with its subject, plain text (10,000 characters at most, from its
first megabyte), the matching address and the direction. Changing an option applies to messages
read after the change. A message that can't be parsed (deep nesting, broken headers) is skipped
and the cursor moves past it.

A sign-in the provider no longer accepts (`invalid_grant`) or a password the server rejects is
deleted and syncing stops; the page asks the person to connect again. Every other failure,
including a refused client ID or secret, is shown on the page and retried. Logs name only the
mailbox id and the type of a failure, never addresses, subjects or text. Disconnecting deletes
the saved sign-in and any pending sign-in, and stops syncing at once. Messages already linked to
records stay there.

**Privacy.** No Controls route reads a personal mailbox, its messages or its credentials. A
linked message is an Activity `message` entry on the record ([Activity](activity.md)), with the
mailbox owner as the actor and `{"text", "subject", "party", "direction", "source": "mailbox"}`.
It shows in the record's Activity and through `GET /api/{model}/{id}/activity` (add
`?kind=message` for messages only), only to people who can read that record; API keys and AI
assistants only within their scope. The entry also keeps the `Email` field that matched; the
Activity read path leaves the address out (`party` is `null`, the entry `partial`) for readers who
can't read that field, and never returns the field's name. `evlet_mail_links(model, record_id,
message_key, entry_id)` is only an index: it keeps a message once per record (a different message
reusing a Message-ID is kept too) and finds the records a reply belongs to, among the entries the
same person added. The older `GET /api/{model}/{id}/messages` route is removed.

**Sending.** Trusted code sends as a person with
`business.mailboxes.send_mail(user, to, subject, text, html=None, record=None)`: from their own
mailbox when it is connected, the workspace allows it and they chose `mine`, otherwise from the
default outgoing account. With `record=(Model, id)` the person must be able to update the
record, and the email is linked to it, so replies to it are linked there too.

The personal page is `/settings/email` in the Settings shell (the `MyEmailPage` component,
`frontend/src/evlet/settings/email.ts`). Its routes are under `/api/_settings/me/mailbox`, so they
don't clash with `/api/_settings/me/email`, which changes the person's sign-in address.

