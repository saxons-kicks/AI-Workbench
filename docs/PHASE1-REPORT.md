# Phase 1 technical report — AI Workbench

This phase ran before the Forge Workbench rename. Code paths and command examples below use the final names; the baseline checks used the former `aiwh` command.

## Baseline and scope

Before the changes, the private catalog imported Chromium/HTML bookmarks and the account's GitHub starred repositories. `github:starred` recorded the import source, while numeric `stars` came from GitHub `stargazers_count`. The catalog had URL deduplication, categories, atomic writes, and an offline HTML explorer, but no personal favorite state or commands. The Python 3.14.6 unit suite, `forge-workbench resume . --dry-run`, strict skill lint, reference generation check, and handoff lint passed on the clean baseline.

## Changes

- `src/forge_workbench/favorites.py` stores personal favorites in private `favorites.json`, independent of `catalog.json` and GitHub Stars. Project directories use resolved paths, resources/tools use canonical URLs (catalog IDs resolve to those URLs), and skills, profiles, agents, areas, MCPs, and plugins use validated catalog IDs. Add/remove operations are idempotent, serialized with the existing catalog lock, and written through an atomic replace. Invalid input cannot replace existing data.
- `forge-workbench favorite add|remove|list|open` provides categories, kind/category filters, title/date sorting, JSON output, and direct paths/links for quick access. The list covers all supported favorite kinds. `--home` moves the private store together with the catalog.
- `forge-workbench report --html` marks saved catalog resources, offers favorite/category filters, GitHub Star sorting and minimum count filtering, and a clear empty result message. The default private `catalog.html` refreshes after favorite changes and successful syncs if it already exists. Custom report paths are explicit snapshots. CLI operations return success/no-change feedback and surface invalid data as a concise error.
- GitHub imports now distinguish a missing/invalid `stargazers_count` from a genuine zero. A refresh that omits the count retains a previous known value; a valid zero updates it. The existing partial-sync behavior retains previously imported resources when a source fails.

## Validation

- Python 3.14.6: full `python -m unittest discover -s tests -v` passed after implementation.
- Python 3.12: editable install with declared PyYAML dependency in a clean virtual environment; 246 tests passed.
- Focused tests cover duplicate prevention, persistence across catalog refresh, add/remove, category filters, malformed input, HTML reflection, and missing/zero GitHub Stars.

No external provider, MCP, or system-wide configuration is required. No private catalog or favorite data belongs in the repository.
