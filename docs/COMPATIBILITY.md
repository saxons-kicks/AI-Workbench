# Compatibility, Schema, and Migration Contract

## CLI & Python Floor
- **Python:** `>=3.10` (tested on Windows Python 3.10+ and 3.14; CI configured for Windows and Ubuntu across 3.10, 3.12, 3.14).
- **Mandatory runtime dependency:** `PyYAML>=6.0.3,<7`.
- **Optional extras:** `forge-workbench[semantic]` (`sqlite-vec`, `fastembed`) is strictly opt-in; core commands fall back to stdlib `sqlite3` FTS5 or deterministic heuristics when absent.
- **Private home:** `~/.forge-workbench` by default; existing data under `~/.ai-workbench-hub` is copied on first use when the new home is absent. `FORGE_WORKBENCH_HOME` and explicit `--home` select a location without automatic copying. See [data migration](DATA-MIGRATION.md).

### Windows candidate matrix

The pre-rebrand `ai-workbench` 0.4.0rc1 candidate was verified on Windows 11 x64 (build 26300) with PyYAML 6.0.4 on 2026-11-28. These results do not certify the `forge-workbench` distribution.

| Python | Unit suite | Offline wheel and source verification | Installed managed lifecycle |
| --- | ---: | --- | --- |
| 3.10.22 | 238 passed | Passed | Passed |
| 3.12.10 | 238 passed | Passed | Passed |
| 3.14.6 | 238 passed | Passed | Passed |

The full unit suite runs from source in isolated environments. The package verifier separately installs the same candidate wheel offline with the corresponding Windows PyYAML wheel and checks the loaded package version. It runs bootstrap, resume, profile update and managed removal, and checks that modified skills, private handoffs and the catalog survive the managed lifecycle.

This matrix covers the Workbench CLI. See [Agent compatibility](AGENTS.md) for hosted model and runtime discovery evidence. CI is configured for Ubuntu as well as Windows. Record hosted runs separately from the Windows workbench checks.

## Private State Schema (`.ai-workbench/state.json`)
- **Current version:** `schema_version: 2`.
- **Backward migration:** Unversioned legacy state files migrate non-destructively into `legacy_observation`; `schema_version: 1` migrates to `2` preserving `tasks`, `decisions`, `resources`, and `rejections`.
- **Forward safety:** Corrupt JSON, symlinked state files, or unsupported future `schema_version` values fail closed before overwriting `state.json` or `CONTEXT.md`.
- **Bounded history:** `history` retains at most 10 snapshots; `validation_history` retains at most 10 runs.
- Resource records accept an optional non-empty `goal` for comparing recommendation tasks. Existing records without `goal` remain valid and can influence tasks that match the saved resource. The ranking reads only current records.

## Managed-File Manifest (`.ai-workbench/managed-files.json`)
- **Current version:** `schema_version: 1`.
- **Ownership & rollback:** Every `init` and `managed remove` operation is journaled in `.ai-workbench/managed-files.transaction` with preimage backups. Modified user files and conflicting unmanifested files are preserved, never overwritten or deleted.

## Deprecation Policy
- Pre-1.0 (`0.x.y`): additive CLI flags and optional schema fields are introduced without breaking existing consumers; breaking schema changes require an explicit migration path.
- Post-1.0: incompatible CLI, schema, or manifest changes require a major version increment.
