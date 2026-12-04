# Agent compatibility and sources

## Evidence levels

Workbench implements file adapters. Runtime discovery and instruction precedence are tracked separately from file-level verification.

| Agent | Implemented skill path | Detected CLI / Version (2026-11-28) | Synthetic path contract | Real-runtime discovery/workflow |
| --- | --- | --- | --- | --- |
| Codex | `.agents/skills/` | `codex-cli 0.172.0` | Covered by `test_native_paths` | Hosted response followed `AGENTS.md` and used a discovered skill |
| Claude Code | `.claude/skills/` | `2.1.332 (Claude Code)` | Covered by `test_native_paths` | Native discovery and instruction loading observed. Hosted response was blocked by the usage limit |
| Google Antigravity | `.agents/skills/` | Not probed by CLI | Covered by `test_native_paths` | Unverified |
| Hermes Agent | `.agents/skills/` | `Hermes Agent v0.23.1 (2026.9.24)` | Covered by `test_native_paths` | Unverified |
| OpenClaude | `.openclaude/skills/` | Not probed by CLI | Covered by `test_native_paths` | Unverified |

`test_preserves_custom_agents_and_can_run_twice` checks generated files and idempotence for the three distinct directories through `--agent all`; it does not launch any agent. `test_opt_in_global_activation_is_reversible` exercises the global managed block with a temporary Codex home, not every runtime's configuration.

On 2026-11-28, the Workbench CLI passed init, resume, profile update and managed removal for all five adapters on two disposable Windows projects with spaces and Unicode in their paths. The frontend fixture used `package.json` and `npm test`. The backend fixture used `pyproject.toml` and `python -m unittest discover -s tests`. For each scenario, adapters recorded the same test command, test indicators and pending task. Removal preserved the original `AGENTS.md`, `CLAUDE.md` and `.gitignore` bytes and retained the private handoff. These checks exercised the Workbench CLI under Python 3.10.22.

### Windows runtime checks on 2026-11-28

Workbench initialized separate temporary Git repositories for each agent and installed a synthetic skill through `aiwh skills import`. The project rule and skill body contained different markers absent from the prompts.

- **Codex.** An authenticated `codex exec` turn returned the answer format specified in `AGENTS.md`. A second turn returned the receipt from the runtime-listed skill using the project-scoped `workspace-write` sandbox. A separate project without the skill returned `SKILL_UNAVAILABLE`. The initial read-only run honored the project rule but blocked the shell read needed for the skill body.
- **Claude Code.** Startup output in regular print mode listed the project skill and its slash command. The hosted account was at its usage limit. With an isolated Claude config and a loopback test endpoint, the real CLI invoked its native skill tool and included the receipt from the skill body in the next request. The first request originally contained only `CLAUDE.md`. After applying the Workbench update, it contained both `CLAUDE.md` and the shared `AGENTS.md` import. The loopback response was scripted. It verifies prompt assembly and skill loading, while hosted adherence to the project rules remains pending.

`forge-workbench doctor` reports executable detection for Git, GitHub CLI, Codex, Claude, Hermes, REA, Node and Java, and whether `GHIDRA_INSTALL_DIR` and `JAVA_HOME` are set. It neither launches those agents nor checks their versions, discovery, trust settings or instruction precedence. It does not probe Antigravity or OpenClaude executables.

Real-runtime verification is tracked in RM-016/RM-017 in [the roadmap](ROADMAP.md). When performed, record runtime version, date, scenario and observed result; leave unavailable runtimes explicitly unverified.

## Adapter behavior

`init --agent` accepts `codex`, `claude`, `antigravity`, `hermes`, `openclaude` and `all`. The `all` option writes the three distinct skill paths above. The Claude managed block imports the shared file with `@AGENTS.md` and keeps existing Claude-specific instructions in place. Rerun `forge-workbench init . --agent claude --dry-run` to preview this update on an existing managed project. See [Claude Code’s shared instructions guidance](https://code.claude.com/docs/en/memory#share-one-file-with-other-coding-tools).

`global-integration` is implemented only for Codex, Claude and Antigravity. It previews by default; `--apply` writes the managed instruction block and `--disable --apply` removes it. This is an instruction adapter, not an automatic native execution hook. Workbench does not install Antigravity rules or grant Hermes repository trust.

## Reference sources

These references informed the existing mappings. They were not revalidated against current vendor documentation during RM-001; reconfirm paths and runtime requirements before claiming compatibility after an upgrade:

- Codex: `AGENTS.md` and `.agents/skills/<skill>/SKILL.md`; [VS Code Agent Skills](https://code.visualstudio.com/docs/agent-customization/agent-skills).
- Claude Code: `CLAUDE.md` and `.claude/skills/<skill>/SKILL.md`; [Anthropic Agent Skills](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview).
- Google Antigravity: `AGENTS.md`, `.agents/skills/`, `.agents/rules/` with YAML triggers for rules; [Antigravity Rules](https://antigravity.google/docs/rules/). Forge Workbench does not install rules yet.
- Hermes Agent: `.agents/skills/`, project discovery and `hermes skills trust` in the project; [Hermes Skills](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills).
- OpenClaude: `.openclaude/skills/` and optional shared `~/.agents/skills` support; [OpenClaude Skills](https://github.com/Twigpine/openclaude/blob/main/docs/skills.md).

Codex, Claude and other agents may discover different subsets. Forge Workbench does not claim that role templates are native subagents; adapters for native subagent definitions are future scope.
