# Architecture

## Modules

1. **Capability Registry (`capabilities/`)** — canonical, versioned repository of skills (`SKILL.md`), role templates, MCP recommendations and technology profiles. This is the single source of truth.
2. **Bootstrap (`src/forge_workbench/workbench.py`)** — selects profiles, copies skills to recognized agent paths, writes an `AI-WORKBENCH.md` guide and updates only a managed instruction block in project files. It never executes copied skill instructions.
3. **Continuity (`src/forge_workbench/workbench.py`)** — reads only local Git metadata, common build/test indicators and documented roadmap checkboxes, then writes a private, gitignored context snapshot. It does not run tests or claim outcomes.
4. **Resource Hub (`src/forge_workbench/core.py`)** — optional indexing of user bookmarks and GitHub stars with deduplication and heuristic project recommendations. It only reads input sources; classification is not LLM-based yet.
   Personal favorites live separately in `src/forge_workbench/favorites.py` and the private home `favorites.json`. They key projects by resolved path, resources by canonical URL, and skills/profiles/agents/areas/MCPs/plugins by catalog ID. The CLI is the write interface and exposes direct open shortcuts; it refreshes an existing default private HTML report after favorite or catalog changes. Custom HTML exports remain snapshots. Public GitHub `stargazers_count` stays on catalog resources as `stars` and never controls personal favorites.
5. **References (`src/forge_workbench/references.py`)** — curated public reference catalog (`capabilities/references/catalog.json`) with areas, kinds and risk labels; merges an optional private overlay (`~/.forge-workbench/local-references.json`) at runtime for `search`, `recommend`, `report --html`, and `references --include-local`; generates `docs/REFERENCES.md`, records optional per-entry `reviewed` dates and `license` notes, runs opt-in batched GraphQL `gh` freshness checks (with REST fallback), and lists curation candidates or reviewable `--draft-decisions` files without editing the catalog.
6. **Skill tools (`src/forge_workbench/skilltools.py`)** — skill lint (vague/boilerplate/near-duplicate), approximate context-cost estimates and provenance-tracked imports of local skills through the managed-file manifest.
7. **MCP plans & read-only server (`src/forge_workbench/mcp_plan.py`, `src/forge_workbench/mcp_server.py`)** — per-agent configuration previews from catalog `server` entries (only `--apply` writes a manifest-owned project `.mcp.json` for Claude Code), plus a stdlib-only read-only MCP stdio server (`forge-workbench mcp serve`) exposing search, recommendations, references, handoff plans, dry-run resume previews, project maps, and favorites.
8. **Exports (`src/forge_workbench/handoff_export.py`, `src/forge_workbench/html_report.py`)** — handoff exports (json, markdown, claude-memory, wiki) and an offline HTML catalog view, written only to explicit or private locations.
9. **Handoff plans and checks (`src/forge_workbench/handoff_plan.py`, `src/forge_workbench/handoff_checks.py`)** — self-contained execution plans for the next eligible task, drift checks against the recorded revision, single-owner task claims and state lint. `handoff_checks` is pure (no project, Git or network access) and supplies the "Known gaps" section; only `handoff claim` writes, and only one task record in the existing private state.
10. **Clean room (`src/forge_workbench/cleanroom.py`, `src/forge_workbench/artifact.py`)** — target identification and method routing (`forge-workbench inspect`), behavior-only spec leak detection (`forge-workbench spec check`) and the two-room workspace with native Claude Code subagents whose tool lists separate analysis (REA) from rebuilding (`forge-workbench cleanroom init`).
11. **Adapters** — Codex (`AGENTS.md`, `.agents/skills`), Claude Code (`CLAUDE.md`, `.claude/skills`), Antigravity (`AGENTS.md`, `.agents/skills`), Hermes (`.agents/skills`, explicit trust), and OpenClaude (`.openclaude/skills`). MCP catalog entries are never activated automatically.

## Registry validation

`registry()` validates canonical source assets before returning the existing profile, skill-path, role-path and MCP mappings. It does not validate or overwrite user-modified installed skills.

- Skills require UTF-8 `SKILL.md` files with opening/closing `---` frontmatter delimiters, non-empty string `name` and `description`, and a non-empty body. Names must match their directory and use lowercase alphanumeric segments separated by single hyphens, at most 64 characters.
- An optional skill `version` must be a string in `major.minor.patch` format. Descriptions may use YAML block scalars. PyYAML's safe loader parses metadata; duplicate fields, non-string keys, malformed YAML and Python-specific object tags are rejected.
- Profiles must be JSON objects with non-empty string descriptions. Optional `skills`, `agents`, `mcps` and `utilities` fields must be lists of unique non-empty strings. Skill, role and MCP references must resolve; utility names are recommendations, not executable availability checks.
- Duplicate JSON keys are rejected, including nested objects. MCP entries must be objects with literal boolean `enabledByDefault: false`; catalog reading never activates them.
- Required capability directories and the MCP catalog file must exist; role files must be readable, non-empty UTF-8 templates. Missing referenced skills or roles are reported as unresolved IDs.

Invalid inputs raise `ValueError` with the source path and failing field or reference. Duplicate skill-directory IDs include both conflicting paths. This is structural validation, not proof that a skill's procedure is correct or compatible with a real agent runtime.

## Distribution assets

`pyproject.toml` maps the canonical `capabilities/` directory to the data package `forge-workbench.capabilities`, with explicit runtime asset patterns. Wheels include profiles, role templates, skills, area/MCP/plugin catalogs, routing policy and the bundled taxonomy. Source distributions additionally include the canonical taxonomy and verification script through `MANIFEST.in`; no private user catalog is a distribution input.

At runtime, `workbench.py` prefers the capability directory beside the installed package and falls back to the repository's canonical directory for editable/source use. `core.py` retains its packaged taxonomy fallback. No bootstrap command copies or modifies the user's Python installation.

`scripts/Verify-Package.py` checks expected archive paths and source bytes before installing. It rejects missing/stale runtime assets, unexpected payload files, private/generated paths and unsafe archive names. The smoke uses a temporary venv and project, offline pip installation and isolated module execution; an explicit host-dependency reuse option is reported separately from clean-wheelhouse mode.

The existing CI and release workflows now install declared dependencies, build wheel/sdist artifacts and run the clean-wheelhouse verifier. Release publishing remains conditional on an explicitly authorized tag and passing checks; modifying workflow files does not execute or publish them.

The Python floor remains 3.10. CI is configured for Windows and Ubuntu with Python 3.10/3.12/3.14; hosted CI was not observed during local validation. Local evidence: Windows/Python 3.10.22, clean wheelhouse installation of PyYAML 6.0.3 and `forge-workbench doctor` passed; the current 267-test suite passes on Windows/Python 3.14.6 (2026-12-04; 1 skipped). The verifier also passed wheel/sdist asset checks and CLI smoke against the installed package outside the checkout. Python 3.13/3.14 porting guidance was consulted; the verifier uses APIs available on 3.10.

## Data flow

`Repository / project intent -> profile selection -> capability manifests -> native skills + instruction pointer -> local working session -> evidence scan -> .ai-workbench/CONTEXT.md -> next agent/session`

Optional: `browser bookmarks / GitHub stars -> private catalog -> ranked reference list -> local project attachment`.

`forge-workbench recommend --goal` reads the private catalog directly and prints up to five task matches. Each goal term contributes once per resource, from its strongest matching field (title, topic, URL path, then description). Rarer terms contribute more and archived entries score lower. With specific terms in the goal, broad terms like `testing` contribute less and cannot qualify a resource on their own. The command reuses known public risk labels and does not fetch links or write recommendations to the project.

Screenshot terms in Portuguese and English share a scoring key. The result records the matching text from the catalog so the explanation can be checked against the saved metadata. The equivalence excludes DOM snapshots. Reproduce the labeled benchmark with `python -m unittest discover -s tests -p test_task_ranking.py -v`.

The CLI reads current `resources` records from the requested project's `.ai-workbench/state.json`. Explicit `selected` and `useful` feedback adds 20% after the task relevance score is calculated. A stored feedback goal must share a specific term with the current task and the resource metadata. When both goals contain only broad terms, a shared broad term is enough. For older feedback without a goal, the resource's current task match is sufficient. Catalog IDs take precedence over URL and GitHub repository aliases. Explanations expose the bonus and positions compared with the relevance-only order. The recorded goal and rationale remain in private state. Missing feedback uses the relevance-only order. An unreadable or unsupported state produces a warning and the same baseline list. Use `--no-feedback` for an explicit comparison.

Public references can record optional `compatibility` evidence with a `claim`, a public HTTPS `source` and the `checked` date. `forge-workbench curate --review` can also pair a license note with its own public HTTPS `license_source`. The curated shortlist and generated references document link to each source. The requirements reflect upstream documentation as of the checked date. `forge-workbench references --missing-evidence` lists items missing either type of evidence.

## Storage and identity

- Portable configuration: checked-in files `AGENTS.md`, `CLAUDE.md`, `AI-WORKBENCH.md` and skill directories.
- Private handoff: project `.ai-workbench/` (added to `.gitignore`).
- Private resource catalog: `~/.forge-workbench/catalog.json` (with per-item `last_seen`/`active_sources` tracking) or `--home` override.
- Private local reference overlay: optional `~/.forge-workbench/local-references.json` for personal or high-risk references excluded from the public package.
- Private search index: `~/.forge-workbench/catalog.db` (FTS5 `unicode61 remove_diacritics 2` with per-source freshness fingerprints and URL deduplication).
- Private favorites: `~/.forge-workbench/favorites.json` or the same `--home` override; catalog synchronization does not rewrite it.

The first default-home operation copies an existing `~/.ai-workbench-hub` to `~/.forge-workbench` only when the new home is absent. It retains the old directory for rollback. Project `.ai-workbench/`, managed-file markers, and schema identifiers remain stable because existing manifests and interrupted transaction recovery reference them. See [DATA-MIGRATION.md](DATA-MIGRATION.md).
- No token stores, global hooks, background daemons, network calls, or automatic execution during bootstrap or resume.

Catalog version 1 accepts optional `sync_sources` records with `last_success`, `seen` and `new` counts. Automatic browser profiles receive separate entries. Manual exports are grouped by input option. Each source counts distinct URLs it supplied after filtering, compared with the catalog at the start of the merge. A URL supplied by several sources can count as new in each and appears once in the catalog. Successful imports and their source records are written together using an atomic replace under a per-catalog lock. A failed source retains its previous success record. Dry runs produce the same diagnostics without saving them.

`state.json` schema version 2 wraps the latest observation in `observed` and retains user-maintained `tasks`, `decisions` and `resources`, plus the latest comparison in `latest_delta`. Up to 10 snapshots retain their observations and explicit records. Deltas compare Git-status paths, documented pending items, task blockers/status, approved decisions and resource records. Resource outcomes without an explicit usefulness value are labeled unknown; selection does not imply use or success. Tasks have stable IDs, status, blockers, risks and milestone outcomes; checklist IDs are reused when present, otherwise IDs derive deterministically from source path and title. Decisions must be explicitly approved and include rationale. Resources record a selected/rejected choice and rationale; `usefulness` accepts only explicit `useful`/`not_useful` feedback. Migration from unversioned state or schema v1 preserves legacy data under `legacy_observation`. Corrupt or unsupported schemas fail before either handoff file is written, and state replacement uses a same-directory atomic replace. Resume remains non-executing and does not access agent chat history.

Schema version 2 also accepts optional, validated fields without a version change (older readers keep them as unknown keys): `observed.head_commit` and the `head_change` delta; task `claimed_by`/`claimed_at`; decision `source`, `last_verified` (`YYYY-MM-DD`), `confidence` (`high`/`medium`/`low`) and `retracted` with a required `retraction_reason`; and a top-level `rejections` list (`id`, `text`, `rationale`) kept outside snapshots. A snapshot written before `head_commit` existed is never reported as a revision change. When two documented items mention the same task ID, the first mention defines the task.

A plan (`forge-workbench-plan/1`) names one task and the full revision it was written against. Eligibility is deterministic: documented order first, skipping tasks that are blocked, claimed or no longer listed in their source document; each skipped task is listed with its reason. The orphan rule is not evaluated when the pending scan was truncated. Drift status is `current`, `drifted` or `unknown`; uncommitted changes are reported but do not by themselves count as drift.

## Changes and conflict policy

- The `<!-- AIWH:BEGIN --> ... <!-- AIWH:END -->` block marks managed instructions.
- Existing material outside the marker is retained.
- `forge-workbench init` records SHA-256 hashes for project-relative files it creates or safely merges in `.ai-workbench/managed-files.json` (`schema_version: 1`). The manifest excludes itself and is private/gitignored. Text files are hashed with LF line endings, so `core.autocrlf` conversion does not change ownership; byte-exact hashes from older manifests are still accepted.
- For `AGENTS.md` and `CLAUDE.md` the recorded hash covers only the managed block (markers included). Edits above or below the block never block an update or removal; an edited block is a conflict. Older whole-file hashes are still accepted and are replaced by a block hash on the next init.
- `.gitignore` is managed by rule presence only: init appends the `.ai-workbench/` rule when no equivalent rule exists (`.ai-workbench`, `/.ai-workbench/`, `**/.ai-workbench/`, a BOM or trailing spaces are recognized). Other user edits are never conflicts, and removal never changes the file.
- Dry-run results classify managed paths as `added`, `unchanged`, `changed` or `conflicting`, and report whether the manifest would be created, updated or left unchanged. The classification is also used during apply. `forge-workbench init` exits with status 1 when any path is `conflicting` (also with `--dry-run`), and 0 otherwise.
- Existing unmanifested files with differing content are treated as conflicts and preserved, except first-time append/merge of the Forge Workbench instruction block and `.gitignore` entry, which retain all existing text. Unmanifested files whose content already equals what init would write (ignoring line endings), for example in a fresh clone without `.ai-workbench/`, are adopted as owned and left as they are. Instruction or ignore files that are not valid UTF-8, or that hold ambiguous markers, are reported as conflicts.
- Re-running `forge-workbench init` is the explicit update operation: a file is updated only if its current hash matches the manifest. A file whose current hash differs is reported as a conflict and left untouched. Corrupt, unsupported-version or symlinked manifests fail closed.
- Paths that cross a symlink, a Windows junction or another name-surrogate reparse point, or that resolve outside the project, are never written, removed, recovered or pruned; they are reported as conflicts.
- `forge-workbench managed remove PROJECT --dry-run` previews removal. Omit `--dry-run` to apply it. Exclusive manifest-owned files are deleted only when their hash matches; each file is re-read right before it is replaced or deleted, and a concurrent change aborts and rolls back the whole removal. Removal strips the recognizable Workbench instruction block (and its separating blank line) from AGENTS/CLAUDE, keeping any text before or after it, and preserves the `.gitignore` rule that protects retained private state. Missing files are forgotten. Changed, symlinked or unrecognized content remains a conflict in the manifest.
- Handoffs/state, game-port plans, other unmanifested files and the manifest itself are never deleted by this command. Directories that init created are recorded in `.ai-workbench/managed-dirs.json`; removal deletes only those that become empty. Directories that existed before init, or that still contain other files, are retained.
- Init and removal compute every planned content before writing. If applying fails, the operation rolls back what it already wrote and leaves no pending transaction.
- Mutating operations hold an exclusive project lock (`.ai-workbench/managed-files.lock`, with the process ID). A second operation, including a dry run, fails with "Another forge-workbench operation is running" instead of recovering a live transaction. A lock whose process no longer exists is treated as stale and replaced.
- Multi-file writes/removals use a private journal and per-file backups in `.ai-workbench/managed-files.transaction`. The manifest is updated within the same transaction. The next mutating `init` or `managed remove`, or `forge-workbench managed recover PROJECT`, recovers an interrupted operation under the lock before loading the manifest: it restores old bytes only if the target is still the transaction's expected output, and refuses to overwrite an intervening user change. In that case `forge-workbench managed recover PROJECT --abandon` keeps the current files and moves the journal and backups to `.ai-workbench/managed-files.abandoned-<id>` for manual inspection. Dry-run with a pending transaction fails without writes and directs the user to run an explicit mutating recovery. Successful transactions mark committed before cleaning backups, so interrupted cleanup does not roll back completed work. This protects against process interruption, not storage/hardware failure.
- Existing project directories are never deleted or recreated.
- Project metadata and MCP suggestions are non-authoritative; verify them during actual work.

## Limitations

- Skills are reusable procedures, not registered native subagents.
- An attached resource is a suggestion, not installed code.
- Auto-detection uses heuristics; use explicit `--profile` overrides when needed.
- Continuity does not automatically mine private conversations, CI services or external issue trackers.
- Hermes needs per-repository trust approval; the CLI cannot grant it.
- Behavioral equivalence across agent models is not guaranteed.

## Cross-domain routing (v0.3)

`src/forge_workbench/areas.py` interprets `capabilities/areas/catalog.json` through bounded source-tree and project-metadata signals. It produces an explainable ranked proposal with 27 composable areas and six capability kinds: profiles, skills, agent-role templates, MCP candidates, plugin candidates, and CLI utilities. `forge-workbench recommend` is read-only; `forge-workbench init --area` and `--auto-areas` are deliberate opt-in installation of project-local skills only. External plugins and MCPs are never connected automatically.

The scan avoids recursive dependency trees and generated folders and does not execute foreign code. Because its classification is deterministic (not a trained model) users should verify ranked suggestions; agents can consume the recommendation plan as grounded context. References are catalogued, never silently fetched or run.
