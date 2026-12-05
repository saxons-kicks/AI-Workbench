"""Explicit, user-approved validation execution with redacted, revision-bound evidence.

Bootstrap, audit and resume remain strictly non-executing. ``forge-workbench validate``
previews the execution plan by default and only runs a command when ``--approve``
is explicitly passed.
"""
from __future__ import annotations

import os
import shlex
import time
from pathlib import Path

from .continuity import (_continuity_state, _git, _write_private_state, ensure_private_folder,
                         inspect_project, state_lock)
from .core import now
from .proc import run_command
from .secret_scan import redact_text

MAX_OUTPUT_CHARS = 4000
MAX_VALIDATION_HISTORY = 10


def redact_secrets(text, *, limit=MAX_OUTPUT_CHARS):
    """Redact common credential patterns (see ``secret_scan``) and bound output length."""
    cleaned = redact_text(text)
    if len(cleaned) > limit:
        half = (limit - 40) // 2
        cleaned = cleaned[:half] + '\n... [output truncated] ...\n' + cleaned[-half:]
    return cleaned


def _split_windows(command):
    r"""Split a Windows command line accepting both quote styles.

    Backslashes are literal (``C:\Program Files\...`` keeps working); inside double
    quotes ``\"`` yields a literal quote. Adjacent quoted/unquoted text is joined.
    """
    parts, current, quote, has_token = [], [], None, False
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif quote == '"' and ch == '\\' and command[i + 1:i + 2] == '"':
                current.append('"')
                i += 1
            else:
                current.append(ch)
        elif ch == '"' or (ch == "'" and not current):
            # Single quotes only quote at the start of an argument; inside a word
            # (e.g. print('x')) they stay literal, as in CommandLineToArgvW.
            quote, has_token = ch, True
        elif ch.isspace():
            if has_token:
                parts.append(''.join(current))
                current, has_token = [], False
        else:
            current.append(ch)
            has_token = True
        i += 1
    if quote:
        raise ValueError('Unterminated quote in validation command')
    if has_token:
        parts.append(''.join(current))
    return [p for p in parts if p]


def _split_command(command):
    if isinstance(command, (list, tuple)):
        parts = [str(x) for x in command if str(x)]
    elif os.name == 'nt':
        parts = _split_windows(str(command or ''))
    else:
        parts = shlex.split(str(command or ''), posix=True)
    if not parts:
        raise ValueError('Validation command must not be empty')
    return parts


def validation_plan(project, command=None, *, timeout=120):
    """Build a read-only execution plan without running any command."""
    if timeout < 1:
        raise ValueError('Timeout must be >= 1 second')
    root = Path(project).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f'Project not found: {root}')
    data = inspect_project(root)
    chosen = command or data.get('test_command')
    if not chosen:
        raise ValueError('No command specified and no documented test command found')
    return {
        'project': str(root),
        'command': chosen,
        'argv': _split_command(chosen),
        'cwd': str(root),
        'timeout': timeout,
        'head_commit': data.get('head_commit'),
        'working_tree_dirty': bool(data.get('working_tree_changes')),
        'approved': False,
        'status': 'not_run',
        'executed': False,
    }


def evaluate_evidence(project, evidence):
    """Evaluate whether recorded validation evidence is still current or stale."""
    if not isinstance(evidence, dict) or evidence.get('status') in (None, 'not_run'):
        return {'effective_status': 'not_run', 'stale': False, 'reason': 'No validation run recorded.'}
    root = Path(project).expanduser().resolve()
    current_head = _git(root, 'rev-parse', '--verify', 'HEAD') or None
    dirty = bool(_git(root, 'status', '--porcelain=v1', '-uno').splitlines())
    recorded_head = evidence.get('head_commit')
    reasons = []
    if recorded_head and current_head and recorded_head != current_head:
        reasons.append(f'HEAD moved from {recorded_head[:12]} to {current_head[:12]}')
    elif recorded_head and not current_head:
        reasons.append('Git revision is no longer readable')
    if dirty and not evidence.get('working_tree_dirty'):
        reasons.append('working tree has uncommitted changes since validation')
    elif dirty and evidence.get('working_tree_dirty'):
        reasons.append('working tree was dirty during or after validation')
    return {
        'effective_status': 'stale' if reasons else evidence['status'],
        'recorded_status': evidence['status'],
        'stale': bool(reasons),
        'reason': '; '.join(reasons) if reasons else 'Matches recorded revision.',
    }


def run_validation(project, command=None, *, timeout=120, approve=False):
    """Preview or (when ``approve=True``) execute a validation command and store private evidence."""
    plan = validation_plan(project, command=command, timeout=timeout)
    if not approve:
        return plan
    root = Path(plan['project'])
    started = time.monotonic()
    exit_code = None
    try:
        proc = run_command(plan['argv'], cwd=root, timeout=timeout)
        raw_output = (proc['stdout'] or '') + (('\n' + proc['stderr']) if proc['stderr'] else '')
        if proc['timed_out']:
            status = 'timed_out'
            raw_output = (raw_output.rstrip() + '\n' if raw_output.strip() else '') + \
                f'Command timed out after {timeout}s (process tree terminated)'
        else:
            exit_code = proc['returncode']
            status = 'passed' if exit_code == 0 else 'failed'
    except KeyboardInterrupt:
        status = 'cancelled'
        raw_output = 'Validation cancelled by user.'
    except OSError as exc:
        status = 'failed'
        raw_output = f'Failed to launch command: {exc}'

    duration = round(time.monotonic() - started, 3)
    evidence = {
        'command': plan['command'],
        'cwd': plan['cwd'],
        'timeout': timeout,
        'status': status,
        'exit_code': exit_code,
        'timestamp': now(),
        'duration_seconds': duration,
        'head_commit': plan['head_commit'],
        'working_tree_dirty': plan['working_tree_dirty'],
        'output': redact_secrets(raw_output),
    }

    folder = root / '.ai-workbench'
    ensure_private_folder(folder)
    state_path = folder / 'state.json'
    observation = inspect_project(root)
    with state_lock(folder):
        state = _continuity_state(observation, state_path)
        history = list(state.get('validation_history', []))
        history.append(evidence)
        state['validation'] = evidence
        state['validation_history'] = history[-MAX_VALIDATION_HISTORY:]
        _write_private_state(state_path, state)
    return {**evidence, 'approved': True, 'executed': True}
