# Compatibility and upgrades

PyIBQuant 0.x is a pre-1.0 series. Pin the package version or Git commit for each
study and paper run. Record the Python version, input fingerprints, strategy
version, execution settings and settlement policy alongside the results.

## Public interfaces

- **Python.** The package exports in `pyibquant.__all__` and documented
  imports, call signatures and result fields in the [data](API.md),
  [research](RESEARCH.md) and [paper](PAPER_TRADING.md) references are public.
  Import specialized functions from their documented modules. Underscore
  names, incidental imports and test helpers are internal.
- **Command line.** The `pyibquant` entry point and `python -m pyibquant`
  share the same commands. Use `chart`, `cache inspect`, `cache clear`,
  `paper preflight` and `paper status` with their documented options.
  Use `--help` to inspect arguments. Check the exit status for success.
  Human-readable messages, HTML layout and scripts under `examples/` may change.
- **Optional features.** A base install supports offline research. SDK,
  browser, cache and data-provider integrations have separate prerequisites.
  Preview and experimental interfaces can change during development.

## Release rules

| Release | Compatibility commitment |
|---|---|
| Development or prerelease | Pin the exact build. Interfaces and files can change between builds. |
| Patch | Preserve documented calls, defaults, flags and readable formats. Document any bug fix that changes numerical results. |
| Minor before 1.0 | Prefer additions. For incompatible changes, publish upgrade steps and identify affected files in the changelog. |
| Stable 1.0 onward | Reserve breaking public changes for major versions. Announce deprecations at least one minor release before removal. |

Add optional parameters with defaults and support existing calls. Consumers
of result JSON should ignore unfamiliar fields. A change to field meaning,
timing, units or required inputs counts as a breaking change. Safety fixes
may block previously accepted paper actions immediately. Document the reason
and recovery steps. Upgrades must never enable order transmission.

## Saved data and migration

Package versions and file versions are independent. Current formats use
version 1. Check the format marker before deciding whether migration is needed.

| Artifact | Marker | Upgrade check |
|---|---|---|
| Bar dataset or collection | `pyibquant.bars` or `pyibquant.collection` and `version` | Load with the public reader. Verify fingerprints, timestamps, labels, row counts and provenance. |
| CSV with metadata | `pyibquant.bars.csv` and `version` in the sidecar | Keep CSV bytes and sidecar together. Plain CSV alone cannot establish original provenance. |
| Paper profile | `version` | Load with `PaperProfile.load`. Review limits, account, client IDs and journal path. Relative paths resolve from the profile directory. |
| Trading journal | SQLite `user_version` | Preserve the entire event history, including order identities, commissions and the original funding policy. |
| Runner checkpoint | `version` in the journal event | Restore paused with the same strategy identity and settings. Runs without a recoverable checkpoint are report-only. |
| Research result JSON | `schema_version` | Keep the inputs and settings needed to rerun. A result export cannot restore a runner. |

1. Stop writers. Preserve originals and make a consistent SQLite backup with
   the SQLite backup API. Keep account data private.
2. Test the new release on copies. For paper profiles, point the copy at the
   copied journal. Inspect locally with `python -m pyibquant paper status --profile PATH`.
3. If a reader rejects a version, keep the original intact. Use the writer's
   release to export or follow the specific migration instructions in the
   [changelog](https://github.com/RenormalizationTech/PyIBQuant/blob/main/CHANGELOG.md).
   Never edit a version number, digest or order record to force acceptance.
4. Compare results before switching. For paper runs, follow
   [restart recovery](WORKFLOWS.md#restart-recovery) and reconcile before
   explicit resume. If new orders occurred, reconcile their history before
   any rollback. A stale backup can omit fills and consume the wrong budget.
