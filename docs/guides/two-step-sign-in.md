# Two-step sign-in

Two-step sign-in uses an authenticator app (TOTP, 6 digits every 30 seconds, one step either
side) and 8 backup codes that each work once.

- **Turning it on.** Settings asks for the password (two-step is off, so there is no code yet),
  then shows a key to add to the app and asks for a code from it. The backup codes are shown
  once, after that.
- **Signing in.** After a correct password, `POST /api/auth/login` answers
  `{"two_step": "code", "ticket": ...}` with no session. The browser sends `{"ticket", "code"}`
  to the same route; a code from the app or an unused backup code starts the session. A ticket
  lasts 5 minutes and allows 5 tries; a code is accepted once, also when two requests send the
  same code at the same moment (app codes and backup codes alike). Wrong codes also count per
  account, from any network: after 10 in 15 minutes the answer is "Too many wrong codes. Try
  again in 15 minutes."
- **Verified sessions.** A session that finished the code step (or set the app up while signing
  in) is marked verified in `evlet_sessions.two_step`. Turning two-step on from Settings does not
  verify the session it was done from; signing in again does.
- **Required roles.** Admins must use it when config.py's `Security(admin_two_step=True)` is set
  (the default). Everyone else must when Controls' `security.two_step` is on (`Security(two_step=...)`
  starts it), their role is in `security.two_step_roles`, or their role opens Controls while
  `security.controls_two_step` is on (the default; only an admin can switch it off)
  ([security rules](controls-models.md#security-rules)).
  Someone in such a role who has not set it up gets `{"two_step": "setup", "ticket", "secret",
  "uri"}` and turns it on while signing in. They can't turn it off. Until it is set up they can't
  use the app at all: a browser session of such a role that did not finish two-step sign-in (one
  from before the role required it, say) gets 401 "Your role needs two-step sign-in. Sign in
  again to set it up." on every route and page, so they sign in again and set it up then. API keys
  are not sessions and keep working.
- **Controls.** Controls opens only for verified sessions when `ControlsAccess(require_two_step=True)`
  is set or the person's role must use two-step sign-in (when the instance can keep secrets).

## When the code is asked

With two-step sign-in on, the code is asked only:

- **at sign-in**;
- **before a change in Controls**, at most every 10 minutes per session. Every modifying request
  to `/api/_controls/*` checks when this session last gave a code (`evlet_sessions.two_step`
  holds that time; signing in with a code sets it). Older than 10 minutes, the answer is 403
  `VERIFY_TWO_STEP: Enter a code from your authenticator app to make this change.` The page then
  asks for a code, sends it to `POST /api/_settings/me/two-step/verify` `{"code"}` and sends the
  change again. Reading Controls never asks. An admin setting someone else's password counts as
  a Controls change. Only a verified session can be refreshed this way;
- **before changing your own password**, together with the current password;
- **for sensitive personal settings**: turning it off, making new backup codes, changing the
  email and creating a personal API key ask only a current code or a backup code, not the password.

Without two-step sign-in on, those personal settings and starting the set-up ask for the password
instead, and Controls changes ask for nothing more.
- **The command line.** `evlet login` asks for the code without showing it. Accounts that still
  need to set it up get "Set up two-step sign-in in the browser first".
- **Who set it up.** Each set-up writes an audit row and records when and from which kind of
  browser. Settings and Controls show it.

## Set-up at sign-in: trust on first use

Setting the app up while signing in means that whoever first signs in with a person's password
binds their own authenticator app. Someone who learned an admin's password before the admin
signed in after the upgrade could do that, and the admin would then be asked for a code they
don't have. Admins should sign in and set it up right after an instance upgrades. If an account
was taken this way, or a phone is lost:

- an admin uses **Reset two-step** on the user in Controls (audited), or
- on the server, `evlet users reset-two-step <instance> <username>` (audited as `cli`).

To set a new password from the server shell, run `evlet users set-password <instance> <username>`. It asks twice, applies `security.password_min`, ends the user's sessions and is audited as `cli`.

Both clear the app and the backup codes and revoke all the person's access: sessions, AI
assistants and API keys ([Ending access](controls.md#ending-access)). They set it up again at
their next sign-in (a required role) or in Settings.

## The secret key

`evlet.secrets` is the one place secrets are kept: connector secrets, two-step secrets, two-step
set-ups and sign-ins in progress, backup codes, personal mailbox secrets and mailbox sign-ins in
progress all use the same key and file, and
`evlet secrets rotate <instance>` re-encrypts all of them ([Connectors and secrets](connectors-and-mailboxes.md#connectors-and-secrets)).

```python
from evlet import secrets
sealed = secrets.seal(key, b"value", "two_step:42")   # purpose binds the value to its place
secrets.open(key, sealed, "two_step:42")              # b"value"; another purpose fails
secrets.available(key)                                # cryptography installed, key configured and valid
secrets.sealed_exists(connection)                     # anything in secrets.SEALED holds a value
secrets.rotate(database_path, key)                    # (re-encrypted count, unreadable rows)
key = secrets.SecretKey(path)                         # .check(), .keys(), .write()
```

- Keys come from `EVLET_SECRET_KEY` (comma-separated) or `instances/<name>/secret.key`: one
  32-byte key per line in URL-safe base64. The file must be a regular file owned by the
  server's user with mode 0600; a link, another owner or a readable mode is refused. It is
  written atomically with `O_NOFOLLOW`.
- The first key seals; any listed key opens, so a rotation puts the new key first and keeps the
  old one until everything is sealed again. Two-step secrets (`two_step:<user id>`) and backup
  codes (`backup_codes:<user id>`) are sealed with their purpose.
- The key file is created on first use only while nothing is sealed yet. Once something is,
  a missing or changed key is never replaced: sign-in for people with two-step on, and set-up
  for required roles, answer 503 "Two-step sign-in is unavailable: the secret key is missing
  or changed. Ask your admin." Restore `secret.key` from the backup taken with the database.
- AES-GCM comes from the `cryptography` package, a core dependency. If it can't be imported, or
  on an application that is not an instance and passes no `secret_key`, two-step sign-in is unavailable: Settings says so, it can't be turned
  on, and required roles sign in with their password. The instance logs a warning on start
  when required roles exist but the package is missing or the key file is refused.

