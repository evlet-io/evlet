# Contributing

These steps are for changing Evlet itself. To build an app, start with
[your first site](../start/first-site.md).

## Open the Playground on macOS

Install Git, Python 3.12+, and Node 24.15+ (24.x; 22.22.2+ on the 22 LTS line also builds). If you use Homebrew:

```bash
brew install git python@3.12 node@24
```

Then, in Terminal:

```bash
git clone https://github.com/evlet-io/evlet.git
cd evlet
bash scripts/playground.sh --setup
```

This private repository requires your GitHub account to have access. You can also
download the repository as a ZIP while signed in to GitHub, extract it, open
Terminal in the extracted folder, and run the same launcher command.

The launcher installs the locked dependencies, starts both servers and an optional
job worker, checks the API, and opens the Playground in your default browser. Keep Terminal open while
using the app. Press **Control-C** to stop its processes; your SQLite data remains.
On later runs, use `bash scripts/playground.sh` from the same folder. The launcher
activates Homebrew's versioned Node and Python paths for its own process only.

When the Playground is ready, the launcher prints a one-time sign-in link. Open it to
sign straight in. On an empty database it first creates `demo-admin` with a random
password that is never shown. For a fresh link while the launcher runs, use
`bash scripts/playground.sh --link` in another terminal. `EVLET_DEV_USER=NAME` picks
another account and `EVLET_DEV_LINK=0` skips the link at startup. See
[development sign-in links](../reference/cli.md#development-sign-in-links).

Logs are in `examples/playground/.data/logs/5173/` by default. If ports 8000 or 5173 are already
occupied, the launcher exits without stopping any existing service. Linux can
use the same launcher with Python and Node already installed. Set
`EVLET_OPEN_BROWSER=0` for noninteractive validation.

For an older Playground database, stop the launcher and run
`.venv/bin/python -m examples.playground.migrate` before restarting it. It creates a backup
first and keeps existing records.

## Install for development

Requires Python 3.12+ with `venv`, Node **24.15+ in the 24.x line** (or 22.22.2+ on the 22 LTS line), and npm.
`frontend/package.json` `engines` holds the range and `.npmrc` enforces it; CI builds on both lines.
The cloud environment was verified with Python 3.12.14 and Node 24.19.0.
Run from the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-dev.lock
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
npm --prefix frontend ci
```

In a managed cloud checkout, use the existing checkout at `/workspace/evlet` and set writable
package caches if the default home directory is read-only:

```bash
export PIP_CACHE_DIR=/workspace/.cache/pip
export npm_config_cache=/workspace/.cache/npm
```

The lockfiles pin development dependencies and preserve package-integrity checks.
Do not regenerate them during routine setup. To intentionally update the Python
lock with `uv` installed, run `uv pip compile pyproject.toml --extra dev --universal
--generate-hashes --output-file requirements-dev.lock`, then rerun validation.
`uv` is only a lock-maintenance tool; ordinary setup uses pip.

## Run the Playground

From the root, start the backend in one terminal:

```bash
.venv/bin/python -m uvicorn examples.playground.app:create_app --factory --host 127.0.0.1 --port 8000
```

In another terminal, start Vite:

```bash
npm --prefix frontend run dev
```

The backend listens on port 8000; Vite listens on port 5173 and proxies `/api`,
`/health` and `/_dev/signin` to it. The launcher runs `examples.playground.app:create_dev_app`,
which adds one-time sign-in links; `create_app` has none. Both bind to loopback. Use your development environment's normal
browser access where supported. Open http://127.0.0.1:5173 for the Evlet UI. Sign-in opens Docs.
The sidebar lists the models with their database-backed screens.
http://127.0.0.1:5173/evlet.html opens the component Library in development.

Create the first administrator account when prompted. Add Editor or Viewer
accounts in Controls at `/controls/users`. Docs opens first; choose a model in the sidebar to create a customer, an invoice referencing it, and a payment
referencing that invoice. Refresh or restart the backend to verify persistence.
The default database is `examples/playground/.data/playground.sqlite3`, ignored
by Git. `EVLET_DATABASE` can select another SQLite file. Each database has its own accounts.
Projects demonstrate child tasks, Start/Complete actions, private attachments, and
a queued **Recalculate progress** action. The launcher starts its worker; with
manual startup, run `.venv/bin/python -m examples.playground.worker` separately.

Check the live workflow from the root:

```bash
curl --fail http://127.0.0.1:8000/health
.venv/bin/python scripts/smoke.py --base-url http://127.0.0.1:5173
```

The smoke check prompts for an existing Admin or Editor account. It creates a
uniquely named customer, invoice, payment, and Project, checks
updates, queries, validation, protected deletes, then removes its own records. Use a disposable database via `EVLET_DATABASE` for validation runs when you
do not want sample records in your working database. It also checks validation,
foreign-key errors, and exact decimal serialization through real HTTP requests.

## Test and build

```bash
.venv/bin/python -m pytest
npm --prefix frontend test
npm --prefix frontend run build
.venv/bin/python -m build --no-isolation
python3 -m venv /tmp/evlet-wheel-check
/tmp/evlet-wheel-check/bin/python -m pip install dist/evlet-*.whl
/tmp/evlet-wheel-check/bin/python -I scripts/check_package.py
/tmp/evlet-wheel-check/bin/python -I scripts/smoke_cli.py
```

The Python suite exercises real SQLite files, validation, rollback, constraints,
concurrent short writes, and full ASGI requests. The frontend suite exercises the Evlet UI framework, its components and the
generated screens in jsdom. Tests substitute HTTP responses and missing
DOM layout APIs. The live smoke check covers the actual server and Vite proxy. Package checks
verify the installed wheel outside the source tree. GitHub Actions runs Python
tests on 3.12 and 3.13, distribution checks, frontend tests/build, and a live API
smoke check. Cloud validation does not establish that remote CI has run.

Build output is in `dist/` and `frontend/dist/`. The frontend build also installs
assets into `evlet/ui/static/` for the Python wheel. After building, the backend
serves the same UI directly at http://127.0.0.1:8000; installed applications need
only Python for ordinary development. `npm --prefix frontend run preview`
serves the production frontend on port 4173 with the same local backend proxy.
This is a development preview, not a deployment recipe.

## Release versions

Follow the version plan in [API stability](../reference/api-stability.md#version-plan): 0.5 is
the feature freeze, so 0.5.x patch releases only fix, polish, speed up and document what exists,
and the public API changes only with the owner's approval. 1.0 comes with the first real users.
Do not bump the minor version for an ordinary release.

Keep main on the next `.dev0` version between releases. To prepare a release,
choose the next unused PyPI version, update `pyproject.toml`, build the frontend,
then build and validate a wheel and source archive from that committed source.
`scripts/release.py` below does the build, the checks, the tag and the upload.
After publishing and verifying the public file hashes and installation, immediately
advance main to the following `.dev0` version. Do not rebuild different source
under an already published version. The starter template's lower bound must name
the first published Evlet version that supports its APIs.

## Publish a release

From a clean checkout of `main` that matches `origin/main`, with the version in `pyproject.toml`
untagged and a `## <version>` section in `CHANGELOG.md`:

```bash
python3 scripts/release.py --dry-run   # build and check only
python3 scripts/release.py             # then tag v<version>, push the tag and upload to PyPI
```

It needs Node 22 or 24 with npm, the `.venv` from [Install for development](#install-for-development)
(its dev lock has `build` and `twine`), and PyPI credentials in `~/.pypirc` or `TWINE_USERNAME` and
`TWINE_PASSWORD`; it never stores or prints them. It refuses a checkout that is not ready, then runs
`npm ci` and `npm run build`, builds the wheel and sdist into a fresh `dist/`, installs the wheel in a
new virtual environment for `check_package.py`, `smoke_cli.py` and `smoke_document.py`, runs
`check_flat_package.py` and `twine check --strict`, and only then tags, pushes the tag and uploads. It
prints one line per step and stops at the first failure with its output. `--dry-run` stops before the tag.

## Documentation

Every page lives under `docs/`, in one of six folders: `start/`, `concepts/`, `guides/`,
`reference/`, `operations/` and `internal/` (this one). [The documentation map](../index.md) and
[llms.txt](../llms.txt) list every page; add a new page to both. One topic per page, one `#`
title, `##` sections, lowercase-hyphenated file names. A fact lives on one page; other pages
link to it. History goes in `CHANGELOG.md`, not in the guides. `evlet docs` serves every
folder but `internal/` offline, and the wheel build copies the same pages.

`tests/docs/test_docs.py` checks that every page is listed, every relative link and anchor
resolves, each page has one title and every Python example parses. When a feature or limit
changes, update the page that owns it and verify documented commands in a fresh disposable
environment.

## Release installer check

Before each release, audit the runtime/optional locks against current advisories,
deduplicate aliases, and record the affected environment. Refresh pins and hashes when
necessary; do not weaken the dependency hash checks or application-install trust prompts.

## Read next

- [Architecture](architecture.md) and [package layers](package-layers.md).
- [Testing Evlet](testing.md): how the suite is laid out and kept fast.
- The [specification](specification.md) and the [agent instructions](../../AGENTS.md).
- [API stability](../reference/api-stability.md) before changing anything public.
