# Forge Workbench

**Local-first project bootstrap, cross-session continuity, and capability intelligence for coding agents.**

Forge Workbench is an independent, offline-capable CLI and curated capability library. Install the `forge-workbench` distribution, import `forge_workbench`, and run the `forge-workbench` command. It equips projects with portable skills, role templates, explainable recommendations, revision-bound handoffs, and a private local resource hub—without mandatory paid providers, background daemons, or automatic execution of third-party code.

---

## Key Capabilities

- **Transactional Project Bootstrap (`forge-workbench init`, `forge-workbench managed remove`):** Detects project technology or composes explicit `--area` / `--profile` selections, installs validated skills into agent-specific directories, preserves existing instructions (`AGENTS.md` / `CLAUDE.md`), and tracks every owned file in `.ai-workbench/managed-files.json` with SHA-256 hashes and rollback journaling.
- **Durable Cross-Session Continuity (`forge-workbench resume`, `forge-workbench handoff ...`):** Scans local Git state, recent commits, test indicators, and up to 60 documented pending items without executing project code. Maintains `.ai-workbench/state.json` (schema v2, up to 10 snapshots with session deltas), `depends_on` task dependencies, single-owner claims (`handoff claim`), drift checks (`handoff check`), state linting (`handoff lint`), self-contained execution plans (`handoff plan`), and exports (`json`, compact `toon`, `markdown`, `claude-memory`, `wiki`, `slides`).
- **Explicit CLI State Management (`forge-workbench handoff decide | reject | feedback | task`):** Record approved or retracted decisions, rejected findings, resource usefulness feedback, and task status/blockers/dependencies directly from the CLI without hand-editing JSON.
- **Supervised Validation Evidence (`forge-workbench validate`):** Previews the validation command, working directory, timeout, and revision by default; executes only with `--approve`, redacts common credential patterns, bounds output, and marks evidence `stale` when `HEAD` moves or the working tree changes.
- **Contextual Resource Intelligence (`forge-workbench recommend`, `forge-workbench game-port`):** Routes across **27** capability areas, ranks saved resources for the current task, and explains how project feedback affected the ranking. Includes a curated shortlist, an MCP Advisor, and triage across **16** game-porting platforms.
- **Curated Reference & Private Resource Hub (`forge-workbench sync`, `forge-workbench curate`, `forge-workbench search`, `forge-workbench report`):** Indexes GitHub stars (`gh` CLI), Chromium bookmarks, and Netscape HTML into a private home catalog (`~/.forge-workbench`). Includes **686** curated public references with risk labels, **SQLite FTS5** local search (upgradable to hybrid vector + BM25 RRF via `.[semantic]`), and a paginated offline HTML explorer (`report --html`).
- **Personal Favorites (`forge-workbench favorite`):** Save project paths, catalog resources/tools, and capability registry entries in a private, persistent list with categories, filters, and direct open shortcuts. Favorites are independent of GitHub's public repository Star counts.
- **Clean-Room & Artifact Triage (`forge-workbench inspect`, `forge-workbench spec check`, `forge-workbench cleanroom init`):** Identifies native/managed/Electron/Web/APK/game binaries, checks behavior-only specs for decompiler/address leaks, and scaffolds a two-room (`lab/` + `clean/`) workspace with firewalled devcontainer templates.
- **Skill Quality & Imports (`forge-workbench skills lint`, `forge-workbench skills import`):** Validates **55** canonical skills (passing `--strict` with 0 findings), estimates context-token cost on `init`, and imports local third-party skills with provenance tracking and script exclusion by default.

---

## Quick Start (Windows 11 / Python 3.10+)

Requirements: Python 3.10+, PyYAML 6.0.3+ (`<7`). Optional: `git`, `gh` CLI (for GitHub stars and `catalog check`), and Ollama (for local LLM workflows).

```powershell
# Core installation (local-first, PyYAML only)
py -m pip install -e .

# Optional: enable local hybrid semantic search (sqlite-vec + FastEmbed ONNX)
py -m pip install -e ".[semantic]"

# Optional: Markdown conversion of PDF/Office/HTML for forge-workbench docs + search (markitdown)
py -m pip install -e ".[ingest]"

# Verify installation, catalogs, local tools, and hardware/Ollama tiers
forge-workbench doctor --hardware

# Confirm the installed distribution and import
py -m pip show forge-workbench
py -c "import forge_workbench; print(forge_workbench.__version__)"
```

Existing private catalogs are copied from `~/.ai-workbench-hub` to `~/.forge-workbench` on first use when the new home is absent; the old files remain available. Existing project `.ai-workbench/` state and managed-file ownership stay in place for compatibility. `FORGE_WORKBENCH_HOME`, legacy `AIWH_HOME`, and `--home` select an explicit home. See [private data migration](docs/DATA-MIGRATION.md) for conflicts and rollback.

### Common Workflows

```powershell
# 1. Inspect a project without modifying anything
forge-workbench audit .
forge-workbench recommend . --goal "Build a React dashboard with Playwright tests"

# 2. Preview and apply portable skills & instructions
forge-workbench init . --agent all --area frontend --area qa-testing --dry-run
forge-workbench init . --agent all --area frontend --area qa-testing

# 3. Generate continuity handoff & pick the next unblocked task
forge-workbench resume .
forge-workbench handoff plan . --output .ai-workbench/NEXT_PLAN.md
forge-workbench handoff claim RM-010 --by codex

# 4. Run explicitly approved validation and store revision-bound evidence
forge-workbench validate .
forge-workbench validate . --approve

# 5. Search private catalog & curated public references offline
forge-workbench search "clean room" --source references

# 6. Save shortcuts and browse public GitHub popularity separately
forge-workbench favorite add project C:\projetos\my-project --category Active
forge-workbench favorite add resource https://github.com/owner/repo --category Tools
forge-workbench favorite add skill wb-repo-intake
forge-workbench favorite add area frontend --category Work
forge-workbench favorite list --category Tools
forge-workbench favorite open resource https://github.com/owner/repo
forge-workbench report --html
```

### Improve task recommendations with feedback

Describe the task and name any tools it uses. Workbench shows up to five matches from the private catalog, with the terms that matched each resource. After using a suggestion, copy its `id` from `task_resources` in the JSON output and record whether it helped.

For screenshot tasks, either `capturas de tela` or `screenshots` can find the same resources. Explanations show the wording found in the catalog.

```powershell
# Create private project state if this is the first handoff
forge-workbench resume .

# Find the resource ID, then record the outcome after trying it
forge-workbench recommend . --goal "Compare Playwright screenshots" --json
forge-workbench handoff feedback . --id RESOURCE_ID --selection selected --usefulness useful --rationale "Helped isolate screenshot differences" --goal "Compare Playwright screenshots"

# Compare the feedback-aware and relevance-only rankings
forge-workbench recommend . --goal "Investigate Playwright screenshot differences"
forge-workbench recommend . --goal "Investigate Playwright screenshot differences" --no-feedback
```

Useful feedback from this project adds a 20% score bonus to relevant resources for similar tasks. Older records without a saved goal still work when the resource matches the current task. The explanation shows the bonus and positions before and after feedback. The `feedback` object in `--json` provides the same comparison. Re-record the same resource ID as `not_useful` to remove its bonus. Keep `.ai-workbench/` and redirected recommendation output out of Git.

### Refresh the private resource catalog

```powershell
forge-workbench sync --github --browser-auto --dry-run
forge-workbench sync --github --browser-auto
forge-workbench sync --status
forge-workbench curate --last-new
```

`--browser-auto` checks standard Chrome, Edge, and Brave profiles on Windows.
For another browser or a custom profile, pass `--html PATH` with an exported bookmarks file, or `--browser-json PATH` with a Chromium `Bookmarks` file.
`curate --last-new` reads the most recent batch that added entries and filters out known references and private rejections. Review candidates individually before adding them to the public reference catalog. Keep exports and curation reports outside Git.

`sync --status` shows the last successful import and unique counts by source. A dry run leaves that history intact. If some sources fail, the command saves successful imports and exits with code `1`. If no requested source succeeds, it exits with code `2`. Previously imported resources are retained, including when a source returns an empty list. Older catalogs start collecting source history on their next saved import.

For public references, `forge-workbench references --json` includes compatibility evidence and license sources where available. Use `forge-workbench references --missing-evidence` for the review queue. Maintainers can record a requirement with `forge-workbench curate --review ID --compatibility CLAIM --compatibility-source URL` and attach the official license using `--license NAME --license-source URL`. The [reference catalog](docs/REFERENCES.md#upstream-compatibility-evidence) distinguishes documented requirements from local runtime verification.

---

## CLI Reference

Global option: `--home PATH` (overrides `~/.forge-workbench`) precedes the subcommand.

| Command | Purpose |
| --- | --- |
| `init` | Install/update selected skills and managed instructions (`--dry-run`, `--area`, `--auto-areas`, `--exclude-skill`) |
| `managed remove` | Remove only hash-verified Workbench-owned files and blocks; preserves user edits (`--dry-run`) |
| `resume` | Refresh `.ai-workbench/CONTEXT.md` and bounded `state.json` v2 history (`--dry-run`) |
| `audit` | Print observed local project state as JSON without writes |
| `validate` | Preview or (`--approve`) execute a validation command with secret redaction and revision-bound evidence |
| `handoff plan \| check \| lint \| claim \| export` | Execution plans (`depends_on`-aware), HEAD drift checks, state lint, task claims, and exports (`json`, compact `toon`, `markdown`, `claude-memory`, `wiki`, `slides`) |
| `handoff decide \| reject \| feedback \| task` | Record approved/retracted decisions, rejected findings, resource feedback, and task status/blockers/dependencies |
| `areas` / `profiles` / `capabilities` | List the 27 composable areas, 29 technical profiles, 55 skills, and 21 agent role templates |
| `recommend` | Project plan, curated shortlist and MCP Advisor. `--goal` adds private catalog matches with project feedback. Use `--no-feedback` to compare and `--json` for scores and IDs. |
| `search` | Local SQLite FTS5 (`unicode61` diacritics-insensitive, auto-reindexing, URL deduplication, AND-first BM25; or hybrid `sqlite-vec` + `fastembed` RRF) search across private catalog, references (with optional local overlay), skills, docs, and handoffs |
| `sync` / `curate` / `attach` / `report` | Read-only ingestion (`gh` stars, Chromium/HTML bookmarks with `last_seen`/`active_sources` tracking; account-specific and credential-bearing URLs are dropped or redacted), candidate triage with `curate --draft-decisions`/`--accept`/`--reject`/`--decisions` (rejections stay private), project attachment, and offline HTML view (`--html` with Active/Historical filter and Copy favorite CLI shortcuts) |
| `favorite add \| remove \| list \| open` | Save, browse, and open private project/resource/capability shortcuts; list by kind/category and sort by title or date. `report --html` marks favorited catalog resources and supports favorite categories and GitHub Star filters. |
| `references` / `catalog check` | Filter 686 curated public references (`--area`, `--category`, `--risk`, `--unreviewed`, `--include-local`), export/prune high-risk categories to private `~/.forge-workbench/local-references.json` (`--export-local [--prune]`), regenerate `docs/REFERENCES.md` (`--write`/`--check`), or check GitHub freshness in GraphQL batches |
| `skills lint \| import` | Lint skills (`--strict` exits 1 on findings) or import local skills with provenance (`--dry-run`) |
| `mcp plan \| serve` | Preview MCP config for `claude`, `codex`, `hermes`, or `generic` (`--apply` writes manifest-owned Claude `.mcp.json`), or run a local read-only MCP stdio server (`mcp serve`) |
| `inspect` / `spec check` / `cleanroom init` | Binary/app identification, behavior-only spec leak check, and two-room clean-room scaffolding |
| `game-port` | Triage game binaries/platforms (`--binary`, `--platform`, `--track`, `--save`) |
| `global-integration` | Opt-in managed global instruction block for `codex`, `claude`, or `antigravity` (`--apply`, `--disable`) |
| `doctor` | Validate all catalogs, detect executables (`git`, `gh`, `codex`, `claude`, `hermes`, `rea`, `java`, `Ghidra`), probe `--hardware`, and report offline token usage from local Claude Code logs vs. installed skill cost (`--usage`, counts only) |

---

## Supported Agent Adapters

| Agent | Instruction File | Skill Directory | Notes |
| --- | --- | --- | --- |
| Codex | `AGENTS.md` | `.agents/skills/` | Synthetic contract tested |
| Claude Code | `CLAUDE.md` (+ `AGENTS.md` pointer) | `.claude/skills/` | Supports `mcp plan --apply` |
| Google Antigravity | `AGENTS.md` | `.agents/skills/` | Shared workspace rules + skills |
| Hermes Agent | `AGENTS.md` | `.agents/skills/` | Requires explicit repo trust in Hermes |
| OpenClaude | `AGENTS.md` | `.openclaude/skills/` | Role templates remain reference-only |

> All five skill-path mappings have file-level checks. Codex followed project rules and loaded a project skill in a hosted Windows test. Claude Code discovery and prompt assembly were verified locally. See the [adapter evidence](docs/AGENTS.md#evidence-levels) for versions and remaining checks.

---

## Safety, Privacy & Architecture

- **Private by default:** `.ai-workbench/` is gitignored by `init`/`attach`; personal catalogs (`~/.forge-workbench/catalog.json`, `catalog.db`, `favorites.json`, and optional `local-references.json`) never enter repositories.
- **Untrusted external data:** Bookmarks, starred repositories, and imported skills are treated as untrusted data—never automatically cloned, installed, or executed.
- **Transactional ownership:** `init` and `managed remove` use a preimage backup journal (`.ai-workbench/managed-files.transaction`) and atomic file replacement. Modified files are flagged as conflicts and preserved.
- **Core modules:** [cli.py](src/forge_workbench/cli.py) + [cli_sync.py](src/forge_workbench/cli_sync.py) / [cli_catalog.py](src/forge_workbench/cli_catalog.py) / [cli_handoff.py](src/forge_workbench/cli_handoff.py) / [cli_project.py](src/forge_workbench/cli_project.py), [workbench.py](src/forge_workbench/workbench.py) (bootstrap & registry), [manifest.py](src/forge_workbench/manifest.py) (SHA-256 transactions), [continuity.py](src/forge_workbench/continuity.py) (state v2 & snapshots), [handoff_plan.py](src/forge_workbench/handoff_plan.py) / [handoff_checks.py](src/forge_workbench/handoff_checks.py) / [handoff_export.py](src/forge_workbench/handoff_export.py), [validate.py](src/forge_workbench/validate.py), [areas.py](src/forge_workbench/areas.py), [core.py](src/forge_workbench/core.py), [references.py](src/forge_workbench/references.py), [semantic.py](src/forge_workbench/semantic.py), [runtime_probe.py](src/forge_workbench/runtime_probe.py), [skilltools.py](src/forge_workbench/skilltools.py), [mcp_plan.py](src/forge_workbench/mcp_plan.py) / [mcp_server.py](src/forge_workbench/mcp_server.py), [cleanroom.py](src/forge_workbench/cleanroom.py), [artifact.py](src/forge_workbench/artifact.py), [game_porting.py](src/forge_workbench/game_porting.py), and [html_report.py](src/forge_workbench/html_report.py).

---

## Validation & Distribution Checks

```powershell
# Run the full test suite
python -m unittest discover -s tests -v

# Strict quality & consistency checks
forge-workbench skills lint --strict
forge-workbench references --check
forge-workbench handoff lint .
```

Build and verify offline wheel/sdist packages:

```powershell
python -m build --outdir dist
$wheel = (Get-ChildItem dist/*.whl).FullName
$sdist = (Get-ChildItem dist/*.tar.gz).FullName
python scripts/Verify-Package.py --wheel $wheel --sdist $sdist --wheelhouse .package-wheels
```

See [Architecture](docs/ARCHITECTURE.md), [Roadmap](docs/ROADMAP.md), [Agent Compatibility](docs/AGENTS.md), [References](docs/REFERENCES.md), [Game Porting](docs/GAME_PORTING.md), [Security](SECURITY.md), and [Contributing](CONTRIBUTING.md).
