# Roadmap

## Product direction

Make Forge Workbench the portable, local-first preparation and continuity layer for coding agents: a project should receive the right capabilities, retain its decisions and progress, and be understandable by the next agent without losing user control.

Prioritize trustworthy bootstrap and handoffs over catalog size, autonomous orchestration, or a graphical interface. Success means less repeated setup, fewer lost decisions, and explainable recommendations, not more installed tools.

This is the canonical development queue. The historical baseline is v0.3.0. The current package declaration, `0.4.0rc2`, is a candidate for local review (`0.4.0rc1` was the reviewed pre-rebrand `ai-workbench` bundle). Target versions below are provisional release boundaries. Reconcile them with package metadata before tagging.

## Delivered baseline: v0.3.0

- [x] Unified bootstrap, continuity, read-only audit and optional private resource catalog.
- [x] Profile selection and native project skill paths for five agent adapters.
- [x] Preservation of existing instructions, modified skills and dry-run behavior.
- [x] Composable area routing with explainable local recommendations.
- [x] Opt-in, reversible global instruction blocks for Codex, Claude and Antigravity.
- [x] Synthetic unit/integration tests and Windows quick-start documentation.

These checks describe implemented behavior and synthetic coverage. They do not certify real agent runtimes, clean-machine installation, published distributions or unattended hooks.

## Execution order

| Target | Priority | Outcome | Depends on |
| --- | --- | --- | --- |
| 0.3.1 | P0 | Trustworthy baseline and distribution; local gates passed, release not issued | 0.3.0 |
| 0.4.0 | P0 | Safe managed capability lifecycle | 0.3.1 |
| 0.5.0 | P0 | Durable decisions, resource choices, tasks and session deltas | 0.4.0 |
| 0.6.0 | P1 | Explicit validation evidence | 0.5.0 |
| 0.7.0 | P1 | Contextual Resource Intelligence and capability comparison | 0.6.0, 0.5.0 |
| 0.8.0 | P1 | Verified adapters and portable onboarding | 0.7.0 |
| 0.9.0 | P1 | Release candidate and upgrade rehearsal | 0.8.0 |
| 1.0.0 | Gate | Stable core contracts | 0.9.0 |

Finish one task and validate it before opening another. Each ID remains stable when work is split; use suffixes such as RM-004a and document the split. Unchecked tasks are planned unless a completion note explicitly records work in progress or a blocker.

## 0.3.1: Stabilize the baseline

Scope: documentation, registry validation, packaging and test automation. No new external integrations.

- [x] RM-001 Reconcile README.md, CODEX_START_HERE.md and docs/AGENTS.md with CLI behavior; distinguish implemented, synthetically tested and runtime-verified support.
- [x] RM-002 Validate skill metadata and registry references in src/forge_workbench/workbench.py and tests/test_workbench.py; report duplicate IDs, missing files and malformed metadata clearly.
- [x] RM-003 Verify pyproject.toml distribution assets in an isolated install outside this checkout; add Windows/Python 3.10+ CI and installation smoke checks without publishing.
- [x] RM-003a Bundle canonical assets, configure distribution checks in existing CI/release workflows, and verify local offline builds and wheel installation outside the checkout.
- [x] RM-003b Run clean-wheelhouse installation and the mandatory tests on Windows/Python 3.10; obtain prepared local dependencies/runtime or explicit download approval; record hosted CI results separately if observed.

Acceptance: advertised commands work outside the source checkout; required capability assets are included; invalid registry fixtures fail with actionable messages; tests run on Windows and the minimum supported Python. CI is configured for Ubuntu/Windows and Python 3.10/3.12/3.14; hosted runs were not observed locally and are not claimed.

## 0.4.0: Manage installed capabilities safely

Scope: bootstrap ownership in src/forge_workbench/workbench.py, explicit CLI operations in src/forge_workbench/cli.py and focused fixtures in tests/test_workbench.py. Manifest-backed `init` is the explicit update action; `managed remove` is a separate previewable command.

- [x] RM-004 Record a versioned, project-local managed-file manifest with content hashes; preview added, unchanged, changed and conflicting files before applying bootstrap changes.
- [x] RM-005 Make `forge-workbench init` the explicit hash-verified update operation and add `forge-workbench managed remove`; preserve user edits and refuse to delete files whose ownership or content cannot be verified.
- [x] RM-006 Make managed writes recoverable after interruption; test repeated application, rollback, Unicode/spaced Windows paths and partial failures.

RM-004 acceptance: repeated initialization produces zero effective file changes; preview and apply produce the same path classifications; each owned file has a project-relative SHA-256 hash; modified managed files and differing unmanifested generated-file collisions are preserved and reported. First-time instruction-block and `.gitignore` merges retain their existing content. Legacy files are not adopted based on names or apparent content, and no files are removed by RM-004. Atomic recovery/rollback was delivered in RM-006 below.

RM-005 acceptance: rerunning `forge-workbench init` updates a file only when its current SHA-256 matches the manifest. `forge-workbench managed remove PROJECT --dry-run` previews exclusive managed-file deletion and shared-file cleanup. Applying it removes hash-verified files, strips recognized AIWH instruction blocks, prunes directories left empty by managed removals, and preserves conflicts in the manifest. Files outside the manifest (including handoffs, state, game-port plans and user data) remain untouched. The `.gitignore` rule protecting private state remains in place. No automatic discovery/adoption of legacy files.

RM-006 acceptance: every managed write/removal and manifest change is journaled with a restorable preimage before mutation; recovery is idempotent and only restores/removes a target when its current state matches the transaction's expected output. Interruption during recovery can be retried. Committed transactions are never rolled back during cleanup. Invalid journals, symlinks and intervening user changes fail closed. Dry-run does not recover or mutate a pending transaction. Repeated init remains idempotent; test paths include Unicode and spaces. Empty directories may remain; hardware/filesystem failure is outside the guarantee.

## 0.5.0: Preserve durable project continuity

Scope: inspect_project, resume and continuation_markdown in src/forge_workbench/workbench.py; reuse ContinuityTests in tests/test_workbench.py. Extract a separate module only when the implementation needs it. Keep the durable state project-local and private.

- [x] RM-007 Define a versioned private state schema for approved decisions, stable task IDs, status, blockers, risks and milestone outcomes; record selected/rejected resource IDs, decision rationale and user-confirmed usefulness when provided; migrate existing state.json non-destructively.
- [x] RM-008 Retain bounded snapshot history and compare sessions; distinguish observed project changes, user-approved decisions/resource feedback and unknown outcomes without inferring that a recommendation helped or executing project code.
- [x] RM-009 Generate task-ready handoffs with the next eligible task, dependencies, relevant resources with reasons/known limits and validation evidence; preserve equivalent facts across adapters and report truncated pending-work scans. (`depends_on` in `state.json`, `handoff plan`/`lint` dependency checks, and `validation` evidence in `continuity.py`).

RM-007 acceptance: `.ai-workbench/state.json` schema version 2 separates refreshed observations from persistent tasks, explicitly approved decisions and selected/rejected resources. Tasks preserve stable IDs and status plus blockers, risks and milestone outcomes. User-confirmed usefulness is optional and never inferred. Unversioned state is preserved under `legacy_observation`; corrupt or unsupported future schemas fail before either handoff file is written.

RM-008 acceptance: schema v2 keeps at most 10 project-local snapshots and compares consecutive observations, documented pending items, task status/blockers, approved decisions and explicit resource choices/feedback. The handoff identifies baseline vs. comparison, Git-status files added/resolved, and blocker changes. Resources without user-confirmed usefulness are labeled unknown; selection never implies use or success. Dry-run does not append history, resume executes no project code, and v1 state migrates without losing prior records.

Acceptance: two sessions retain task identity, approved decisions and explicitly recorded resource choices/usefulness; deltas distinguish new/resolved blockers and changed files; observed recommendation is not conflated with selected, used or helpful; corrupt or future schemas fail safely; no chat-history access is implied. Private handoffs stay gitignored, and public summaries exclude private project data.

## 0.6.0: Capture validation evidence explicitly

Scope: a separate opt-in validation action exposed through src/forge_workbench/cli.py; bootstrap, audit and resume remain non-executing.

- [x] RM-010 Add user-approved validation commands with a visible execution plan, working directory, timeout and cancellation; never execute commands discovered in project text automatically. (`forge-workbench validate` previews by default and requires `--approve`).
- [x] RM-011 Store private command evidence with exit status, timestamp and source revision; distinguish passed, failed, timed out, not run and stale results with redacted, bounded output. (`src/forge_workbench/validate.py` + `continuity.py`).
- [x] RM-012 Cover command failure, cancellation, secret redaction and stale evidence; keep non-executing flows unchanged in tests/test_workbench.py. (`tests/test_validate.py`).

Acceptance: no validation runs without explicit approval; nonzero exit and timeouts never appear as success; changed code invalidates the applicability of earlier evidence; credentials are not persisted. Approval to validate is not approval to install dependencies or execute downloaded code.

## 0.7.0: Improve recommendation quality

Scope: src/forge_workbench/areas.py, src/forge_workbench/core.py, canonical capabilities and tests/test_areas.py/test_core.py. Build on existing read-only bookmark/HTML/GitHub-star imports, project profiles and deterministic category heuristics; do not add another importer as a substitute for recommendation quality. Curate existing entries before expanding them.

- [ ] RM-013 Expand dated compatibility and license evidence for public references as they are reviewed. Use `forge-workbench references --missing-evidence` for items that still need a requirement or a license source. Keep private catalog data outside the repository.
- [x] RM-013a Add sourced compatibility records to the curated catalog and surface them in the reference document and recommendations. Review Playwright MCP as a pilot against its upstream documentation.
- [x] RM-013b Review ten public references prioritized by representative recommendation shortlists and the document tools already integrated with Workbench. Record official requirements and separate license sources. The selection uses recommendation visibility and integration relevance as proxies for usage.
- [x] RM-013c Add official compatibility and license sources for Promptfoo, Docling, Context7, Serena, TOON CLI and ccusage. Record the scope of separate editions and components where upstream distinguishes them.
- [x] RM-013d Add official compatibility and license sources for CodeGraph, OpenCode 1, LangChain and Open WebUI. Pin LangChain's Python requirement to the published package version and record the scope of Open WebUI's branding terms.
- [x] RM-013e Add official compatibility and license sources for olmOCR, OCRmyPDF, PaddleOCR and Unstructured. Distinguish local and remote inference, OCR backends, and PDF-specific dependencies.
- [x] RM-013f Add official compatibility and license sources for FFmpeg, OpenAI Whisper, Faster Whisper and whisper.cpp. Record FFmpeg's build-dependent license and distinguish the dependencies of the three transcription implementations.
- [x] RM-013g Add official compatibility and license sources for Kokoro, Pocket TTS, AudioCraft and Bark. Record release-specific runtimes and distinguish repository code licenses from model-weight licenses.
- [x] RM-013h Add official compatibility and license sources for Blender, Godot, Babylon.js and Manim Community. Record Windows architectures, desktop and web rendering requirements, and the Python floor for the reviewed Manim release.
- [x] RM-013i Add official compatibility and license sources for ComfyUI, BlenderProc, OpenCV and Pillow. Record differences between portable bundles, Python wheels and source code licenses.
- [x] RM-013j Add official compatibility and license sources for Remotion, ffmpeg.wasm, Puppeteer and Lightpanda. Record version-specific licensing terms, browser runtime requirements and the Windows setup for Lightpanda.
- [x] RM-013k Add official compatibility and license sources for DSPy, Mem0, n8n and Hermes Agent. Use versioned package metadata for runtime requirements and distinguish n8n Community and Enterprise licensing.
- [x] RM-013l Add official compatibility and license sources for Supabase MCP, Figma Context MCP, Mobile MCP and mcp-pandoc. Distinguish hosted authentication, local runtimes and platform dependencies.
- [x] RM-013m Add official compatibility and license sources for Appium Inspector, QAInsights k6 MCP Server, Midscene and Browser Use. Replace Appium Inspector's former web deployment URL with the official repository.
- [x] RM-013n Add official compatibility and license sources for Stirling PDF, PdfCraft, PPT Master and Frontend Slides. Record deployment and conversion requirements and distinguish software licenses from directory and asset terms.
- [x] RM-013o Add official compatibility and license sources for NumPy, SciPy, Numba, librosa, pyloudnorm and Basic Pitch. Record release-specific Python floors, numerical dependencies and the scope of packaged licenses.
- [x] RM-013p Add official compatibility and license sources for Motion Canvas, Motion, Anime.js, TweenJS, Zdog and Tone.js. Record documented setup runtimes, browser APIs and package-specific license scope.
- [x] RM-013q Review 20 public references across animation, editing, transcription, design, image processing, 3D modeling, local data, Windows utilities and video production. Record version-specific requirements and license scope from official sources.
- [x] RM-013r Verify compatibility and license sources for 20 web graphics, self-hosted, media and Android references. Record where upstream license sources disagree.
- [x] RM-013s Verify compatibility and license sources for 20 API, file-format, inference, code navigation, design and Windows references. Record release-specific requirements and restrictions on reuse.
- [x] RM-013t Verify compatibility and license sources for 100 existing references across agent tooling, learning, media, desktop tools, APIs, diagnostics and data analysis. Record release, component and license scope where upstream distinguishes them.
- [x] RM-014 Add synthetic labeled project scenarios and measure relevant-area hits, false positives and scan limits; improve ranking with explainable positive and negative signals. (`negative_keywords` in `areas.py` + `AreaBenchmarkTests` in `tests/test_areas.py`).
- [x] RM-015 Deliver deterministic Contextual Resource Intelligence: rank a small shortlist (target 3-5) of relevant references/tools using project evidence, detected profiles and the user's stated task; explain why each item was selected, known compatibility, limits and a sensible first consultation/action. Add a Skill & MCP Advisor that compares relevant alternatives and flags likely redundancy or scope/approval requirements; suggestions never install or activate anything. (`shortlist`, `mcp_advisor`, `skill_advisor` in `src/forge_workbench/areas.py`).

### Recommendation and catalog backlog

- [x] RM-025 Use explicit project feedback to prioritize relevant private resources. Record optional task context, keep old feedback readable, and explain score and position changes. Document the feedback loop in the README and compatibility contract.
- [x] RM-026 Measure task ranking quality on a labeled synthetic catalog. Compare top-five precision, first relevant result and unrelated promotions with and without feedback. Cover Portuguese and English goals, ties, sparse metadata and out-of-topic reviews. See the benchmark below.
- [x] RM-026a Provide a relevance-only comparison with `recommend --no-feedback`. Cover promotion, unrelated tasks, project isolation, older records and changed feedback in the CLI regression tests.
- [x] RM-027 Track successful imports by source and distinguish an unavailable browser, failed request, and successful import with zero additions. Tests cover partial success, competing writers, interrupted saves and retry. Removals remain outside this task.
- [x] RM-028 Evaluate terminology matching after RM-026. Add equivalent terms for screenshot tasks in Portuguese and English, keep catalog wording in explanations, and check that DOM snapshots stay distinct.
- [x] RM-029 Verify the recommendation workflow on Windows with Python 3.10.22 and an isolated dependency wheelhouse. With PyYAML 6.0.4 installed offline from that wheelhouse, the installed package promoted a rated resource from second to first and preserved both private files during ranking.
- [x] RM-029a Extend the installed-package smoke test with the README's recommendation workflow. Build a temporary project and catalog, record a rating, compare both rankings and verify that ranking writes neither file. Passed on Windows/Python 3.14.6 using the host's PyYAML 6.0.4.

Run `python -m unittest discover -s tests -p test_task_ranking.py -v` to reproduce the comparison on the synthetic catalog. Four scenarios have one labeled relevant resource each and one scenario expects an empty result. Precision@5 uses five slots per labeled scenario. A mean reciprocal rank of 1 means the relevant resource always appears first.

| Ranking on the same fixtures | Precision@5 | Mean reciprocal rank | Unrelated feedback bonuses |
| --- | ---: | ---: | ---: |
| Exact terms, no feedback | 0.150 | 0.458 | 0 |
| Exact terms, useful feedback | 0.150 | 0.625 | 0 |
| Screenshot equivalence, no feedback | 0.200 | 0.708 | 0 |
| Screenshot equivalence, useful feedback | 0.200 | 0.875 | 0 |

All four configurations correctly left the empty control without suggestions. These fixtures check known cases and do not estimate quality across the full private catalog.

Acceptance: publish reproducible fixture metrics before and after ranking changes; cover mixed-domain and ambiguous projects, explicit goals, irrelevant results and redundant alternatives; preserve explicit overrides; produce explainable reasons and a bounded shortlist; keep unknown maintenance/compatibility/limits unknown. Deterministic results remain available offline; user-selected resource sources and catalog data stay private. External metadata refresh requires authorization and provenance. References are untrusted data; no automatic fetch, install, connection or execution.

## 0.8.0: Verify portability and onboarding

Scope: existing agent paths, scripts/Install-Windows.ps1, scripts/New-Project.ps1, docs/AGENTS.md and adapter contract tests.

- [x] RM-016 Maintain an adapter compatibility matrix with runtime version, documented paths, synthetic checks and separately recorded real-runtime evidence for all five adapters. (Dated CLI/version matrix recorded in `docs/AGENTS.md`).
- [ ] RM-017 Rehearse init, resume, update and removal on representative user-approved Windows projects; compare handoff facts across agents without claiming identical model behavior.
- [x] RM-017a Rehearse the file lifecycle for all five adapters on disposable frontend and Python backend projects. Fix the observed Windows line-ending normalization and confirm the original instruction and ignore files, plus private handoff files, survive removal.
- [x] RM-017b Verify Codex instruction adherence and skill invocation in a hosted Windows turn, and Claude Code native skill discovery and prompt assembly on Windows. Fix Claude's managed `AGENTS.md` import and recheck the request sent by Claude Code.
- [ ] RM-017c Verify Claude Code instruction adherence and skill use with its hosted model. The Windows probe on 2026-11-28 reached the account's usage limit. Repeat with isolated project fixtures when the account can run a model turn.
- [x] RM-018 Refine explicit Windows onboarding and reversible global instructions; offer minimal/composed presets without granting native tool access or silently installing hooks. (`forge-workbench init --preset minimal|standard|cleanroom`).

Acceptance: every advertised support level has dated evidence or is marked unverified; custom instructions survive the lifecycle; users can reproduce setup and removal. Missing runtimes are recorded as validation blockers, not simulated successes.

## 0.9.0: Rehearse release and upgrades

Scope: packaging, security boundaries, user documentation and docs/PUBLISHING.md. Repository creation and publishing require separate authorization.

- [x] RM-019 Test upgrades from retained baseline fixtures through current schemas and managed-file versions; rehearse interruption and recovery without private production projects. (`UpgradeRehearsalTests` in `tests/test_handoff.py`).
- [x] RM-020 Audit and verify the `0.4.0rc1` review bundle offline, including the wheel, source archive, Windows runtime dependencies and SHA-256 checksums. Record installation, migration and rollback in `docs/PUBLISHING.md`.
- [x] RM-020a Document offline install, migration and rollback and verify a local review bundle built from the current development version. The publication version remains a separate release gate.
- [ ] RM-021 Record a real-user pilot of setup and cross-session continuation; resolve core failures and measure friction before authorizing any release publication.
- [x] RM-021a Run a controlled continuation pilot with fresh agent sessions from the same synthetic Git revision. Compare the first successful validation, task result and observed friction with and without a Workbench handoff.

Acceptance: candidate artifacts install cleanly, contain required assets and no private catalogs/handoffs; migration fixtures pass; no unresolved core data-loss or privacy defects. First GitHub release can occur earlier once its version's gates pass and publishing is explicitly authorized.

### Controlled continuation pilot

On 2026-11-28, two independent hosted Codex CLI 0.172.0 sessions resumed the same disposable Python project on Windows with Python 3.14.6. Both started at the same Git commit with the Workbench core profile. The project contained a duplicate-code function that sorted its results, a pending task to preserve first-seen order, and a documented decision to keep comparisons case-sensitive. The handoff scenario also contained a Workbench context snapshot, the approved decision, successful baseline evidence and a task plan. The control had the same project documents and Git history.

| Scenario | Time to first passing validation | Completed commands through first pass | Total turn time | Result |
| --- | ---: | ---: | ---: | --- |
| With Workbench handoff | 15.1 s | 4 | 33.6 s | Passed before and after the change |
| Without handoff | 16.4 s | 7 | 33.9 s | Passed before and after the change |

Both runs added a failing regression test before fixing the implementation. Independent checks verified first-seen order, case sensitivity and passing tests. Each run changed only the implementation and test. The first launcher inherited desktop session settings and could neither read nor edit the fixture. The measured runs used a fresh launcher with its own project-scoped Windows sandbox. The results describe one pair of synthetic runs. Network and model variability can affect timing, and RM-021 still needs a real-user pilot.

To repeat the comparison, make a disposable repository with `src/codes.py` returning `sorted(set(codes))` from `unique_codes(codes)`, and a `unittest` suite covering empty input and exact duplicates. Record the pending first-seen-order task in `docs/ROADMAP.md`, its case-sensitivity decision in `docs/DECISIONS.md`, and `python -m unittest discover -s tests -v` in `README.md`. Initialize the core profile and copy the same fixture revision into two projects. In one copy, run `resume`, record the decision with `handoff decide`, run `validate --approve` and save a `handoff plan` under `.ai-workbench/`. In two fresh sessions, use the same prompt asking the agent to run the documented baseline before editing, implement the first pending task, add a targeted test and rerun validation. Record the first successful validation completion, command count and total turn time from the CLI event stream. Check the final behavior and diff independently.

## 1.0.0: Stabilize the core contract

- [x] RM-022 Document supported CLI, schema and managed-file compatibility guarantees, deprecation policy and upgrade behavior in public documentation. (`docs/COMPATIBILITY.md`).
- [x] RM-023 Verify bootstrap, continuity, profile update and managed removal on Windows 11 using Python 3.10, 3.12 and 3.14. Record the matrix and optional runtime limitations in `docs/COMPATIBILITY.md`.
- [ ] RM-024 Complete the release checklist and obtain explicit approval for commits, tags and publication; release only after all mandatory gates are evidenced.
- [x] RM-024a Record the local candidate evidence in the publication checklist and verify the release workflow refuses prerelease or mismatched tags.
- [x] RM-024b Confirm the installed candidate version and the reviewed `main` commit with successful hosted CI. Record the checks in [PUBLISHING.md](PUBLISHING.md) and add a read-only tag preflight for the future stable revision.

Acceptance: reliable core workflows, reproducible installation, documented migrations, no known destructive overwrite/privacy failures and no unsupported compatibility claims. Optional semantic models, recurring monitoring and native hooks are not prerequisites for 1.0.

## Backlog B1-B20 (delivered 2026-11-09)

- [x] B1 `forge-workbench curate`: read-only comparison of stars/bookmark exports with every URL the repository references, with suggested areas.
- [x] B2 Structured reference catalog `capabilities/references/catalog.json`; `docs/REFERENCES.md` is generated and tested for drift.
- [x] B3 Risk labels (`authorized-only`, `tos-check`, `licensing-check`, `experimental`, `financial-risk`) shown by `recommend`, `attach`, `references` and the HTML report.
- [x] B4 `forge-workbench catalog check`: opt-in `gh` metadata check for archived, stale, missing, renamed and forked repositories.
- [x] B5 `.gitattributes` normalizes text files to LF.
- [x] B6 Switch NSP/XCI/NRO/NSO signatures; a verified Switch container accepts a `switch2` declaration.
- [x] B7 Android DEX/APK/AAB signatures, `android` platform, reverse-engineering area signals and the `wb-android-reverse-engineering` skill.
- [x] B8 `forge-workbench skills lint`: vague descriptions, oversized bodies, shared boilerplate and near-duplicate clusters.
- [x] B9 `forge-workbench init` reports an approximate context cost for the selected skills.
- [x] B10 `forge-workbench mcp plan`: per-agent previews; `--apply` writes only a manifest-owned Claude `.mcp.json`.
- [x] B11 `first_seen`/`last_sync` in the private catalog; `forge-workbench sync --show-new` and `forge-workbench report --since`.
- [x] B12 `wb-ai-pr-review` skill with an opt-in GitHub Actions template.
- [x] B13 `wb-llm-redteam` skill for authorized robustness testing of owned LLM applications.
- [x] B14 `wb-video-pipeline` skill (content-creation).
- [x] B15 `wb-web-api-recon` skill (traffic capture to OpenAPI, bundle/asar inspection).
- [x] B16 Quant-finance backtest report and data-provenance templates.
- [x] B17 `forge-workbench skills import`: validated, provenance-tracked local skill import; scripts excluded by default; reversible through `forge-workbench managed remove`.
- [x] B18 `forge-workbench handoff export`: json, markdown, claude-memory and wiki formats to an explicit output directory.
- [x] B19 `forge-workbench report --html`: offline catalog view with filters and risk labels.
- [x] B20 Capability catalogs, skills, roles and routing policy standardized in English.

Follow-up found by B8: 22 generic skills share most of their body text and need domain-specific procedures (`forge-workbench skills lint`).

## Backlog C1-C14: clean-room and oracle method (delivered 2026-11-09)

- [x] C1 `wb-clean-room-rebuild` skill: analysis room, behavior-only spec, clean room, verifier loop with a 3-round limit.
- [x] C2 `wb-oracle-testing` skill: byte, behavior, runtime and statistical oracles with three planted failures.
- [x] C3 `forge-workbench spec check`: blocks addresses, decompiler names/types and assembly before the handoff.
- [x] C4 Native Claude Code subagents (analyst, spec-writer, rebuilder without REA tools, verifier that only reports) via `forge-workbench cleanroom init`.
- [x] C5 TEARDOWN.md, SPEC.md, evidence.md (confidence 1-10), NOTES.md and planted-failures templates; run-team.ps1/.sh.
- [x] C6 `forge-workbench inspect`: target identification and method/tool/REA routing for files and app folders.
- [x] C7 Evidence status (observed/inferred/unknown, open questions, verifier RESULT) in `forge-workbench resume`.
- [x] C8 Suggested `/goal` line for the next documented task, using the project's documented test command.
- [x] C9 Effort per phase and clean-room roles in `routing/model-policy.json`.
- [x] C10 Clean-room devcontainer with default-deny outbound firewall and wall checks.
- [x] C11 Agent-directed text: flagged by `forge-workbench inspect`, recorded by the analyst, covered in RE skills and `wb-llm-redteam`.
- [x] C12 `wb-behavior-teardown` skill (screens, probes, frame measurement, sanitized HAR, numbered acceptance checks).
- [x] C13 54 new references (identification/analysis tools, rebuild stack, courses, books, papers) with `book`/`paper`/`course` kinds.
- [x] C14 `docs/RE_LEARNING_PATH.md`, REA setup notes, `ida-pro-mcp`, and REA/Ghidra/Java detection in `forge-workbench doctor`.

## Backlog D1-D12: ideas applied from curated references (delivered 2026-11-10)

Each item names the reference whose README suggested the idea; no external code was copied, cloned or executed.

- [x] D1 `forge-workbench handoff plan`: self-contained execution plan with exact source location, verification command, stop conditions and a planner/executor model-routing recommendation (shadcn/improve).
- [x] D2 Source revision recorded in every handoff, `head_change` in session deltas and `forge-workbench handoff check [--plan FILE]` with exit codes for current/drifted/unknown (shadcn/improve).
- [x] D3 `rejections` list in the private state, shown in handoffs and plans so discarded findings are not raised again (shadcn/improve).
- [x] D4 Decision `source`, retraction with a required reason instead of deletion (gbrain).
- [x] D5 "Known gaps" section in handoffs, plans and exports: what the scan does not know (gbrain).
- [x] D6 Decision `last_verified` and `confidence`, with unverified/stale decisions reported (COG).
- [x] D7 `forge-workbench handoff claim`: one owner per task, refused for a second owner until released (ai-memory).
- [x] D8 Reference `reviewed` dates and `license` notes; `forge-workbench references --unreviewed` (COG; RM-013 partial).
- [x] D9 Wiki export `index.md`, `gaps.md` and append-only `log.md` (Karpathy LLM Wiki).
- [x] D10 `forge-workbench handoff lint`: orphaned tasks, blocked tasks without a blocker, duplicate titles, closed tasks still claimed, unverified/stale decisions (Karpathy LLM Wiki).
- [x] D11 Skills: isolated verifier and rejection log in `wb-change-review` and `wb-oracle-testing`; plan/claim/drift procedure in `wb-context-handoff` (COG, shadcn/improve).
- [x] D12 Skills: declared task modes and baseline comparison in `wb-ux-research` and `wb-ui-accessibility` (flawless-ui-ux).

Fix found by D1: two documented items mentioning the same task ID made the second `forge-workbench resume` fail with a duplicate-ID error; the first mention now defines the task.

## Self-evolution backlog (AE-01 to AE-12: catalog dogfooding)

- [x] AE-01 `forge-workbench map`: deterministic AST and manifest project mapper (`src/forge_workbench/project_map.py`, `--save` writes `.ai-workbench/PROJECT_MAP.json` and `PROJECT_MAP.md`) (Graphify-Labs/graphify, Understand-Anything).
- [x] AE-02 Add `forge-workbench handoff hypothesis` (open/confirmed/refuted + file/line evidence) to `state.json` v2 (storytold/craft-anything).
- [x] AE-03 `--max-tokens` deterministic context budget compaction for `forge-workbench handoff plan` and `forge-workbench resume` (microsoft/TokenEconomizer).
- [x] AE-04 Anti-boilerplate "Humanizer Check" lint rules for vague/inflated prose in `forge-workbench skills lint` (blader/humanizer).
- [x] AE-05 Self-contained SVG architecture & task-dependency graph tab in `forge-workbench report --html` (cathrynlavery/diagram-design).
- [x] AE-06 Consistent design tokens, keyboard `/` search shortcut and accessibility polish in `html_report.py` (senlindesign/taste-skill, flawless-ui-ux).
- [x] AE-07 Index `skills` (`54` `SKILL.md`) and `handoffs`/`wiki` into `forge-workbench search` FTS5 + optional `sqlite-vec`/`fastembed` (ai-memory, gbrain).
- [x] AE-08 Opt-in `forge-workbench curate --enrich` using `gh` metadata + local Ollama Structured Outputs (`localhost:11434`) to suggest areas, summaries and risks (OmniRoute, LLM Wiki).
- [x] AE-09 Incremental piece-by-piece rewrite mode (`--mode incremental-rewrite`) in `cleanroom init` / `wb-oracle-testing` (erkamyaman/rust-anything).
- [x] AE-10 Security gate (`forge-workbench audit --security`) scanning `.ai-workbench/`, `.mcp.json` and symlinks for accidental secrets or risky hooks (strix, zaproxy, Pentest-Swarm-AI).
- [x] AE-11 Self-contained HTML slide deck export (`forge-workbench handoff export --format slides`) from `state.json` and `PROJECT_MAP` (frontend-slides, ppt-master).
- [x] AE-12 Update `wb-video-pipeline` and `content-creation` with local CPU/8GB-VRAM multimodal workflow (video-use, claude-video, pocket-tts, ZONOS3-Mini).

## Definition of done

For each task:

1. State the intended behavior, scope and a focused check before editing.
2. Implement the smallest coherent change and run that focused check.
3. Run `python -m unittest discover -s tests -v` and `forge-workbench doctor`; record actual outcomes, not inferred success.
4. Update relevant public documentation and the Unreleased changelog for implemented changes.
5. Mark the task complete only after its acceptance criteria pass; record blockers instead of silently skipping requirements.
6. Record the task ID, evidence, unresolved risks and next task in a sanitized completion note below. Keep full handoffs and command logs private.

Documentation-only planning does not increment the product version. Release gates supplement task checks: package installation, runtime compatibility and pilot evidence must be executed when their milestone requires them.

## Versioning and source control

- Use semantic versioning. Before 1.0, minor releases may change contracts only with explicit migration notes; patch releases must remain backward compatible.
- Use `0.x.y` patch releases for fixes, packaging corrections and compatible maintenance; use the planned minor releases for coherent feature increments.
- After 1.0, incompatible CLI/schema/ownership changes require a major release; additive features use a minor release.
- Keep pyproject.toml, README.md and CHANGELOG.md aligned when preparing a release. Planning targets are not release announcements.
- Add implemented changes under Unreleased first; move them to a dated release section only after release verification.
- Propose small commits with task IDs, such as `fix(packaging): include capability assets (RM-003)`. Create branches, commits and tags only when explicitly requested.
- Before staging, inspect the exact diff and file list; never stage private catalogs, stars, bookmarks, tokens or live project handoffs. Avoid blanket staging.
- Create a `vX.Y.Z` tag and publish only with explicit authorization. Existing unrelated changes must not be reverted or bundled into a release.

## Next-session procedure

1. Read AGENTS.md, README.md, docs/ARCHITECTURE.md and this roadmap.
2. Run `forge-workbench resume . --dry-run`, inspect Git status and review the latest completion note.
3. Run `forge-workbench handoff plan .` to identify the next eligible task, then check its dependencies and acceptance criteria here.
4. Confirm the task's local behavior and baseline checks; implement and validate only that scope.
5. Update this queue and the completion note before ending. Suggest the next eligible task and leave version control actions pending unless authorized.

The resume scan reports at most 60 pending checklist items (`PENDING_SCAN_LIMIT`) and flags truncation in the handoff. Read the complete roadmap for dependencies and acceptance criteria.

## Completion notes

These dated notes retain the package and command names used when each check ran. Current commands and source paths are documented above and in README.md.

Planning baseline: roadmap expanded from the original M0-M4 themes into versioned tasks. The delivered historical baseline was v0.3.0; current package metadata declares unreleased v0.4.0.dev0. No future capability is marked delivered by planning alone.

RM-001 completed: reconciled the 12 CLI commands, adapter evidence levels, current continuity limits and source-checkout installation guidance; replaced the outdated Codex milestone queue with this roadmap. Corrected the generated guide from `aiwh resume --project .` to `aiwh resume .` and added regression assertions to the existing bootstrap test. Evidence: 11 focused tests and 24 full-suite tests passed; `aiwh --help` matches the command reference; `aiwh doctor` completed; no editor errors in the touched Python files. Release status: Unreleased, version 0.3.0 unchanged; no commit, tag or publication. Remaining gates: real-runtime compatibility and standalone distribution are still unverified, not blockers for this documentation task. Next: RM-002 registry validation.

RM-002 completed: canonical registry validation now rejects malformed/duplicate skill metadata, malformed/duplicate JSON, invalid profile lists, empty role templates, missing source directories/catalog files and unresolved skill/role/MCP IDs. MCP entries require explicit disabled-by-default booleans. The registry return structure and preservation of user-modified installed skills remain unchanged. Evidence: reproduced acceptance of a skill without description before the fix; 10 isolated registry tests and 34 full-suite tests passed after it; `aiwh doctor` accepted the real catalog; no editor errors in changed code or pyproject.toml. Dependency: PyYAML 6.0.3 was already available locally and is now declared; no package download or installation was performed. Release status: Unreleased, version 0.3.0 unchanged; no commit, tag or publication. Remaining gates: dependency distribution and minimum-Python installation must be checked in RM-003. Next: RM-003 packaging verification and CI.

RM-003 completed: RM-003a bundled canonical assets and configured CI; RM-003b passed on Windows using temporary Python 3.10.22 and an isolated PyYAML 6.0.3 wheelhouse. Interpreter, build environment, wheels and smoke-test venv were kept under the system temporary directory; no global installation was made. Built wheel and sdist for the current package declaration v0.4.0.dev0, checked their assets (108 runtime payload files), then installed the wheel into a fresh venv with `--no-index` and the local wheelhouse. The installed-package smoke covered CLI help, profiles/areas/capabilities, dry-run and applied bootstrap in a spaced path, idempotence, audit/recommend/resume/attach and `doctor`. The 49-test suite passed on Python 3.10.22 with `DeprecationWarning` visible; `aiwh doctor` also passed. A first smoke exposed omitted `game-porting/catalog.json`; `pyproject.toml` and the verifier were corrected and the clean smoke then passed. Hosted GitHub Actions were not run or observed; only their workflow configuration was checked. Release status: unreleased v0.4.0.dev0; no commit, tag or publication. Next: RM-004. Before any release tag, reconcile provisional milestone targets with the current package version.

RM-004 completed: added `.ai-workbench/managed-files.json` version 1 with project-relative SHA-256 entries; bootstrap returns added/unchanged/changed/conflicting categories and manifest create/update/unchanged status. Preview does not create the target project or write files, and project creation preview matches apply for file classifications, including private resource attachments. Existing manifest-owned edits and differing legacy generated files are reported and preserved; invalid manifests fail before other project writes. First-time instruction and ignore-list additions use preserving merges. No deletion or rollback is claimed. Evidence: six focused manifest tests passed; all 31 `test_workbench.py` tests and all 55 repository tests passed; `aiwh doctor` passed; no code diagnostics remain. The only editor diagnostic is the unchanged README table's MD060 style warning. Release status: Unreleased, package declaration v0.4.0.dev0; no commit, tag or publication. Next: RM-005 capability update/removal.

RM-005 completed: re-running `aiwh init` is the explicit update action and updates only files whose current hash matches the manifest. Added `aiwh managed remove PROJECT [--dry-run]`: hash-verified exclusive files are removed; AGENTS/CLAUDE markers and the appended `.gitignore` block are stripped while remaining user text is retained. Changed, missing-provenance, symlinked or structurally unrecognized paths are preserved/reported; removal keeps conflicting hashes in the manifest, forgets already-missing entries, leaves empty parent directories and never removes handoffs, state, game-port plans or other unmanifested files. Evidence: 10 focused `ManagedManifestTests` and all 59 repository tests passed; `aiwh doctor` passed; no code diagnostics remain. The only editor diagnostic is the unchanged README table's MD060 style warning. Release status: Unreleased v0.4.0.dev0; no commit, tag or publication. Next: RM-006 recoverable writes.
RM-006 completed: managed writes, removals and manifest changes use a private transaction journal with preimage backups and atomic target replacement. A subsequent mutating init/remove rolls back an interrupted transaction; rollback verifies expected/current hashes, is retryable if interrupted, and preserves intervening user changes as a hard failure. Dry-run refuses a pending transaction without mutation; a committed journal only cleans backups. Evidence: two focused failure-injection tests passed for init/remove partial failure, recovery interrupted and retried, Unicode/spaced path and pending-transaction dry-run; all 61 repository tests passed; `aiwh doctor` passed; `aiwh resume . --dry-run` identified RM-007 as next; no code diagnostics remained. The only editor diagnostic was the unchanged README table's MD060 style warning. Release status: Unreleased v0.4.0.dev0; no commit, tag or publication. Next: RM-007 versioned continuity schema.
RM-007 completed: `resume` now writes private `.ai-workbench/state.json` schema version 1, separating refreshed observations from persistent tasks, explicitly approved decisions and selected/rejected resources. Tasks retain stable IDs, status, blockers, risks and milestone outcomes; explicit checklist IDs are reused and other IDs derive deterministically from source path/title. Unversioned state migrates non-destructively under `legacy_observation`; corrupt, malformed and future schemas fail before changing either handoff file. State replacement is atomic. Evidence: four focused continuity-state tests passed, including repeated resume, private-record preservation, legacy snapshot retention, no inferred usefulness and fail-closed corruption/future-schema handling; all 64 repository tests passed; `aiwh doctor` passed; `aiwh resume . --dry-run` identified RM-008 as next; no diagnostics in touched Python files; `git diff --check` passed (Git emitted only LF/CRLF conversion warnings). Risk/limit: records are maintained in the private JSON by the user/agent; no dedicated editing CLI exists, and bounded history is deferred to RM-008. Release status: Unreleased v0.4.0.dev0; no commit, tag or publication. Next: RM-008 bounded snapshot history and session deltas.
RM-008 completed: upgraded private continuity state to schema v2, migrating v1 without dropping records; `resume` keeps at most 10 snapshots and writes the latest delta to both state.json and CONTEXT.md. Comparisons separate observed Git-status path/pending-item changes from blocker/status changes and explicit decision/resource records. Resource outcomes without user-confirmed usefulness remain unknown, selection does not imply use/success, and dry-run leaves history unchanged. Evidence: focused migration and three-session comparison tests passed, including added/resolved file status, blockers, task-status and usefulness changes, unknown outcomes, bounded history and dry-run; all 66 repository tests passed; `aiwh doctor` passed; `aiwh resume . --dry-run` identified RM-009 as next; no diagnostics in touched Python files; `git diff --check` passed with only LF/CRLF warnings. Risk/limit: observed file deltas reflect tracked Git status and do not hash file contents; untracked files remain excluded by the existing scan. Release status: Unreleased v0.4.0.dev0; no commit, tag or publication. Next: RM-009 task-ready handoffs.

Roadmap proposal incorporated: user-provided analysis identifies the next product opportunity as Contextual Resource Intelligence, not another bookmark/star importer. Local source confirms existing read-only imports, profile detection and deterministic keyword/category ranking; learning from feedback, comparing alternatives, and durable resource decisions are not implemented yet. RM-015 now prioritizes explainable task/project ranking and a non-activating Skill/MCP comparison; RM-007/RM-009 preserve decisions, selected resources, user-confirmed usefulness, reasons and limits for cross-session handoff. Project Knowledge Packs and structured Knowledge Feedback remain a later P2, gated on the core state schema and evidence that recommendations are useful. Local Semantic Search remains P3 and optional, after deterministic baselines; no paid provider or external content execution is assumed. The proposal's personal bookmark/star inventory and counts are intentionally not copied into this repository. This was a planning-only update; the next task at that point remained RM-003b.

D1-D12 completed (2026-11-10): applied ideas from seven curated references to the continuity core; see the backlog section for the item list. Evidence: 18 new tests in `tests/test_handoff.py`; all 125 repository tests passed on Windows/Python 3.14; `aiwh doctor` passed; `aiwh handoff plan .` selected RM-009 at `docs/ROADMAP.md:69`. Only the READMEs of the references were read; licenses are as stated there. Risk/limit: state records are still edited by hand except for claims; plans recommend model routing but no runtime was launched to confirm a cheaper model can execute one; RM-009 and RM-013 remain partial. Release status: Unreleased v0.4.0.dev0; no commit, tag or publication. Next: RM-009 remainder (task dependencies) or RM-010.

RM-025 and RM-026a delivered in the working tree. CLI regression checks verify that useful feedback can move a resource from second to first for a similar task, stays scoped to the project, and stops boosting after a `not_useful` rating. The ranking comparison is available via `--no-feedback`. RM-026 tracks the wider quality baseline. Release status remains Unreleased.

RM-026, RM-027, RM-028 and RM-029a delivered in the working tree. All 234 tests passed on Windows. The offline ranking benchmark covers the screenshot terminology change and feedback comparison. Sync tests confirm preservation after a failed source and an interrupted catalog replacement. The wheel and source archive passed the payload checks, and the installed wheel verified a feedback promotion from second to first. Release status remains Unreleased.

RM-029 and RM-013a completed on 2026-11-28. All 237 tests passed on Windows/Python 3.10.22 with PyYAML 6.0.4. The wheel and source distribution passed the 169-file payload check. In a second isolated environment, the wheel installed offline from the local wheelhouse, and a useful rating promoted a resource from second to first. The Playwright MCP pilot records dated upstream requirements and a license in the curated catalog. Local execution of the server was outside this review. Next, expand compatibility evidence in RM-013. Release status remains Unreleased.

RM-013b and RM-017a completed on 2026-11-28. Ten curated references now link to official requirements and license evidence. The evidence queue remains available for the rest of the catalog. Windows lifecycle rehearsal passed all ten adapter/scenario combinations in disposable projects on Python 3.10.22. Repeated previews kept files intact, and removal preserved original instructions, ignore entries and private handoffs. All 238 tests passed. The wheel and source archive passed verification from the isolated wheelhouse. Runtime discovery in user projects remains RM-017. Release status remains Unreleased.

RM-017b and RM-020a completed on 2026-11-28. Codex returned the project instruction marker and skill receipt in separate hosted turns. The control project without the probe skill reported it unavailable. Claude Code startup listed the probe skill, and the real CLI loaded it against a loopback endpoint. After the managed `CLAUDE.md` import fix, the request included both instruction files. Hosted Claude testing remains RM-017c due to the account usage limit. All 238 tests passed on Windows/Python 3.10.22. The `0.4.0.dev0` wheel and source archive passed the 169-file payload check and offline install from a Windows x64 Python 3.10 wheelhouse. The local review bundle includes checksums. Release status remains Unreleased.

RM-013c, RM-020, RM-023 and RM-024a completed on 2026-11-28. The catalog now contains sixteen references with official evidence for both compatibility and licensing. The same `0.4.0rc1` archives passed payload verification and offline installation on Windows 11 x64 with Python 3.10.22, 3.12.10 and 3.14.6. Each ran all 238 unit tests and verified the installed lifecycle, including preservation of a customized skill and private files. All eight review-bundle checksums matched. The stable tag guard was exercised locally with matching, mismatched and candidate versions. Stable release, hosted CI and publication authorization remain open.

RM-013d completed on 2026-11-28. The public catalog has 20 of 638 entries with both compatibility and license sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The review was based on upstream sources. Runtime checks for these references are outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013e completed on 2026-11-28. The public catalog has 24 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The OCR and document-processing requirements were verified in upstream documentation. Runtime checks for these references are outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013f completed on 2026-11-28. The public catalog has 28 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. Runtime checks for these references were outside this documentary review. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013g completed. The public catalog has 32 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The compatibility findings reflect upstream release metadata and documentation. Runtime checks for these references were outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013h completed. The public catalog has 36 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. Graphics and animation requirements were checked against official documentation and release metadata. Runtime checks for these references were outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013i completed. The public catalog has 40 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The compatibility and license evidence comes from official docs, package metadata and release source. Runtime checks for the four references were outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013j completed. The public catalog has 44 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The review used upstream requirements and licensing terms. Runtime checks for the four references were outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013k completed. The public catalog has 48 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The n8n compatibility entry uses the tagged CLI manifest because its Node.js minimum differs from the general npm setup guide. Runtime checks for the four references were outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013l completed. The public catalog has 52 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The MCP review used tagged source and published package metadata. These four integrations were reviewed from documentation without installation or execution. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013m completed. The public catalog has 56 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The Appium Inspector entry keeps its catalog ID and now links to the official repository. The review used official documentation and release metadata. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013n completed. The public catalog has 60 of 638 entries with both evidence sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The review used official release and setup documentation and recorded Stirling PDF's component-level licensing. Runtime validation of the four references was outside this pass. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013o completed. Six numerical and audio Python libraries now have official compatibility and licensing sources. The public catalog reached 66 of 638 entries with both sources, and `aiwh references --check` passed. The evidence is based on release metadata and documentation. Release status remains Unreleased. Next: RM-013p web animation and audio.

RM-013p completed. Six web animation and audio references bring the public catalog to 72 of 638 entries with both evidence sources. Across RM-013n through RM-013p, 16 references gained both sources. The generated reference document is current, `aiwh doctor` passed and all 240 unit tests passed on Windows. The curations used public upstream documentation and release metadata. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013q completed. Twenty references gained compatibility and license sources, bringing the public catalog to 92 of 638 entries with both. The review used upstream documentation, release assets and package metadata. The generated reference guide, `aiwh doctor` and the Windows unit test suite all passed. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013r completed. The public catalog now has compatibility and license sources for 112 of 638 references, including 20 from this batch. The N8AO 2.1.0 license file and package manifest disagree, so its catalog entry records both declarations. The generated guide matched the catalog, `aiwh doctor` passed and all 240 unit tests passed on Windows. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013s completed. The public catalog now has compatibility and license sources for 132 of 638 references, including 20 from this batch. The GSAP and RAG Techniques entries identify their upstream license restrictions. The generated guide matched the catalog, `aiwh doctor` passed and all 240 unit tests passed on Windows. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

RM-013t completed. The existing public catalog now has compatibility and license sources for 232 of 638 references, including 100 from this batch. The review used official release assets, package manifests and documentation. It captures different terms for code, weights and bundled components when documented. The generated guide matched the catalog, `aiwh doctor` passed and all 240 unit tests passed on Windows. Release status remains Unreleased. Continue RM-013 from the remaining evidence queue.

Forge Workbench migration was validated in the local working tree on 2026-12-04. Personal favorites and public GitHub Stars remain separate; the distribution, import package, CLI, packaging verifier and current guidance use the Forge identity. The legacy private home is copied on first use, while project `.ai-workbench/` state remains stable. Python 3.12.10 and 3.14.6 each ran 257 tests (256 passed, one symlink test skipped); the clean wheelhouse verifier passed wheel/sdist checks and an isolated installation. See [FORGE-MIGRATION-REPORT.md](FORGE-MIGRATION-REPORT.md). No tag or release was created.

When completing implementation work, append a short sanitized entry using: task ID; implemented behavior; checks and observed outcome; release status; blockers/risks; next task. Do not store raw private handoffs here.

## Deferred opportunities

Reassess these after the core pilot, rather than automatically adding them to the critical path:

- P2 Project Knowledge Packs: generate a small, user-approved project-local collection of relevant references and approved skills after RM-015 ranking and RM-007/RM-009 state/ownership contracts are stable. Keep it private, inspectable, refreshable and removable; never copy external repository code or silently install MCPs.
- P3 Local Semantic Search: evaluate an optional local/custom embedding or model only after deterministic Resource Intelligence has measured baselines and a defined privacy/resource budget. Maintain offline deterministic fallback; no mandatory paid provider.
- Explicit native MCP/plugin configuration with plan, approval, health check and reversible ownership; no automatic credential management.
- Optional recurring audits and native startup hooks, disabled by default, with cancellation and uninstall tests.
- Native subagent definitions only where documented runtime support exists; role templates remain templates until verified.
- Optional read-only project dashboard or graph navigation driven by demonstrated user needs, not a replacement for the portable CLI.

Do not turn Workbench into a bookmark organizer, agent-chat exporter, cloud control plane or automatic executor of third-party code.
