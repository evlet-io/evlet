# Install Evlet

Evlet needs Python 3.12 or newer. Node is not needed to create, build or serve apps.

Create a Python environment in a working folder and install Evlet into it:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade evlet
```

On Windows, use `py -3.12 -m venv .venv` and activate it with
`.venv\Scripts\Activate.ps1` in PowerShell. Use `python --version` to check the
active interpreter. Keep this environment active when you run Evlet commands.

## Optional extras

| Extra | Adds |
| --- | --- |
| `evlet[print]` | PDF output for [print designs](../guides/printing.md). |
| `evlet[oidc]` | Company sign-in through an OpenID Connect provider ([OIDC](../guides/oidc-sign-in.md)). |
| `evlet[s3]` | Private attachments in S3-compatible storage ([S3 and Lambda](../operations/s3-and-lambda.md)). |

A local SQLite app needs no database server, Redis, Docker or background worker.

## Try it without a project

```sh
evlet playground
evlet docs
```

`evlet playground` serves a demo application on temporary data and prints a one-time
sign-in link. `evlet docs` serves these pages offline at http://127.0.0.1:8001, for the
installed version. Neither needs a project.

Next: [your first site](first-site.md).
