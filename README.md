# Evlet

Evlet is a Python application framework. Define your models in Python and get forms, lists,
permissions and an HTTP API in the browser. It runs on SQLite, with no database server to set
up. Evlet is pre-1.0 and not production ready.

```sh
python -m pip install --upgrade evlet
evlet setup myproject --app notes --instance acme --dev
```

That command creates a project, a Notes app and a site called acme, installs the app and starts
`evlet dev` on 127.0.0.1 with a one-time sign-in link. An **app** holds reusable Python code; an
**instance** is a site with its own database, accounts and files.

`evlet playground` serves a demo on temporary data, and `evlet docs` serves the documentation
offline at http://127.0.0.1:8001.

## Documentation

Everything is in [docs/](docs/index.md):

- [Start](docs/start/install.md): install Evlet and build your first site.
- [Concepts](docs/concepts/projects-apps-instances.md): projects, apps, instances, models and permissions.
- [Guides](docs/index.md#guides): one task per page.
- [Reference](docs/reference/exports.md): exports, fields, `Meta` options, the CLI and HTTP routes.
- [Operations](docs/operations/deploy.md): serve, back up and upgrade a site on a server.

[docs/llms.txt](docs/llms.txt) lists every page for language models. Changes are in
[CHANGELOG.md](CHANGELOG.md). To work on Evlet itself, read
[Contributing](docs/internal/contributing.md).

## License

Evlet uses the [MIT License](LICENSE).
