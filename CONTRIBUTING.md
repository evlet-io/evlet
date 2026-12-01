# Contributing

The contributor guide is [docs/internal/contributing.md](docs/internal/contributing.md): a source
checkout, the Playground, tests, builds and releases. Read [AGENTS.md](AGENTS.md) for the project
rules and [docs/internal/testing.md](docs/internal/testing.md) for the test suite.

## Release

```bash
python3 scripts/release.py --dry-run   # build and check only
python3 scripts/release.py             # build, check, tag, push the tag, upload to PyPI
```

Run it from a clean, up-to-date checkout of `main`. It needs Node 22 or 24, the `.venv` set up as in
[Install for development](docs/internal/contributing.md#install-for-development), and PyPI credentials
in `~/.pypirc` or `TWINE_USERNAME` and `TWINE_PASSWORD`. Details: [Publish a release](docs/internal/contributing.md#publish-a-release).
