# Private data migration

Forge Workbench uses `~/.forge-workbench` for new private catalogs. On the first use of the private home, if that directory is absent and the legacy `~/.ai-workbench-hub` exists, it copies the legacy directory to the new location. The old directory is retained. Repeating the operation leaves the new directory unchanged. If both directories already exist, Forge Workbench uses the new one and does not merge or overwrite either. A link or junction inside the legacy directory stops the copy before creating the new home.

`FORGE_WORKBENCH_HOME` selects a private directory explicitly. `AIWH_HOME` remains accepted when the new variable is unset; `--home PATH` selects the directory for a single command. Explicit locations are not migrated automatically.

Project `.ai-workbench/` directories, `AIWH` instruction markers, and `aiwh-*` handoff schema identifiers remain stable compatibility formats. Existing state, managed-file ownership, and interrupted transaction recovery continue to use those paths. No project state is moved or overwritten during installation.

To roll back, use the prior CLI with `AIWH_HOME` pointing to `~/.forge-workbench` for the current copied data, or unset it to read the untouched legacy directory. Keep the project `.ai-workbench/` directory in place. Changes made after the copy do not automatically sync back to the legacy home.
