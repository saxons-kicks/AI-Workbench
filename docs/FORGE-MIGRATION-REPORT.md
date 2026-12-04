# Forge Workbench migration report

## Phase 1 — favorites, Stars, and catalog experience

The existing private catalog imported bookmarks and the account's GitHub starred repositories. Its numeric `stars` field represents GitHub's public `stargazers_count`; it is not a personal rating. Phase 1 added a separate private favorites store for project directories, resources/tools, and capability registry entries. `favorite add|remove|list|open` supports idempotent updates, categories, kind/category filters, title/date sorting, JSON output, and direct shortcuts. The offline catalog marks saved resources, filters favorites and minimum GitHub Star counts, sorts by public Stars, and reports empty results. Its default private HTML file refreshes after favorite changes and successful syncs; custom report paths are explicit snapshots. Missing/invalid GitHub counts no longer replace a known value with zero. See [Phase 1 technical report](PHASE1-REPORT.md).

## Phase 2 — package and identity

The distribution is `forge-workbench` at the existing `0.4.0rc1` version, the import package is `forge_workbench`, and the primary command is `forge-workbench`. The former `aiwh` package and command remain optional compatibility aliases. Packaging maps the capability assets to `forge_workbench.capabilities`; the wheel/sdist verifier checks source bytes, the installed import and CLI, declared dependencies, and absence of the unrelated `ai-workbench` distribution in an isolated environment. CI and release workflows, PowerShell wrappers, current documentation, generated references, agent instructions, and active skill/role text use the new identity.

The new default private home is `~/.forge-workbench`. On first use with no explicit home, an existing `~/.ai-workbench-hub` is copied without overwriting the source; an existing destination is never merged or overwritten. `FORGE_WORKBENCH_HOME` takes priority over the legacy `AIWH_HOME`, and `--home` remains explicit. Project `.ai-workbench/` state, managed-file markers, transaction journals, and schema identifiers remain at their stable paths so existing projects and interrupted transaction recovery continue to work. [DATA-MIGRATION.md](DATA-MIGRATION.md) records conflict handling and rollback.

## Validation evidence

| Gate | Before migration | After migration |
| --- | --- | --- |
| Unit suite, Windows Python 3.14.6 | 246 passed after Phase 1 | 257 run: 256 passed, one symlink test skipped because Windows denied symlink creation |
| Unit suite, Windows Python 3.12.10 | 246 passed after Phase 1 in a clean venv | 257 run: 256 passed, one symlink test skipped in a clean editable-install venv |
| Editable install | `ai-workbench` 0.4.0rc1 | `forge-workbench` 0.4.0rc1 |
| CLI/import | `aiwh` | `forge-workbench --help`, `import forge_workbench`, and 28 module imports passed |
| Clean environment | — | `pip show forge-workbench`, `pip check`, installed CLI, and tests passed; no `ai-workbench` distribution present |
| Distribution | — | Wheel and sdist built; isolated wheelhouse verifier passed with 172 payload files and installed lifecycle smoke |
| Static/project checks | Strict skill lint, references check, and handoff lint passed | The same checks, `forge-workbench doctor`, and `git diff --check` passed |

The development interpreter's `pip check` reports a pre-existing `frida-tools`/`websockets` mismatch outside this project; the clean environment passes. Python 3.10 is configured in CI but was not available for a local post-migration run. Commit status is reported with the delivery; no tag or release was created.

## Files and architecture

The main code moved from `src/aiwh/` to `src/forge_workbench/`; `src/aiwh/` now contains only the compatibility import and module launcher. `src/forge_workbench/favorites.py` adds private favorites. `core.py` adds safe home migration and correct GitHub Star handling; `html_report.py` adds catalog controls; `cli.py` wires the new commands and home selection. `pyproject.toml`, `scripts/Verify-Package.py`, PowerShell wrappers, CI/release workflows, tests, and current documentation carry the package migration. The local catalog remains independent of the curated public reference catalog and of project continuity state.

## Install and rollback

From the repository root, run `python -m pip install -e .`, then `forge-workbench --help`, `python -m pip show forge-workbench`, and `python -m pip check`. For a clean check, use a fresh virtual environment. Reinstall the previous distribution in a separate environment to roll back; the legacy private home and project state are retained. To read the current copied home from the old CLI, set its `AIWH_HOME` to `~/.forge-workbench`.
