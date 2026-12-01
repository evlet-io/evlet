# Change and test your app

This page continues [your first site](first-site.md).

## Make a change

The model is `apps/notes/models/item.py`. Presentation settings such as labels and
`Meta.list_fields` live beside its fields. Use:

```sh
evlet dev acme
```

(`evlet dev --instance acme` is the same: every command that takes an instance
accepts its name either way.)

Python changes reload while you work. At startup it prints a one-time sign-in link for the
built-in Administrator (`admin`; `--user NAME` signs in someone else). The Administrator has no
password at first, so the first link opens a "Set your password" screen. When admins need
two-step sign-in (`Security(admin_two_step=True)`, the default), you then set up your
authenticator app, as at a normal sign-in, and the app opens. After that, each link signs you
straight in with no password or code. Run `evlet dev-link` for a fresh link once one is used or
expired, and `evlet users set-password acme admin` to change the password from the shell
([details](../reference/cli.md#development-sign-in-links)). A database field change also needs an
explicit migration: stop the server, run `evlet makemigration notes --instance acme`,
review the file it writes, then `evlet migrate acme`. Follow
[What you can customize](../guides/customize-an-app.md) for a complete example.

## Test it

The new app has `apps/notes/tests/test_notes.py`. It starts a temporary instance
of the app on real SQLite and sends requests through the real HTTP API as an
editor, a viewer and an admin, so permissions and validation run as they do on
your site:

```sh
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest apps/notes/tests
```

[Testing an app](../guides/testing-an-app.md) describes `evlet.testing`.

Next: [next steps](next-steps.md).
