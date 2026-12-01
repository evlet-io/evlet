# Settings

`/settings` is the framework frontend `evlet.settings`: each person's own settings and the
settings of each app. It opens from the account area at the bottom of the sidebar. The top
bar keeps search and notifications only.

## Account menu

Clicking the name at the bottom of the sidebar opens, in this order: name and email, Your
profile, Appearance, Sign-in & security, Change password, All settings, Controls (only for
roles that open Controls; it opens in a new tab) and Sign out. Change password shows only when
the person's settings pages include Sign-in & security, and opens the same form as that page in
a small dialog. All settings opens the last settings page the
person used, kept on the server: `GET /settings` redirects to `/settings/<last page>`, and
`/settings/profile` the first time.

## Pages

| Path | What it holds | Saves |
| --- | --- | --- |
| `/settings/profile` | Photo, full name, short name, job title, mobile, email signature, email (through a link) and the read-only username | Instantly |
| `/settings/appearance` | Theme (light, dark or match my device), density, text size, start page, sidebar counts, Enter moves to the next field, language (Arabic stays English and left-to-right until it is translated), time zone, date format, number format, first day of the week, keep unsaved changes when I leave a record | Instantly |
| `/settings/security` | Password, two-step sign-in, where you are signed in | On submit |
| `/settings/notifications` | Event by channel (in Evlet, email), quiet hours | Instantly |
| `/settings/email` | Your own mailbox: connect Microsoft 365, Google or another mailbox, send from it, link replies to records, sync and disconnect ([Personal mailboxes](connectors-and-mailboxes.md#personal-mailboxes)). Desk only | Instantly |
| `/settings/ai` | Eva, when it is on for you: your allowance and scheduled tasks ([Eva](eva.md)). The changes outside assistants are waiting for you to approve ([Approvals](../reference/tools.md#approvals)). Remote AI assistants: the `/_/mcp` address, your connected assistants with "Can make changes" and Disconnect, the apps they can use and your recent requests ([MCP and AI](controls.md#mcp-and-ai)); and, under On this computer, the command line steps (`evlet login`, then `evlet mcp`) with the sessions signed in that way. Desk only | Instantly |
| `/settings/keys` | Your API keys for scripts: create (shown once), scope and revoke ([API keys](api-keys.md)). Desk only | Instantly |
| `/settings/app/<app>` | An app's settings: "For everyone" and "Just for you" | Save bar; instantly |

A search box above the page list finds any setting by its label, app settings included.

**Region everywhere.** Date format, number format and time zone change every list and form
through the UI runtime (`setRegion` in `model/format.ts`), not page by page. Typed dates and
numbers are read in the same format. The defaults are DD-MM-YYYY, 1,234.56 and Gulf
Standard Time.

**Photo.** PNG, JPG or WebP, 2 MB at most, checked by its first bytes. It is kept in the
instance's private file storage and served only to its owner at `GET /api/_settings/me/photo`.

**Email change.** It needs a current code with two-step sign-in on, or the password without it.
`POST /api/_settings/me/email` records a one-time token (stored hashed in `evlet_email_tokens`,
24 hours) and the address changes when its owner opens `/settings/profile?confirm=<token>`.
Outgoing mail is not set up yet, so this works on development instances only: the page shows the
link and the `evlet.settings` log has it. An instance with a domain answers "Email is not set up
yet" and records and logs nothing.

**Password.** The current password is needed, plus a current code (`"code"`) when two-step
sign-in is on, and the minimum applies: config.py's `Security(password_min=...)` for admins,
`security.password_min` in Controls for everyone else (1 allows any password). Every other browser
session of the person ends, and so do their connected AI assistants and unused authorization
codes. API keys are kept unless the person ticks "Also revoke API keys (N active)", which sends
`"revoke_keys": true`; it is unticked by default and shown when they have active keys
([Ending access](controls.md#ending-access)). Wrong current passwords count against the account's
sign-in lockout (`security.lockout`, 5 unless config.py's `Security(...)` sets it).
The form checks the minimum length and the repeated password before sending, shows a server
error under the field it names (or as "The server said: ..." when it names none), and on success
toasts "Password changed. Other devices were signed out."

**Start page.** Only Docs or a model the person can read. With none chosen, the app
starts on the first list the person can open ([Routes](../reference/ui-routes.md#routes)).

**Theme.** `theme` is `"light"`, `"dark"` or `"system"` (the default, which follows the
device and changes with it). It is kept per person like the other appearance settings, so it
follows them to every browser. Portal people have no Appearance page and get `"system"`. The
server paints each page in the person's theme before any script runs: every page it serves
carries `data-theme="light"` or `"dark"` on `<html>` (nothing for `"system"`) and
`"theme"` in the config block. Signed out, the sign-in page uses the `evlet_theme` cookie the
app leaves in the browser (light, dark or system only; anything else counts as system), so
it opens in the theme that browser last showed. Besides Settings, the sun or moon button
beside the account, the account menu, the search palette and the Docs Customization page
switch between light and dark; a refused save puts the earlier theme back. The theme is
presentation only: models and the API know nothing of it
([Themes](../reference/ui-components.md#themes)).

**Keep unsaved changes.** `keep_unsaved`, on by default. Leaving a record with unsaved edits
keeps them for later instead of asking to discard them ([Unsaved changes](../reference/ui-record-page.md#unsaved-changes)).
Turning it off brings back the "Discard your changes?" prompt and deletes the edits kept on the
server for that person. Portal people don't have it.

**Notifications.** "Someone mentions me" is used: mentions in a record's activity go to the
Mentions inbox in the top bar ("in Evlet") and by email through the mail connector ([Mentions](activity.md#mentions)).
The other choices are stored for later. Security emails (a new device, a changed password) can't be turned off.

**What the person may open.** `GET /api/_settings/me` carries three booleans for the signed-in
person, side by side at the top level. `eva` is true when Eva's routes (`/api/_eva`) answer this
session, the same check they make ([Eva's routes](eva.md#evas-routes)): false when Eva is not configured,
is off in Controls, or the person lacks Allow Eva, and always for portal people. The browser asks
for Eva's status only when it is true. `controls` is true when they open Controls (it shows the
Controls entry in the account menu). `customize_workspaces` is true when they may use the
workspace override routes, `/api/_controls/workspaces` ([Workspaces](workspaces.md#workspaces-in-controls)): it
calls the same check as those routes, so admin always, desk roles with Customize workspaces on,
never portal people or API keys, and only on the hosts and networks that open Controls. A session
that still has to give a two-step code reports true; the routes then ask for the code as usual.
Both only report access. They change no permission, and the routes check again on every request.

## App settings

Apps declare settings next to their models and register them in `AppDefinition`:

```python
from evlet import AppDefinition, AppSettings, Boolean, Decimal, Integer, MultiSelect, Select, UserPreferences

class BillingSettings(AppSettings):
    editors = ("accounts",)
    sections = {"Tax": ("vat", "rounding"), "Invoices": ("terms", "days")}
    vat = Decimal(scale=2, default="5", label="Default VAT rate", suffix="%")
    rounding = Select(["0.01", "0.25", "1"], default="0.01", label="Round invoice totals to")
    terms = Integer(default=30, minimum=0, label="Default payment terms", suffix="days")
    days = MultiSelect(["mon", "tue", "wed", "thu", "fri"], default=["mon", "tue", "wed", "thu", "fri"], label="Working days")

class BillingPreferences(UserPreferences):
    cc_me = Boolean(default=False, label="Copy me on invoices I send")

app = AppDefinition(models=(Invoice,), settings=BillingSettings, preferences=BillingPreferences)
```

An `Application` built directly registers them with
`app.business.settings.register("billing", BillingSettings, BillingPreferences, (Invoice,))`,
as the Playground does for Projects.

- Settings take the existing field classes and their validation. Calculated, link, reference,
  sequence and state fields are refused. `sections` names every field once; without it there
  is one "General" section.
- **For everyone** values are stored in `evlet_app_settings`. Admin and the roles in
  `editors` change them through the save bar; everyone else sees them read only with a lock
  note. Each change writes an audit row (area Settings) and raises the config version. A
  value equal to the default is removed, and a changed value shows its default with a reset.
- **Just for you** values are stored in `evlet_user_prefs` under the app's name and save at
  once.
- **Readonly fields.** `read_only=True` fixes a setting or preference at its declared
  default, even for an app settings editor or admin. Server code, the settings pages and
  `services.settings`/`services.preferences(user)` all see the default; a value stored before
  the field became read only is ignored, so changing the default in code changes it. The
  browser displays it without editing or reset controls and omits it from saves. Submitting
  that key directly, including its current value or `null`, returns 422 before any values
  are saved.
- **Visibility.** A person sees an app's settings when they can read at least one of its
  models. Portal users never see app settings.
- **Server code.** `services.settings.get("billing", "vat")` and
  `services.preferences(user).get("billing", "cc_me")` return cleaned values (a `Decimal`,
  a tuple for `MultiSelect`). Instances pass `services` to an app's `actions(services)`
  factory; `app.business.settings.values` and `app.business.settings.preferences(user)` are
  the same objects. Shared values are read again only when the config version moves.

## Portal hosts

On a portal host `/settings` serves the portal subset: profile, password and notifications
(account events only). `/api/_settings/me/...` is served there; app settings, two-step
sign-in, appearance and the other pages answer 404.

## API

| Route | Purpose |
| --- | --- |
| `GET /api/_settings/me` | `builtin` for the System Administrator (its profile and photo answer 409; only the email changes), profile, preferences, notifications, `unsaved` (limits and how many unsaved changes the person has kept; desk only), security (two-step state, sessions, active `api_keys`), pages, apps with their labels, the last page, whether Controls opens |
| `PATCH /api/_settings/me/profile` | `full_name`, `short_name`, `title`, `phone`, `signature` |
| `POST /api/auth/password` | `{"password"}`: the first password of an account that has none (the built-in Administrator). Answers `{"password": true}`, or the two-step set-up ticket when the role needs it (this session then ends). 409 once a password is set |
| `PATCH /api/_settings/me/prefs` | Appearance and region keys, `keep_unsaved`, `notify.<event>` as `[in Evlet, email]`, `quiet` as `{on, from, to}`, `last_page` |
| `GET/POST/DELETE /api/_settings/me/photo` | `{"type", "data"}` with base64 data |
| `POST /api/_settings/me/email`, `POST /api/_settings/me/email/confirm` | Ask for a link (`{"email", "code"}` with two-step on, `{"email", "password"}` without); confirm with `{"token"}`. The System Administrator sends `{"email", "password", "code"?}` (code with two-step on) on any instance and the address is saved at once, answering `{"email"}`, audited |
| `POST /api/_settings/me/password` | `{"current", "new", "code"?, "revoke_keys"?}`: `code` when two-step is on; `revoke_keys` defaults to false. Answers `{"changed", "revoked_keys"}` |
| `POST /api/_settings/me/two-step`, `.../two-step/confirm`, `.../two-step/codes`, `.../two-step/off` | Start (`{"password"}`), confirm with `{"code"}`, new backup codes and turn off (`{"code"}`) |
| `POST /api/_settings/me/two-step/verify` | `{"code"}`: a fresh code for this verified session, so changes in Controls need none for 10 minutes. Answers `{"verified", "until"}` |
| `DELETE /api/_settings/me/sessions[/<id>]` | Sign out one other session, or every other one |
| `GET/POST /api/_settings/me/keys`, `DELETE /api/_settings/me/keys/<id>` | Your API keys: list (with the models you can read), create `{"name", "scope", "code"}` with two-step on or `{"name", "scope", "password"}` without (the key is in this reply only), revoke. Desk sessions only |
| `GET /api/_settings/app/<app>` | Sections with values and defaults, `can_edit`, and the person's preferences |
| `PATCH /api/_settings/app/<app>` | `{"values": {key: value or null}}`, editors only; one invalid value saves none |
| `PATCH /api/_settings/me/app/<app>` | The person's preferences in that app |

## Tables

```sql
evlet_user_profile(user_id PRIMARY KEY, full_name, short_name, title, phone, email, photo_file, signature,
                   two_step_secret BLOB, backup_codes TEXT, two_step_since, two_step_last, two_step_pending BLOB, two_step_agent)
evlet_user_prefs(user_id, scope, key, value, PRIMARY KEY (user_id, scope, key))  -- scope 'core' or the app
evlet_email_tokens(token_hash PRIMARY KEY, user_id, new_email, expires)
evlet_app_settings(app, key, value, changed_by, changed_at, PRIMARY KEY (app, key))
evlet_two_step_tickets(token_hash PRIMARY KEY, user_id, realm, expires, attempts, secret BLOB)
```

`evlet_sessions` also records when each session started, its browser and when it finished
two-step sign-in. Evlet creates these tables on start.

## Not built yet

The QR code for the authenticator key (the key is shown as text), personal
API keys, personal mailboxes, remote MCP with request counts, and sending notifications.

