# Security and privacy

No secret, browser bookmark or private handoff is required for project area discovery. `forge-workbench recommend` reads bounded local filenames and selected project metadata. It does not access the network or execute project code.

External integrations (MCP servers and plugin candidates) are never activated by `recommend`, `init` or `resume`. User must configure credentials and permissions explicitly in each agent.

GitHub star import uses an already authenticated `gh` installation and stores the resulting catalog outside the repository. Browser bookmark import is read-only and optional. Keep `~/.forge-workbench/`, legacy `~/.ai-workbench-hub/`, `.ai-workbench` handoffs, `.env` files and tokens out of commits and releases.

Report suspected vulnerabilities through GitHub private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability** (maintainers must enable this under Settings > Code security). Do not open a public issue for a vulnerability, and avoid descriptions that include exploitable secrets.

Release artifacts are built by a read-only verification job and published from a separate job that requires approval in the `release` environment. Releases carry SHA-256 checksums and GitHub build provenance attestations that can be checked with `gh attestation verify`.
