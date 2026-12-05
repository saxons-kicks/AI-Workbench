# Changelog

## Unreleased (0.4.0rc2)

Version `0.4.0rc2` replaces the `0.4.0rc1` identifier, which was already used by the earlier `ai-workbench` candidate.

- Audit hardening (packaging, CI and registry; other audit fixes are listed by their own areas):
  - Security-related fixes in this release cycle cover URL redaction, junction/symlink escape checks, the secret scanner, MCP server robustness and file locking.
  - Release workflow split into a read-only `verify` job (no persisted credentials; Windows and Linux build, tests and package verification) and a `release` job in the `release` environment that checks the tag commit is on `main`, verifies SHA-256 checksums, attests build provenance and uploads the verified wheel, sdist and `SHA256SUMS`. The tag gate moved to `scripts/check_release_tag.py` with unit tests. Third-party actions are pinned to commit SHAs and Dependabot updates them weekly. CI no longer runs twice per push and cancels superseded runs.
  - MCP catalog: npx launch commands pinned to exact versions with `-y` (no `@latest`); every entry has a `risk` list that `mcp plan` prints; CodeGraph launches per project through `npx` instead of a global install; README lists CodeGraph and Serena.
  - `aiwh` is now a true alias of `forge_workbench` (one module object per module, no double loading).
  - Tests: hermetic Git configuration, standalone-runnable modules, mocked hardware/semantic probes, tolerant ranking thresholds, Windows-safe validation commands, and registry/changelog/taxonomy consistency checks.
  - Packaging: source distribution now includes `docs/REFERENCES.md`, `CHANGELOG.md` and the release-tag script; package metadata gains readme, author, URLs and classifiers.
  - Scripts: `New-Project.ps1` accepts several profiles (`-Profiles`, alias `-Profile`); `Install-Windows.ps1` reports the interpreter, warns about a legacy `ai-workbench` install or a foreign editable checkout and offers `-Venv`; the legacy wrapper is in English and points to `New-Project.ps1`; the clean-room `run-team.ps1` template checks exit codes and swaps the rebuild folder only after a successful copy.
- Renamed the distribution, import package, and primary CLI to `forge-workbench`, `forge_workbench`, and `forge-workbench` (originally numbered `0.4.0rc1`). The `aiwh` import and command remain compatibility aliases; the new distribution does not require the similarly named PyPI package.
- Added private project/resource/capability favorites with category filters, idempotent updates, direct open shortcuts, and synchronized default offline catalog indicators. GitHub Star counts remain separate and now distinguish missing values from zero, with popularity sorting and filtering in the HTML report.
- Added first-use copying from the legacy private home to `~/.forge-workbench`, retaining the original data. Project `.ai-workbench/` state and managed markers remain stable for compatibility; migration and rollback are documented.

## 0.4.0rc1 — 2026-11-28

Candidate for offline review.

- Workbench-generated `CLAUDE.md` now imports the shared project `AGENTS.md` while retaining Claude-specific instructions.
- Public reference reviews can link separately to the official license. `aiwh references --missing-evidence` lists remaining items. Recorded compatibility and license sources for ten public references.
- Project bootstrap and skill import preserve existing instruction and ignore file bytes when appending managed blocks. Removal restores the original instruction content, including Windows line endings, and keeps the Git ignore rule for private handoffs and state.
- Curated references can include a dated compatibility claim with a public upstream source. `aiwh curate --review` records it and the curated recommendation shortlist displays it.
- `aiwh sync --status` shows successful import counts by source. Sync saves successful imports when another file or source is unavailable and reports a partial exit status. Catalog writes now use atomic replacement under a per-catalog lock.
- Task ranking recognizes `capturas de tela` and `screenshots` as equivalent, while keeping the catalog wording in the explanation. Added a reproducible offline ranking benchmark and a recommendation-feedback smoke check for the installed package.
- `aiwh recommend --goal` ranks saved catalog resources for a task and explains the matched metadata. Explicit useful project feedback can raise a matching resource's score, with its original and new rank shown in the explanation. `aiwh handoff feedback --goal` records optional task context, and `aiwh recommend --no-feedback` shows the relevance-only ranking.

- Token economy (ideas from curated markitdown, toon, caveman/rtk/headroom, ccusage, codegraph/serena): optional `[ingest]` extra adds a `markitdown` backend to `aiwh docs`/`search`; `aiwh handoff export --format toon` writes `handoff.toon` with a stdlib TOON encoder (`toon.py`, ~20% smaller than JSON); new canonical skill `wb-concise-output`; `aiwh doctor --usage [--since] [--usage-root]` aggregates token counts from local Claude Code transcripts offline (`usage.py`, no message content, no network) and compares them with installed skill cost; `codegraph` and `serena` added to the MCP catalog and the `ai-automation` area (preview only; setup notes flag agent-config hooks and GPL-3.0).
- Architecture & Quality: modularized `src/aiwh/workbench.py` into `manifest.py` (SHA-256 transactions) and `continuity.py` (state schema v2 & snapshots) with full re-export compatibility; unified `core.project_profile()` with `areas.resolve_areas()` and standardized `attach()` `RESOURCES.md` in English; refactored 22 generic skills so `aiwh skills lint --strict` passes with 0 findings across all 54 skills (including the new `inflated-prose` check).
- Roadmap RM-009 to RM-012, RM-014 to RM-016, RM-018, RM-019, RM-022: added `depends_on` task dependencies, `aiwh handoff decide|reject|feedback|task|hypothesis` CLI state commands, `aiwh validate` (`--approve`, secret redaction, timeout, revision-bound stale detection), `shortlist` + `mcp_advisor` + `skill_advisor` + `negative_keywords` + `AreaBenchmarkTests` in `areas.py`, `aiwh init --preset minimal|standard|cleanroom`, dated adapter matrix in `docs/AGENTS.md`, `UpgradeRehearsalTests`, and `docs/COMPATIBILITY.md`.
- Self-Evolution Backlog AE-01 to AE-12: added `aiwh map` (`project_map.py`), `--max-tokens` compaction on `resume` and `handoff plan`, `aiwh search` (`semantic.py` with SQLite FTS5 BM25 + optional `[semantic]` `sqlite-vec`/`fastembed` RRF across catalog, references, skills, and handoffs), `aiwh doctor --hardware` (`runtime_probe.py`), `aiwh curate --enrich` (opt-in local Ollama structured outputs), `aiwh audit --security` (`security_audit.py`), `aiwh cleanroom init --mode incremental-rewrite`, `aiwh handoff export --format slides`, SVG chart + pagination + `/` keyboard accessibility in `html_report.py`, and updated `wb-video-pipeline` + `README.md`.
- References: curated 19 newly reviewed public entries (498 total, 26 reviewed) across agent tooling, security, desktop, gaming, rebuild stack, LLM gateways, and local TTS/video; regenerated `docs/REFERENCES.md`.

- Fixes: `aiwh sync --show-new` without sources lists the last batch that added items (bounded `sync_history` in the private catalog; `report --since last` uses it, so a no-op sync no longer hides the previous batch); `curate` matches GitHub URL variants (`.git`, `/tree/`, `/blob/`, `www`, http) through `repo_key` and tells "no source" from "0 items"; titles and link targets are sanitized in generated Markdown; `attach` preserves CRLF/LF in `AGENTS.md` and `.gitignore`; `references --check` only reports `missing` on HTTP 404/Not Found, strips `.git`, tolerates naive dates and malformed `pushed_at`; `gh` star import has a 120 s timeout and clear JSON errors.
- Documentation: removed obsolete `LEGACY_*` hub/skills documents, refreshed `docs/PUBLISHING.md`, test-evidence counts and the CLI command list in `CODEX_START_HERE.md`. `scripts/Publish-GitHub.ps1` now derives the release tag from `pyproject.toml` and refuses pre-release versions.
- References: curated new GitHub stars and bookmarks (pentest agents, media/self-hosted tools, recompilation projects, ComfyUI, ViralCutter) and a dedicated `piracy-indexes` category with a `piracy` risk label; Fritchii and mkw-recomp added to game porting. Added design, motion/video, short-form clipping, audio/speech, media-library, web 3D/graphics and 3D/game-engine agent references.
- Backlog D1-D12, ideas applied from curated references: `aiwh handoff plan` (self-contained execution plan with source revision, verification command, stop conditions and a planner/executor routing recommendation), `aiwh handoff check` (drift against the last handoff or a plan; exit 0/1/2), `aiwh handoff lint` and `aiwh handoff claim` (one owner per task). Handoffs record the source revision, report revision movement, and list claimed tasks, approved/retracted decisions, rejected findings and known gaps. State schema 2 accepts optional task `claimed_by`, decision `source`/`last_verified`/`confidence`/`retracted` and a `rejections` list. Wiki export adds `index.md`, `gaps.md` and an append-only `log.md`. Reference entries accept `reviewed` and `license`, shown in a new `Reviewed` column and filtered by `aiwh references --unreviewed`. Updated `wb-context-handoff`, `wb-change-review`, `wb-oracle-testing`, `wb-ux-research` and `wb-ui-accessibility`.
- Fixed: `aiwh resume` failed on its second run with "Duplicate task id" when two documented items mentioned the same ID; the first mention now defines the task. A state file already written with the duplicate must have the repeated task record removed by hand.
- Added six curated references (gbrain, LLM Wiki, agent-second-brain, COG-second-brain, flawless-ui-ux, improve).

- Integration fixes found while attaching a PS4 port: `inspect`/`game-port` recognize PS4 (`4F 15 3D 1D`) and PS5 (`54 14 F5 EE`) SELF magic; `aiwh init --exclude-skill` leaves out profile/area skills that do not apply; `resume` also reads `NEXT_SESSION.md`/`docs/TODO.md` and list items under Next/Pending/TODO/Open items/Remaining headings (fenced code ignored); the CLI writes UTF-8 to Windows consoles and pipes; `managed remove` restores the original trailing newline of shared instruction files and deletes an instruction file that held only the managed block, then prunes directories its removals left empty.

- Backlog C1-C14: clean-room rebuild method (`wb-clean-room-rebuild`, `wb-oracle-testing`, `wb-behavior-teardown`), `aiwh inspect`, `aiwh spec check`, `aiwh cleanroom init` with native Claude Code subagents, templates, run-team scripts and a firewalled devcontainer, evidence status and suggested `/goal` in handoffs, effort per phase in the routing policy, 54 new references with book/paper/course kinds, `docs/RE_LEARNING_PATH.md`, `ida-pro-mcp`, and REA/Ghidra detection in `aiwh doctor`.
- Reverse-engineering skills, catalogs and docs now describe methods without usage disclaimers.

- Backlog B1-B20: `aiwh curate`, structured reference catalog with generated `docs/REFERENCES.md`, risk labels in `recommend`/`attach`/reports, opt-in `aiwh catalog check`, `.gitattributes` LF normalization, Switch NSP/XCI/NRO/NSO and Android DEX/APK/AAB signatures (`android` platform), `aiwh skills lint`, init context-cost estimates, `aiwh mcp plan` with manifest-owned Claude `.mcp.json` apply, incremental sync (`first_seen`, `--show-new`, `report --since`), six new skills/templates (Android RE, AI PR review, LLM red-teaming, video pipeline, web API recon, quant templates), `aiwh skills import`, `aiwh handoff export`, `aiwh report --html`, and English-standardized catalogs, skills and roles.
- Raised the documented pending-item scan limit from 30 to 60 with a truncation flag; clarified the repository privacy rule for curated public references (raw exports, star lists, folders, dates and account URLs stay private).

- Added the `quant-finance` area (27 areas): `wb-quant-research` skill, `quant-strategist` role and profile with backtesting/data-provenance and no-live-execution-without-approval rules.
- Added declared-only `switch2` platform with very experimental emulators.
- Curated new references from reviewed GitHub stars and bookmarks: five opt-in MCP candidates (Ghidra, x64dbg, Apktool, REA, game-memory inspection), reverse-engineering utilities in area routing, declared-only `ps5`/`switch` game-port platforms with experimental runtime tools, PCSX2 as a PS2 reference runtime, title-specific port case studies, and a categorized reference list in `docs/RESEARCH.md`. No tool is installed, enabled or executed.

- RM-008: Retained up to 10 private continuity snapshots and added session deltas for Git-status paths, pending items, task blockers/status, decisions and resource records; resource outcomes remain unknown until explicit user feedback.
- RM-007: Added private `state.json` schema version 1 for observations, stable tasks, explicitly approved decisions and selected/rejected resources; legacy snapshots migrate without data loss and corrupt/future schemas fail closed.
- RM-006: Added a private transaction journal, per-file backups and atomic replacements for managed writes/removals; the next mutating command rolls back an interrupted transaction without overwriting intervening edits.
- Added failure-injection tests for interrupted init, interrupted removal, interrupted recovery, repeated retry, Unicode/spaced paths and dry-run refusal while a transaction is pending.
- RM-005: Re-running `aiwh init` explicitly updates only hash-verified managed files; added `aiwh managed remove [PROJECT] [--dry-run]`, which deletes unchanged exclusive files and removes only Workbench-owned sections from shared instruction/ignore files. Edited or unverified files are preserved as conflicts.
- RM-004: Added a version-1 project-local managed-file manifest with SHA-256 hashes and dry-run/apply categories for added, unchanged, changed and conflicting files.
- Bootstrap preserves modified managed files and unmanifested generated-file collisions, safely merges first-time instruction and gitignore additions, and rejects invalid manifests; transactional recovery was added in RM-006.
- RM-003: Added `game-porting/catalog.json` to wheel assets after clean Python 3.10 installation exposed the missing runtime file; expanded package verification to require it.
- Verified the v0.4.0.dev0 wheel and sdist on Windows/Python 3.10.22 with a clean temporary PyYAML 6.0.3 wheelhouse; all 49 unit tests and `aiwh doctor` passed. Hosted CI was not observed.
- RM-003a: Bundled canonical capability assets in wheels/sdists, added installed-package asset resolution, and verified an offline wheel build and rebuild from sdist outside the checkout.
- Added an offline temporary-install verifier and four packaging regression tests; the verifier checks the installed launcher, native skill paths, idempotence, previews and handoffs, and rejects missing/private/unexpected artifact contents.
- Updated existing CI/release workflows to install declared dependencies and verify built distributions; retained Python 3.10/3.12 and added 3.14 to the Ubuntu/Windows CI matrix. Hosted CI results remain unverified.
- RM-002: Added safe YAML skill-frontmatter validation, duplicate JSON-key and profile-list checks, contextual file diagnostics, missing skill/role/MCP reference checks and explicit disabled-by-default MCP validation.
- Declared `PyYAML>=6.0.3,<7` as a runtime dependency and added 10 isolated registry tests covering malformed metadata, missing files, duplicates and unsafe YAML tags; user-modified installed skills remain untouched.
- RM-001: Aligned the CLI reference and continuation guide with current commands, replaced the obsolete milestone queue with the canonical roadmap, and documented synthetic adapter coverage separately from unverified runtime support.
- Clarified source-checkout installation, current snapshot limits and the distinction between dry-run writes and explicitly requested GitHub source reads.
- Fixed the generated project guide to recommend `aiwh resume .` instead of the unsupported `--project` option, with regression coverage in the existing bootstrap test.

## v0.3.0 — Multidisciplinary capability routing

- Added 26 composable capability areas, with 28 mapped project profiles and 45 unique skills.
- Added `aiwh areas` and `aiwh recommend` with bounded, explainable local project classification.
- Added explicit `aiwh init --area` and opt-in `--auto-areas` with goal descriptions.
- Preserved MCPs/plugins as opt-in recommendations, not automatically activated services.
- Consolidated duplicated skill folders and added reference validation and new unit tests.
- Documented community research and provided GitHub CLI publication workflow.

## v0.2.0 — Bootstrap and continuation starter

- Portable project bootstrap, agent adapters and local project handoffs.
- Optional read-only favorites/GitHub stars catalog.
