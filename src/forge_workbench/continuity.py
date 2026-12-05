"""Project continuity inspection, versioned private state, session deltas and handoff markdown."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .core import now
from .handoff_checks import CONFIDENCE_LEVELS, handoff_gaps, open_tasks, parse_day

PENDING_SCAN_LIMIT = 60
GIT_TIMEOUT = 12
# Git messages are localized; ask for untranslated messages so "not a git repository"
# can be told apart from real failures (dubious ownership, timeouts, corruption).
_GIT_ENV_OVERRIDES = {'LANGUAGE': 'en', 'GIT_TERMINAL_PROMPT': '0'}


def _git_env():
    return {**os.environ, **_GIT_ENV_OVERRIDES}


def _git_command(project, args):
    return ['git', '-C', str(project), *args]


def _git_result(project: Path, *args):
    """Run Git read-only. Returns ``(stdout or None, error message or None)``.

    ``stdout`` is None whenever the command failed, timed out or Git is missing, so
    callers can tell a failure apart from an empty (clean) answer. The child never
    inherits stdin (``mcp serve`` uses it for JSON-RPC) and undecodable bytes are
    replaced instead of raising.
    """
    try:
        p = subprocess.run(_git_command(project, args), capture_output=True, stdin=subprocess.DEVNULL,
                           text=True, encoding='utf-8', errors='replace', timeout=GIT_TIMEOUT,
                           check=False, env=_git_env())
    except FileNotFoundError:
        return None, 'git executable not found'
    except subprocess.TimeoutExpired:
        return None, f'timed out after {GIT_TIMEOUT}s'
    except OSError as error:
        return None, f'could not run git: {error}'
    if p.returncode != 0:
        message = (p.stderr or '').strip().splitlines()
        return None, (message[0] if message else f'exit status {p.returncode}')[:300]
    return p.stdout.rstrip('\r\n'), None


def _git_out(project: Path, *args):
    """Git stdout, or None when the command failed."""
    return _git_result(project, *args)[0]


def _git(project: Path, *args):
    """Backward-compatible helper: stdout, or '' on any failure (use ``_git_out`` to tell them apart)."""
    return _git_out(project, *args) or ''


def _not_a_repository(error):
    return bool(error) and ('not a git repository' in error.lower() or error == 'git executable not found')


def _git_count_lines(project: Path, *args):
    """Count output lines without holding the whole listing in memory. ``(count or None, error)``."""
    try:
        process = subprocess.Popen(_git_command(project, args), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=_git_env())
    except FileNotFoundError:
        return None, 'git executable not found'
    except OSError as error:
        return None, f'could not run git: {error}'
    timed_out = threading.Event()

    def _kill():
        timed_out.set()
        process.kill()

    timer = threading.Timer(GIT_TIMEOUT, _kill)
    timer.start()
    count, last = 0, b'\n'
    try:
        stderr_chunks = []
        reader = threading.Thread(target=lambda: stderr_chunks.append(process.stderr.read()), daemon=True)
        reader.start()
        while True:
            chunk = process.stdout.read(65536)
            if not chunk:
                break
            count += chunk.count(b'\n')
            last = chunk[-1:]
        process.wait()
        reader.join(GIT_TIMEOUT)
    finally:
        timer.cancel()
        process.stdout.close()
        process.stderr.close()
    if timed_out.is_set():
        return None, f'timed out after {GIT_TIMEOUT}s'
    if process.returncode != 0:
        message = b''.join(stderr_chunks).decode('utf-8', 'replace').strip().splitlines()
        return None, (message[0] if message else f'exit status {process.returncode}')[:300]
    if last != b'\n':
        count += 1
    return count, None


def _v1_path(path):
    # v1 also quotes paths that contain a space; v2 quotes only special characters.
    return f'"{path}"' if ' ' in path and not path.startswith('"') else path


def _v1_status_line(line):
    """Convert one ``git status --porcelain=v2`` entry to the v1 ``XY path`` form."""
    kind = line[:1]
    fields = {'1': 8, '2': 9, 'u': 10}.get(kind)
    if fields is not None:
        parts = line.split(' ', fields)
        if len(parts) != fields + 1:
            return None
        status = parts[1].replace('.', ' ')
        if kind == '2':
            path, _, original = parts[fields].partition('\t')
            return f'{status} {_v1_path(original)} -> {_v1_path(path)}'
        return f'{status} {_v1_path(parts[fields])}'
    if kind in ('?', '!'):
        return kind * 2 + ' ' + _v1_path(line[2:])
    return None


def git_snapshot(project: Path):
    """Branch, HEAD and tracked working-tree changes from one ``git status`` call.

    Returns a dict with ``repository`` (False when the folder is not a Git work tree
    or Git is missing), ``branch``, ``head``, ``changes`` (v1 porcelain lines) and
    ``error`` (None, or the failure message when Git could not answer).
    """
    out, error = _git_result(project, 'status', '--porcelain=v2', '--branch', '--no-ahead-behind', '-uno')
    if out is None:
        repository = not _not_a_repository(error)
        return {'repository': repository, 'branch': None, 'head': None, 'changes': None,
                'error': error if repository else None}
    branch = head = None
    changes = []
    for line in out.splitlines():
        if line.startswith('# branch.oid '):
            value = line[len('# branch.oid '):].strip()
            head = value if re.fullmatch(r'[0-9a-f]{7,64}', value) else None
        elif line.startswith('# branch.head '):
            value = line[len('# branch.head '):].strip()
            branch = None if value == '(detached)' else value
        elif not line.startswith('#'):
            converted = _v1_status_line(line)
            if converted is not None:
                changes.append(converted)
    return {'repository': True, 'branch': branch, 'head': head, 'changes': changes, 'error': None}


EVIDENCE_FILES = ('NOTES.md', 'analysis/evidence.md', 'lab/NOTES.md', 'lab/analysis/evidence.md',
                  'handoff/SPEC.md', 'lab/handoff/SPEC.md', 'report.md', 'lab/report.md', 'TEARDOWN.md')
TEST_COMMAND = re.compile(r'`((?:python|py|pytest|npm|pnpm|yarn|dotnet|cargo|go|gradle|\./gradlew|mvn|make|bun|deno)'
                          r'\b[^`\n]{0,110}\btest[^`\n]{0,60})`')


def _evidence_status(project):
    """Count observation/inference/unknown tags, open questions and verifier results in known files."""
    files = []
    for name in EVIDENCE_FILES:
        path = project / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        counts = {tag: len(re.findall(rf'^\s*(?:[-*]\s*)?{tag}\b', text, re.IGNORECASE | re.MULTILINE))
                  for tag in ('observation', 'inference', 'unknown')}
        for tag, label in (('observation', 'Observed'), ('inference', 'Inferred'), ('unknown', 'Unknown')):
            counts[tag] += len(re.findall(rf'^\s*[-*]\s*{label}:\s*\S', text, re.MULTILINE))
        questions = 0
        section = re.search(r'^#+\s*(?:\d+\.\s*)?Open questions\s*$(.*?)(?=^#|\Z)', text,
                            re.IGNORECASE | re.MULTILINE | re.DOTALL)
        if section:
            questions = len(re.findall(r'^\s*(?:[-*]|\d+\.|\|)\s*\S', section.group(1), re.MULTILINE))
        result = re.findall(r'^RESULT wrong=(\d+) crash=(\d+)\s*$', text, re.MULTILINE)
        entry = {'path': name, **counts, 'open_questions': questions}
        if result:
            entry['verifier'] = {'wrong': int(result[-1][0]), 'crash': int(result[-1][1])}
        if any(entry[k] for k in ('observation', 'inference', 'unknown', 'open_questions')) or result:
            files.append(entry)
    return files


def _test_command(project):
    for name in ('AGENTS.md', 'CLAUDE.md', 'README.md', 'CONTRIBUTING.md'):
        path = project / name
        if path.is_file() and path.stat().st_size <= 1_000_000:
            match = TEST_COMMAND.search(path.read_text(encoding='utf-8', errors='replace'))
            if match:
                return match.group(1).strip()
    return None


def suggested_goal(data):
    """A Claude Code /goal line for the next documented task: measurable, checked and turn-limited."""
    tasks = data.get('pending_documented') or []
    if not tasks:
        return None
    title = re.sub(r'^\s*[-*]\s*\[\s\]\s*', '', tasks[0]['text']).strip()
    title = title[:160] + ('...' if len(title) > 160 else '')
    check = f'`{data["test_command"]}` passes with no failures' if data.get('test_command') \
        else 'the project test suite passes with no failures'
    return f'/goal {title} is done, {check}, and no unrelated files changed. or stop after 25 turns.'


PENDING_DOCUMENTS = ('NEXT_SESSION.md', 'docs/NEXT_SESSION.md', 'TODO.md', 'docs/TODO.md',
                     'docs/ROADMAP.md', 'docs/PROGRESS.md')
_PENDING_HEADING = re.compile(r'^#{1,6}\s+(next\b|pending\b|todo\b|to do\b|open items\b|remaining\b)',
                              re.IGNORECASE)
_LIST_ITEM = re.compile(r'^(?:[-*]|\d+[.)])\s+(.*\S)')


def _pending_lines(text):
    """Unchecked boxes and TODO markers anywhere, plus top-level list items under a
    heading that starts with Next/Pending/TODO/Open items/Remaining."""
    in_section = in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith(('```', '~~~')):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r'^#{1,6}\s', line):
            in_section = bool(_PENDING_HEADING.match(line))
            continue
        if re.search(r'^\s*[-*]\s*\[\s\]|\bTODO\b', line, flags=re.IGNORECASE):
            yield line.strip()
        elif in_section:
            item = _LIST_ITEM.match(line)
            if item and not re.match(r'\[[xX]\]', item.group(1)):
                yield line.strip()


def inspect_project(project):
    from .workbench import choose_profiles
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f'Project not found: {project}')
    git_errors = []
    snapshot = git_snapshot(project)
    if snapshot['error']:
        git_errors.append({'command': 'status', 'error': snapshot['error']})
    branch = snapshot['branch'] or '(unknown or detached)'
    changes = (snapshot['changes'] or [])[:30]
    head = snapshot['head']
    commits, tracked = [], 0
    if snapshot['repository']:
        if head is not None:  # an unborn branch has no history; that is not a failure
            log, error = _git_result(project, 'log', '-5', '--pretty=format:%h %s')
            if error:
                git_errors.append({'command': 'log', 'error': error})
            commits = (log or '').splitlines()
        tracked, error = _git_count_lines(project, 'ls-files')
        if error:
            git_errors.append({'command': 'ls-files', 'error': error})
            tracked = 0
    common_tests = ('pytest.ini', 'pyproject.toml', 'package.json', 'Cargo.toml',
                    'build.gradle', 'build.gradle.kts', 'gradlew', 'Makefile')
    test_evidence = sorted({name for name in common_tests if (project / name).exists()})
    test_evidence += [name for name in ('tests', 'test', '__tests__') if (project / name).is_dir()]
    instructions = [name for name in ('AGENTS.md','CLAUDE.md','GEMINI.md','README.md','AI-WORKBENCH.md') if (project / name).is_file()]
    todo = []
    for path in (project / relative for relative in PENDING_DOCUMENTS):
        if len(todo) >= PENDING_SCAN_LIMIT:
            break
        if path.is_file() and path.stat().st_size <= 1_000_000:
            for text in _pending_lines(path.read_text(encoding='utf-8', errors='replace')):
                todo.append({'path': str(path.relative_to(project)), 'text': text[:220]})
                if len(todo) >= PENDING_SCAN_LIMIT:
                    break
    data = {'project': str(project), 'generated_at': now(), 'profiles': choose_profiles(project),
            'branch': branch, 'head_commit': head,
            'working_tree_changes': changes, 'recent_commits': commits,
            'tracked_files': tracked, 'test_indicators': test_evidence,
            'instructions': instructions, 'pending_documented': todo[:PENDING_SCAN_LIMIT],
            'pending_scan_limit': PENDING_SCAN_LIMIT,
            'pending_truncated': len(todo) >= PENDING_SCAN_LIMIT,
            'test_command': _test_command(project), 'evidence_status': _evidence_status(project)}
    if git_errors:
        data['git_errors'] = git_errors
    return data


def documented_task_ids(data):
    return {task['id'] for task in _documented_tasks(data)}


def state_gaps(data, state):
    """What the handoff does not know; see ``handoff_checks.handoff_gaps``."""
    return handoff_gaps(data, state, documented_task_ids(data), PENDING_DOCUMENTS)


def _record_sections(data, state):
    """Handoff sections derived from private state records (claims, decisions, rejections, gaps)."""
    lines = []
    claimed = [task for task in open_tasks(state) if task.get('claimed_by')]
    if claimed:
        lines += ['', '## Claimed tasks (do not start these)', '']
        lines += [f'- {task["id"]}: claimed by {task["claimed_by"]}'
                  + (f' at {task["claimed_at"]}' if task.get('claimed_at') else '') for task in claimed]
    if state.get('decisions'):
        lines += ['', '## Approved decisions', '']
        for decision in state['decisions']:
            if decision.get('retracted'):
                lines.append(f'- RETRACTED {decision["id"]}: {decision["text"]} '
                             f'(reason: {decision["retraction_reason"]})')
                continue
            notes = [f'source: {decision["source"]}' if decision.get('source') else 'source: not recorded',
                     f'last verified: {decision.get("last_verified") or "never"}']
            if decision.get('confidence'):
                notes.append(f'confidence: {decision["confidence"]}')
            lines.append(f'- {decision["id"]}: {decision["text"]} ({"; ".join(notes)})')
    if state.get('rejections'):
        lines += ['', '## Rejected findings (do not re-raise)', '']
        lines += [f'- {item["id"]}: {item["text"]} (why: {item["rationale"]})' for item in state['rejections']]
    if state.get('hypotheses'):
        lines += ['', '## Hypotheses', '']
        for h in state['hypotheses']:
            ev = f' — evidence: {h["evidence"]}' if h.get('evidence') else ''
            lines.append(f'- [{h["status"]}] {h["id"]}: {h["text"]}{ev}')
    lines += ['', '## Known gaps', '']
    lines += [f'- {gap}' for gap in state_gaps(data, state)] or ['- No gaps detected by the local scan.']
    return lines


def compact_markdown(text, max_tokens):
    """Deterministically compact Markdown to fit an approximate ``max_tokens`` budget (chars / 4)."""
    if max_tokens is None:
        return text
    if max_tokens < 1:
        raise ValueError('max_tokens must be >= 1')
    char_limit = max_tokens * 4
    if len(text) <= char_limit:
        return text

    sections = []
    current_title = ''
    current_lines = []
    for line in text.splitlines():
        if line.startswith('## '):
            sections.append((current_title, current_lines))
            current_title = line
            current_lines = []
        else:
            current_lines.append(line)
    sections.append((current_title, current_lines))

    low_priority = {
        '## Cautions', '## Next-session procedure', '## Model routing (recommendation)',
        '## Recent commits', '## Tasks passed over', '## Selected resources',
    }

    def _render(secs):
        out = []
        for title, body in secs:
            if title:
                out.append(title)
            out.extend(body)
        return '\n'.join(out).rstrip() + '\n'

    compacted = []
    for title, body in sections:
        if title in low_priority and len(_render(sections)) > char_limit:
            kept = [ln for ln in body if ln.strip()][:2]
            if len([ln for ln in body if ln.strip()]) > 2:
                kept.append('- ... [compacted for token budget]')
            compacted.append((title, ['', *kept] if kept else []))
        else:
            compacted.append((title, body))

    rendered = _render(compacted)
    if len(rendered) <= char_limit:
        return rendered

    note = f'\n... [compacted to ~{max_tokens} tokens]\n'
    cutoff = max(0, char_limit - len(note))
    clipped = rendered[:cutoff].rsplit('\n', 1)[0].rstrip()
    return clipped + '\n' + note


def continuation_markdown(data, agent='codex', delta=None, state=None, *, max_tokens=None):
    lines = ['# Forge Workbench — Project Continuity', '',
             f'Generated: {data["generated_at"]}',
             f'Agent: {agent}',
             f'Profiles: {", ".join(data["profiles"])}',
             f'Git branch: `{data["branch"]}`',
             f'Source revision: `{data.get("head_commit") or "unknown"}`',
             f'Git tracked files: {data["tracked_files"]}', '',
             '## Local evidence', '',
             'These are observations from the local repository, not verified test results.',
             f'- Working-tree entries: {len(data["working_tree_changes"])}',
             f'- Test/build indicators: {", ".join(data["test_indicators"]) or "not detected"}',
             f'- Instruction files: {", ".join(data["instructions"]) or "none"}', '',
             '## Recent commits', '']
    lines += [f'- {x}' for x in data['recent_commits']] or ['- No readable Git history.']
    lines += ['', '## Pending work explicitly documented', '']
    lines += [f'- [{x["path"]}] {x["text"]}' for x in data['pending_documented']] or ['- No TODO items located in standard documents.']
    if data.get('pending_truncated'):
        lines.append(f'- Scan stopped at {data.get("pending_scan_limit")} items; read the full documents for remaining work.')
    goal = suggested_goal(data)
    if goal:
        lines += ['', '## Suggested goal for the next task', '', '```', goal, '```']
    if data.get('evidence_status'):
        lines += ['', '## Evidence status (Observed / Inferred / Unknown)', '']
        for entry in data['evidence_status']:
            line = (f'- {entry["path"]}: {entry["observation"]} observed, {entry["inference"]} inferred, '
                    f'{entry["unknown"]} unknown, {entry["open_questions"]} open questions')
            if 'verifier' in entry:
                line += f'; verifier wrong={entry["verifier"]["wrong"]} crash={entry["verifier"]["crash"]}'
            lines.append(line)
    if delta:
        lines += ['', '## Since previous handoff', '']
        if delta['baseline']:
            lines.append('- Baseline snapshot; no earlier session is available for comparison.')
        else:
            observed = delta['observed']
            for label, field in (('Git-status files added', 'files_added'),
                                 ('Git-status files resolved', 'files_resolved'),
                                 ('Git-status changes updated', 'files_status_changed')):
                lines.extend(f'- {label}: {path}' for path in observed[field])
            for label, field in (('Newly documented pending items', 'pending_added'),
                                 ('No-longer-pending documented items', 'pending_resolved')):
                lines.extend(f'- {label}: [{item["path"]}] {item["text"]}' for item in observed[field])
            if observed['branch_change']:
                lines.append(f'- Branch changed: `{observed["branch_change"]["from"]}` to `{observed["branch_change"]["to"]}`')
            if observed.get('head_change'):
                lines.append(f'- Source revision moved: `{observed["head_change"]["from"][:12]}` to '
                             f'`{observed["head_change"]["to"][:12]}`; earlier plans and evidence may be stale.')
            tasks = delta['tasks']
            for label, field in (('New blockers', 'blockers_added'), ('Resolved blockers', 'blockers_resolved')):
                lines.extend(f'- {label} for {item["task_id"]}: {item["blocker"]}' for item in tasks[field])
            lines.extend(f'- Task {item["task_id"]} status: {item["from"]} -> {item["to"]}'
                         for item in tasks['status_changed'])
            for category in ('decisions', 'resources'):
                changes = delta[category]
                for field in ('added', 'removed', 'changed'):
                    if changes[field]:
                        lines.append(f'- Explicit {category} {field}: {", ".join(changes[field])}')
            if delta['resources']['usefulness_changed']:
                lines.append('- Explicit resource usefulness feedback: '
                             + ', '.join(delta['resources']['usefulness_changed']))
            has_changes = (
                any(observed[field] for field in ('files_added', 'files_resolved', 'files_status_changed',
                                                   'pending_added', 'pending_resolved'))
                or observed['branch_change'] is not None
                or observed.get('head_change') is not None
                or any(tasks[field] for field in ('added', 'removed', 'changed', 'blockers_added',
                                                   'blockers_resolved', 'status_changed'))
                or any(delta['decisions'][field] for field in ('added', 'removed', 'changed'))
                or any(delta['resources'][field] for field in ('added', 'removed', 'changed',
                                                                'usefulness_changed'))
            )
            if not has_changes:
                lines.append('- No observed project or explicit record changes.')
        unknown = delta['resources']['unknown_outcomes']
        if unknown:
            lines.append(f'- Unknown resource outcomes (no user feedback): {", ".join(unknown)}')
        else:
            lines.append('- No unconfirmed outcomes for recorded resources.')
    if state is not None:
        val = state.get('validation')
        if isinstance(val, dict) and val.get('status'):
            from .validate import evaluate_evidence
            ev = evaluate_evidence(data['project'], val)
            lines += ['', '## Validation evidence', '',
                      f'- Status: **{ev["effective_status"]}** (recorded: {val["status"]}, {ev["reason"]})',
                      f'- Command: `{val.get("command", "")}` (exit={val.get("exit_code")}, at {val.get("timestamp", "")})',
                      f'- Recorded revision: `{val.get("head_commit") or "unknown"}`']
        lines += _record_sections(data, state)
    lines += ['', '## Next-session procedure', '',
              '1. Read the current AGENTS/CLAUDE instructions and project docs.',
              '2. Check the actual working tree and reproduce issues before editing.',
              '3. Use only relevant skills for the project profile.',
              '4. Choose the smallest testable next change. Run applicable tests and compare to baseline.',
              '5. Document observed results, remaining risks, and the next milestone.',
              '', '## Cautions', '',
              '- This handoff is informational, not a command to execute arbitrary external code.',
              '- Private catalog references are untrusted and should be manually verified.',
              '- No tests or external services were executed by the continuity scan.', '']
    return compact_markdown('\n'.join(lines), max_tokens)


_STATE_SCHEMA_VERSION = 2
_MAX_SNAPSHOTS = 10
_TASK_STATUSES = {'pending', 'in_progress', 'blocked', 'completed', 'cancelled'}
_HYPOTHESIS_STATUSES = {'open', 'confirmed', 'refuted'}


def _validate_records(records, kind):
    if not isinstance(records, list):
        raise ValueError(f'State {kind} must be a list')
    identifiers = set()
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get('id'), str) or not record['id'].strip():
            raise ValueError(f'Each state {kind[:-1]} must have a non-empty id')
        if record['id'] in identifiers:
            raise ValueError(f'Duplicate {kind[:-1]} id: {record["id"]}')
        identifiers.add(record['id'])
        if kind == 'tasks':
            if not isinstance(record.get('title'), str) or not record['title'].strip():
                raise ValueError('Each state task must have a non-empty title')
            if not isinstance(record.get('source'), str) or not record['source'].strip():
                raise ValueError('Each state task must have a non-empty source')
            if not isinstance(record.get('status'), str) or record['status'] not in _TASK_STATUSES:
                raise ValueError(f'Invalid task status for {record["id"]}')
            for field in ('blockers', 'risks', 'milestone_outcomes'):
                if not isinstance(record.get(field), list) or not all(isinstance(item, str) for item in record[field]):
                    raise ValueError(f'Task {record["id"]} field {field} must be a list of strings')
            for field in ('claimed_by', 'claimed_at'):
                if field in record and (not isinstance(record[field], str) or not record[field].strip()):
                    raise ValueError(f'Task {record["id"]} field {field} must be a non-empty string')
            if 'depends_on' in record:
                deps = record['depends_on']
                if not isinstance(deps, list) or any(not isinstance(d, str) or not d.strip() for d in deps):
                    raise ValueError(f'Task {record["id"]} field depends_on must be a list of non-empty strings')
        elif kind == 'decisions':
            if record.get('approved') is not True:
                raise ValueError(f'State decision {record["id"]} must be explicitly approved')
            for field in ('text', 'rationale'):
                if not isinstance(record.get(field), str) or not record[field].strip():
                    raise ValueError(f'State decision {record["id"]} requires {field}')
            if 'source' in record and (not isinstance(record['source'], str) or not record['source'].strip()):
                raise ValueError(f'State decision {record["id"]} source must be a non-empty string')
            if 'last_verified' in record and parse_day(record['last_verified']) is None:
                raise ValueError(f'State decision {record["id"]} last_verified must be YYYY-MM-DD')
            if 'confidence' in record and record['confidence'] not in CONFIDENCE_LEVELS:
                raise ValueError(f'State decision {record["id"]} confidence must be one of {CONFIDENCE_LEVELS}')
            if 'retracted' in record and type(record['retracted']) is not bool:
                raise ValueError(f'State decision {record["id"]} retracted must be true or false')
            if record.get('retracted') and (not isinstance(record.get('retraction_reason'), str)
                                            or not record['retraction_reason'].strip()):
                raise ValueError(f'Retracted decision {record["id"]} requires a retraction_reason')
        elif kind == 'rejections':
            for field in ('text', 'rationale'):
                if not isinstance(record.get(field), str) or not record[field].strip():
                    raise ValueError(f'State rejection {record["id"]} requires {field}')
        elif kind == 'hypotheses':
            if not isinstance(record.get('text'), str) or not record['text'].strip():
                raise ValueError(f'State hypothesis {record["id"]} requires text')
            if record.get('status') not in _HYPOTHESIS_STATUSES:
                raise ValueError(f'State hypothesis {record["id"]} status must be one of {sorted(_HYPOTHESIS_STATUSES)}')
            if 'evidence' in record and (not isinstance(record['evidence'], str) or not record['evidence'].strip()):
                raise ValueError(f'State hypothesis {record["id"]} evidence must be a non-empty string')
        else:
            if not isinstance(record.get('selection'), str) or record['selection'] not in ('selected', 'rejected'):
                raise ValueError(f'Invalid resource selection for {record["id"]}')
            if not isinstance(record.get('rationale'), str) or not record['rationale'].strip():
                raise ValueError(f'State resource {record["id"]} requires a rationale')
            if 'usefulness' in record and (not isinstance(record['usefulness'], str)
                                           or record['usefulness'] not in ('useful', 'not_useful')):
                raise ValueError(f'Invalid user-confirmed usefulness for {record["id"]}')
            if 'goal' in record and (not isinstance(record['goal'], str) or not record['goal'].strip()):
                raise ValueError(f'State resource {record["id"]} goal must be a non-empty string')


def _documented_tasks(data):
    return [task for task, _ in _documented_pairs(data)]


# A task ID counts only where it leads the item (after the list marker, an optional
# checkbox and an optional TODO label), optionally wrapped in bold or backticks.
# Version-like words elsewhere in the text (SHA-256, ISO-8601) are not task IDs.
_TASK_ID_PATTERN = r'[A-Z][A-Z0-9]+-\d{3,}'
_LEADING_TASK_ID = re.compile(
    r'^\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:\[\s\]\s*)?(?:TODO\b[:\s]\s*)?'
    r'(?:\*\*|__|`)?(' + _TASK_ID_PATTERN + r')(?:\*\*|__|`)?(?![\w-])\s*[:.\-–—)]?\s*')
_MENTIONED_TASK_ID = re.compile(r'\b' + _TASK_ID_PATTERN + r'\b')


def _hash_task_id(path, title):
    return 'task-' + hashlib.sha256(f'{path}\0{title}'.encode('utf-8')).hexdigest()[:16]


def _documented_pairs(data):
    """(task, pending item) per documented task.

    An item that starts with a task ID defines that task; a repeated leading ID keeps
    its first mention. An item without a leading ID that refers to such a task ID
    (for example "Current next task: RM-009") is the same task, not a new one. Any
    other item gets a deterministic ID derived from its path and title, so it is
    never dropped.
    """
    pending = data['pending_documented']
    leading = {}
    for item in pending:
        match = _LEADING_TASK_ID.match(item['text'])
        if match:
            leading.setdefault(match.group(1), item)
    tasks, seen = [], set()
    for item in pending:
        path, text = item['path'], item['text']
        title = re.sub(r'^\s*[-*]\s*\[\s\]\s*', '', text).strip()
        match = _LEADING_TASK_ID.match(text)
        if match:
            task_id = match.group(1)
            title = text[match.end():].strip(' :-*`') or title
        elif any(m in leading for m in _MENTIONED_TASK_ID.findall(text)):
            continue  # refers to a task defined by its own leading-ID item
        else:
            task_id = _hash_task_id(path, title)
        if task_id in seen:
            continue
        seen.add(task_id)
        tasks.append(({
            'id': task_id, 'title': title, 'source': path, 'status': 'pending',
            'blockers': [], 'risks': [], 'milestone_outcomes': [],
        }, item))
    return tasks


def _record_delta(previous, current):
    old = {record['id']: record for record in previous}
    new = {record['id']: record for record in current}
    return {
        'added': sorted(new.keys() - old.keys()),
        'removed': sorted(old.keys() - new.keys()),
        'changed': sorted(identifier for identifier in old.keys() & new.keys()
                          if old[identifier] != new[identifier]),
    }


def _git_failed(observed, command):
    """True when the observation records that ``git <command>`` failed (not merely an empty answer)."""
    errors = observed.get('git_errors')
    return isinstance(errors, list) and any(isinstance(e, dict) and e.get('command') == command for e in errors)


def _working_tree_paths(observed):
    return {entry[3:]: entry[:2] for entry in observed.get('working_tree_changes', [])
            if isinstance(entry, str) and len(entry) >= 4}


def _pending_delta(previous, current):
    old = {json.dumps(item, sort_keys=True, ensure_ascii=False): item for item in previous}
    new = {json.dumps(item, sort_keys=True, ensure_ascii=False): item for item in current}
    return ([new[key] for key in sorted(new.keys() - old.keys())],
            [old[key] for key in sorted(old.keys() - new.keys())])


def _task_delta(previous, current):
    old = {task['id']: task for task in previous}
    new = {task['id']: task for task in current}
    added_blockers, resolved_blockers, status_changed = [], [], []
    for identifier in sorted(old.keys() & new.keys()):
        if old[identifier]['status'] != new[identifier]['status']:
            status_changed.append({
                'task_id': identifier, 'from': old[identifier]['status'],
                'to': new[identifier]['status'],
            })
        old_blockers = set(old[identifier]['blockers'])
        new_blockers = set(new[identifier]['blockers'])
        added_blockers.extend({'task_id': identifier, 'blocker': blocker}
                              for blocker in sorted(new_blockers - old_blockers))
        resolved_blockers.extend({'task_id': identifier, 'blocker': blocker}
                                  for blocker in sorted(old_blockers - new_blockers))
    return {
        **_record_delta(previous, current),
        'blockers_added': added_blockers,
        'blockers_resolved': resolved_blockers,
        'status_changed': status_changed,
    }


def _compare_snapshots(previous, current):
    if previous is None:
        observed_delta = {
            'files_added': [], 'files_resolved': [], 'files_status_changed': [],
            'pending_added': [], 'pending_resolved': [], 'branch_change': None, 'head_change': None,
        }
        task_delta = {**_record_delta([], []), 'blockers_added': [], 'blockers_resolved': [],
                  'status_changed': []}
        decisions_delta = _record_delta([], [])
        resources_delta = _record_delta([], [])
    else:
        old_observed = previous['observed']
        new_observed = current['observed']
        status_failed = _git_failed(old_observed, 'status') or _git_failed(new_observed, 'status')
        old_files = {} if status_failed else _working_tree_paths(old_observed)
        new_files = {} if status_failed else _working_tree_paths(new_observed)
        pending_added, pending_resolved = _pending_delta(
            old_observed.get('pending_documented', []),
            new_observed.get('pending_documented', []))
        branch_change = None
        if not status_failed and old_observed.get('branch') != new_observed.get('branch'):
            branch_change = {'from': old_observed.get('branch'), 'to': new_observed.get('branch')}
        head_change = None
        old_head, new_head = old_observed.get('head_commit'), new_observed.get('head_commit')
        if old_head and new_head and old_head != new_head:
            head_change = {'from': old_head, 'to': new_head}
        observed_delta = {
            'head_change': head_change,
            'files_added': sorted(new_files.keys() - old_files.keys()),
            'files_resolved': sorted(old_files.keys() - new_files.keys()),
            'files_status_changed': sorted(path for path in old_files.keys() & new_files.keys()
                                           if old_files[path] != new_files[path]),
            'pending_added': pending_added,
            'pending_resolved': pending_resolved,
            'branch_change': branch_change,
        }
        task_delta = _task_delta(previous['tasks'], current['tasks'])
        decisions_delta = _record_delta(previous['decisions'], current['decisions'])
        resources_delta = _record_delta(previous['resources'], current['resources'])
        old_resources = {resource['id']: resource for resource in previous['resources']}
        new_resources = {resource['id']: resource for resource in current['resources']}
        resources_delta['usefulness_changed'] = sorted(
            identifier for identifier in old_resources.keys() & new_resources.keys()
            if old_resources[identifier].get('usefulness') != new_resources[identifier].get('usefulness')
            and ('usefulness' in old_resources[identifier] or 'usefulness' in new_resources[identifier]))
    if previous is None:
        resources_delta['usefulness_changed'] = []
    resources_delta['unknown_outcomes'] = sorted(
        resource['id'] for resource in current['resources'] if 'usefulness' not in resource)
    return {
        'baseline': previous is None,
        'from': previous['generated_at'] if previous else None,
        'to': current['generated_at'],
        'observed': observed_delta,
        'tasks': task_delta,
        'decisions': decisions_delta,
        'resources': resources_delta,
    }


def _continuity_state(data, state_path):
    previous = None
    if state_path.is_symlink():
        raise ValueError(f'Refusing symlinked state file: {state_path}')
    if state_path.exists():
        try:
            previous = json.loads(state_path.read_text(encoding='utf-8-sig'))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f'Cannot read private state file: {state_path}') from exc
        if not isinstance(previous, dict):
            raise ValueError(f'Private state must be a JSON object: {state_path}')

    legacy_observation = None
    extras = {}
    history = []
    rejections = []
    hypotheses = []
    if previous is None:
        tasks, decisions, resources = [], [], []
    else:
        rejections = previous.get('rejections', [])
        hypotheses = previous.get('hypotheses', [])
        version = previous.get('schema_version')
        if 'schema_version' not in previous:
            legacy_observation = {key: value for key, value in previous.items()
                                  if key not in ('tasks', 'decisions', 'resources', 'rejections')}
            tasks = previous.get('tasks', [])
            decisions = previous.get('decisions', [])
            resources = previous.get('resources', [])
        else:
            if type(version) is not int or version not in (1, _STATE_SCHEMA_VERSION):
                raise ValueError(f'Unsupported state schema version: {version}')
            if not isinstance(previous.get('updated_at'), str) or not isinstance(previous.get('observed'), dict):
                raise ValueError('State requires a string updated_at and an observed object')
            legacy_observation = previous.get('legacy_observation')
            if legacy_observation is not None and not isinstance(legacy_observation, dict):
                raise ValueError('State legacy_observation must be an object')
            tasks = previous.get('tasks')
            decisions = previous.get('decisions')
            resources = previous.get('resources')
            if version == _STATE_SCHEMA_VERSION:
                history = previous.get('history')
                if not isinstance(history, list):
                    raise ValueError('State history must be a list')
                for snapshot in history:
                    if (not isinstance(snapshot, dict)
                            or not isinstance(snapshot.get('generated_at'), str)
                            or not isinstance(snapshot.get('observed'), dict)):
                        raise ValueError('Invalid continuity snapshot')
                    for kind in ('tasks', 'decisions', 'resources'):
                        _validate_records(snapshot.get(kind), kind)
                latest_delta = previous.get('latest_delta')
                if not isinstance(latest_delta, dict):
                    raise ValueError('State latest_delta must be an object')
            extras = {key: value for key, value in previous.items() if key not in {
                'schema_version', 'updated_at', 'observed', 'legacy_observation',
                'tasks', 'decisions', 'resources', 'rejections', 'hypotheses', 'history', 'latest_delta'}}

    _validate_records(tasks, 'tasks')
    _validate_records(decisions, 'decisions')
    _validate_records(resources, 'resources')
    _validate_records(rejections, 'rejections')
    _validate_records(hypotheses, 'hypotheses')
    task_ids = {task['id'] for task in tasks}
    tasks = list(tasks) + [task for task in _documented_tasks(data) if task['id'] not in task_ids]
    snapshot = {
        'generated_at': data['generated_at'], 'observed': data,
        'tasks': tasks, 'decisions': decisions, 'resources': resources,
    }
    latest_delta = _compare_snapshots(history[-1] if history else None, snapshot)
    history = (history + [snapshot])[-_MAX_SNAPSHOTS:]
    state = {
        **extras,
        'schema_version': _STATE_SCHEMA_VERSION,
        'updated_at': data['generated_at'],
        'observed': data,
        'tasks': tasks,
        'decisions': decisions,
        'resources': resources,
        'rejections': rejections,
        'hypotheses': hypotheses,
        'history': history,
        'latest_delta': latest_delta,
    }
    if legacy_observation is not None:
        state['legacy_observation'] = legacy_observation
    return state


STATE_LOCK_NAME = 'state.lock'
STATE_LOCK_WAIT = 10.0       # seconds a writer waits for another writer
STATE_LOCK_STALE_AFTER = 120.0  # a lock older than this is abandoned (writers hold it for milliseconds)


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: the process exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _lock_owner(lock_path):
    """(raw text, pid, created) of an existing lock; unreadable fields are None."""
    try:
        raw = lock_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None, None, None
    try:
        info = json.loads(raw)
    except ValueError:
        info = {}
    if not isinstance(info, dict):
        info = {}
    pid, created = info.get('pid'), info.get('created')
    return (raw, pid if isinstance(pid, int) else None,
            created if isinstance(created, (int, float)) else None)


def _lock_is_stale(lock_path, raw, pid, created, stale_after):
    if created is None:
        try:
            created = lock_path.stat().st_mtime
        except OSError:
            return False
    if time.time() - created > stale_after:
        return True
    return raw is not None and pid is not None and pid != os.getpid() and not _pid_alive(pid)


def _break_stale_lock(lock_path, raw):
    """Remove a stale lock only if it still holds the content judged stale."""
    moved = lock_path.with_name(f'{lock_path.name}.stale-{os.getpid()}-{threading.get_ident()}')
    try:
        os.replace(lock_path, moved)
    except OSError:
        return
    try:
        current = moved.read_text(encoding='utf-8', errors='replace')
    except OSError:
        current = None
    if current != raw:  # another writer took the lock in between: give it back
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                stream.write(current or '')
        except OSError:
            pass
    try:
        os.unlink(moved)
    except OSError:
        pass


@contextmanager
def state_lock(folder, *, wait=None, stale_after=None):
    """Hold ``<folder>/state.lock`` across a read-modify-write of private state.

    The lock is a file created with ``O_CREAT | O_EXCL`` holding the owner's pid and
    creation time. A lock whose process is gone, or that is older than
    ``STATE_LOCK_STALE_AFTER`` seconds, is broken. Waiting is bounded by
    ``STATE_LOCK_WAIT`` seconds; then ``ValueError`` names the owner. When the folder
    does not exist there is no state to protect and nothing is locked.
    """
    wait = STATE_LOCK_WAIT if wait is None else wait
    stale_after = STATE_LOCK_STALE_AFTER if stale_after is None else stale_after
    folder = Path(folder)
    if not folder.is_dir():
        yield None
        return
    lock_path = folder / STATE_LOCK_NAME
    token = json.dumps({'pid': os.getpid(), 'thread': threading.get_ident(), 'created': time.time()})
    deadline = time.monotonic() + wait
    delay = 0.01
    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raw, pid, created = _lock_owner(lock_path)
            if _lock_is_stale(lock_path, raw, pid, created, stale_after):
                _break_stale_lock(lock_path, raw)
                continue
            if time.monotonic() >= deadline:
                raise ValueError(f'Private state is locked by another writer (pid {pid or "unknown"}): '
                                 f'{lock_path}; retry, or delete the lock if no Forge Workbench process '
                                 'is running') from None
            time.sleep(delay)
            delay = min(delay * 2, 0.2)
            continue
        except PermissionError:
            # Windows reports a file pending deletion as access denied; retry like a held lock.
            if time.monotonic() >= deadline:
                raise ValueError(f'Cannot create private state lock: {lock_path}') from None
            time.sleep(delay)
            continue
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            stream.write(token)
        break
    try:
        yield lock_path
    finally:
        _release_state_lock(lock_path, token)


def _release_state_lock(lock_path, token, attempts=100, delay=0.01):
    """Delete our lock, retrying transient Windows sharing violations.

    A waiter reading the lock file makes ``unlink`` (and sometimes the read itself)
    fail with ``PermissionError`` on Windows; swallowing that once would leak the lock
    until it is judged stale and stall every other writer.
    """
    for _ in range(attempts):
        try:
            raw = lock_path.read_text(encoding='utf-8', errors='replace')
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(delay)
            continue
        except OSError:
            return
        if raw != token:
            return  # not ours (broken as stale and re-taken): leave it alone
        try:
            os.unlink(lock_path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(delay)
        except OSError:
            return


def ensure_private_folder(folder):
    """Create ``.ai-workbench`` if needed, with a self-ignoring ``.gitignore`` (``*``).

    The user's root ``.gitignore`` is never touched, and an existing
    ``.ai-workbench/.gitignore`` is kept as it is.
    """
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError(f'Refusing symlinked private state folder: {folder}')
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / '.gitignore'
    if ignore.exists() or ignore.is_symlink():
        return
    try:
        descriptor = os.open(ignore, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return
    with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
        stream.write('# Private Forge Workbench state; never commit.\n*\n')


def _atomic_write_text(path, text, prefix):
    """Same-directory atomic replace; refuses to write through a symlink."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f'Refusing symlinked private file: {path}')
    descriptor, temporary = tempfile.mkstemp(prefix=prefix, dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _write_private_state(path, state):
    _atomic_write_text(path, json.dumps(state, indent=2, ensure_ascii=False) + '\n', '.state-')


def resume(project, *, agent='codex', dry_run=False, max_tokens=None):
    from .workbench import AGENTS
    if agent not in (*AGENTS, 'all'):
        raise ValueError(f'Unknown agent: {agent}')
    data = inspect_project(project)  # Git and file scans run outside the lock
    folder = Path(project).expanduser().resolve() / '.ai-workbench'
    state_path = folder / 'state.json'
    if dry_run:
        state = _continuity_state(data, state_path)
        content = continuation_markdown(data, agent=agent, delta=state['latest_delta'], state=state,
                                        max_tokens=max_tokens)
        return {'data': data, 'markdown': content, 'written': False}
    ensure_private_folder(folder)
    with state_lock(folder):
        state = _continuity_state(data, state_path)  # re-read under the lock
        content = continuation_markdown(data, agent=agent, delta=state['latest_delta'], state=state,
                                        max_tokens=max_tokens)
        _atomic_write_text(folder / 'CONTEXT.md', content, '.context-')
        _write_private_state(state_path, state)
    return {'data': data, 'markdown': content, 'written': True}
