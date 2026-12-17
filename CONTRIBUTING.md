# Contributing to PyIBQuant

User installation and workflows are in the [documentation](docs/README.md).
This page covers source changes and documentation maintenance.

## Development setup and checks

```sh
python -m pip install -e '.[dev]'
python -m pytest -q
ruff check src examples tests
mypy
```

CI runs pytest on Python 3.11 and 3.14 with only the development dependencies
installed. Ruff and mypy run once on Python 3.11. The documentation workflow
also uses Python 3.11. Use `python -m pytest -q -rs` to see which optional
tests were skipped. The offline suite never connects to a broker or sends orders.

For IBKR adapter changes, also run the suite with the
[official TWS Python SDK](docs/QUICKSTART.md#4-connect-to-ibkr-for-a-small-historical-request)
installed. Those tests use the SDK locally and require no TWS session.
Keep the base package importable without the SDK.

The `tests/live_*.py` and `tests/browser_*.py` programs are manually invoked
integration harnesses. Read their source and `--help` before running; some live
checks intentionally send bounded paper orders. Do not run them as part of a
generic CI job or documentation build. Keep observation, paper execution and
synthetic fills clearly separated.

## Compatibility review

Check the [compatibility policy](docs/COMPATIBILITY.md) before changing public
calls, CLI flags, defaults or saved formats. Retain a regression test for the
previous behavior. For a format change, test a file from the previous writer
and an unsupported version. Document migration and rollback in the changelog.

## Source layout

- `src/pyibquant/`: public containers, market entry point and research APIs
- `src/pyibquant/data/`: historical requests, optional providers and cache
- `src/pyibquant/trading/`: paper adapters, funding, journals and runner lifecycle
- `src/pyibquant/visualization/`: chart viewer, read-only live dashboard and HTML reports
- `examples/`: standalone programs with CLI arguments
- `tests/`: offline unit/regression tests and explicit integration harnesses
- `docs/`: user-facing website source
- `contributing/`: architecture, roadmap and documentation maintenance

See [Architecture and roadmap](contributing/ARCHITECTURE.md) for design
constraints and open work.

## Documentation

Use the [authoring and GitHub Pages guide](contributing/DOCUMENTATION.md).
Keep developer infrastructure, private session notes and publication reviews out
of the user website. Examples should state prerequisites, units, saved artifacts
and expected behavior; use synthetic data for deterministic assertions.

```sh
python -m pip install -e '.[docs]'
python -m mkdocs serve
python -m mkdocs build --strict
```

## Packaging

```sh
python tests/build_check.py
```

This builds from a curated temporary copy, inspects the source archive/wheel,
installs the wheel in an isolated SDK-free environment and runs smoke checks.
Outputs go under ignored `dist/`. Build fresh artifacts for each release; do not
publish old local archives, which may contain superseded documentation.

## Public source hygiene

Do not commit credentials, real account numbers, account journals/reports,
personal session P&L, actual recovery IDs or machine-specific paths. Use
placeholders for public examples and keep account-specific profiles in `charts/`.
Local integration evidence is not a substitute for reproducible tests.

Before a public release, inspect the prospective tracked files, Git history,
commit metadata, release attachments and CI artifacts. `.gitignore` does not
remove content already committed or included in previously built archives.
