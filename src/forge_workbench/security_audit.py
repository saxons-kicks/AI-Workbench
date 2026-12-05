"""Non-executing workspace security gate for Forge Workbench artifacts and agent configs."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .secret_scan import scan_text
from .skilltools import RISK_PATTERNS

MAX_AUDIT_FILES = 200
MAX_AUDIT_BYTES = 512 * 1024
SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', '__pycache__', '.mypy_cache', '.pytest_cache'}


def security_audit(project):
    """Scan Workbench, MCP and agent-skill files for secrets, symlinks and risky patterns."""
    root = Path(project).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f'Project not found: {root}')

    findings = []
    checked = 0
    truncated = False

    def add(rule, path, detail):
        findings.append({'rule': rule, 'path': str(path), 'detail': detail})

    targets = [root / 'AGENTS.md', root / 'CLAUDE.md', root / '.mcp.json']
    for folder in ('.ai-workbench', '.agents/skills', '.claude/skills', '.openclaude/skills'):
        base = root / folder
        if base.is_symlink():
            add('symlink-risk', folder, 'Agent/Workbench directory is a symlink.')
            continue
        if not base.is_dir():
            continue
        for current, dirnames, filenames in os.walk(base, followlinks=False):
            here = Path(current)
            kept = []
            for name in sorted(dirnames):
                sub = here / name
                if sub.is_symlink():
                    add('symlink-risk', sub.relative_to(root).as_posix(), 'Symlinked directory inside agent directory.')
                elif name not in SKIP_DIRS:
                    kept.append(name)
            dirnames[:] = kept
            for name in sorted(filenames):
                item = here / name
                if item.is_symlink():
                    add('symlink-risk', item.relative_to(root).as_posix(), 'Symlinked file inside agent directory.')
                    continue
                if len(targets) >= MAX_AUDIT_FILES + 3:
                    truncated = True
                    break
                targets.append(item)
            if truncated:
                break
        if truncated:
            break

    for path in targets:
        if checked >= MAX_AUDIT_FILES:
            truncated = True
            break
        if path.is_symlink():
            add('symlink-risk', path.relative_to(root).as_posix(), 'Config file is a symlink.')
            continue
        if not path.is_file() or path.stat().st_size > MAX_AUDIT_BYTES:
            continue
        checked += 1
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding='utf-8', errors='replace')
        secrets = scan_text(text)
        if secrets:
            kinds = ', '.join(sorted({hit['rule'] for hit in secrets}))
            lines = ', '.join(str(line) for line in sorted({hit['line'] for hit in secrets})[:5])
            add('secret-exposure', rel,
                f'Potential credential or token literal detected ({kinds}) on line(s) {lines}.')
        if not rel.startswith('.ai-workbench/'):
            for rule, raw_pat in RISK_PATTERNS.items():
                if re.search(raw_pat, text, re.IGNORECASE):
                    add(f'risky-pattern:{rule}', rel, f'Matched {rule} pattern.')

    wb_dir = root / '.ai-workbench'
    gitignore = root / '.gitignore'
    if wb_dir.is_dir():
        ignored = gitignore.is_file() and '.ai-workbench/' in gitignore.read_text(
            encoding='utf-8', errors='replace').splitlines()
        if not ignored:
            add('unignored-private-state', '.gitignore', '.ai-workbench/ exists without a .gitignore entry.')

    return {'project': str(root), 'ok': not findings, 'files_checked': checked,
            'truncated': truncated, 'findings': findings}
