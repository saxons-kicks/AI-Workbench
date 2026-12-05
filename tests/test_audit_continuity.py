"""Regression tests for audited continuity defects (state lock, private folder, task IDs,
documented-task claims, Git failures, BOM, export redaction, drift baselines, CONTEXT.md)."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from forge_workbench import continuity, handoff_plan  # noqa: E402
from forge_workbench.continuity import (_documented_tasks, inspect_project, resume, state_gaps,  # noqa: E402
                                        state_lock)
from forge_workbench.handoff_export import export_handoff  # noqa: E402
from forge_workbench.handoff_plan import build_plan, check_drift, claim_task, record_decision  # noqa: E402

GIT_ENV = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def git(project, *args, check=True):
    return subprocess.run(['git', '-C', str(project), '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=',
                           '-c', 'user.email=test@example.org', '-c', 'user.name=Test Runner', *args],
                          check=check, capture_output=True, env=GIT_ENV, stdin=subprocess.DEVNULL)


def repository(directory, todo='- [ ] RM-001 Do the thing\n'):
    project = Path(directory) / 'proj'
    project.mkdir()
    (project / 'TODO.md').write_text(todo, encoding='utf-8')
    git(project, 'init', '-q')
    git(project, 'add', '.')
    git(project, 'commit', '-qm', 'Baseline')
    return project


def plain_project(directory, todo='- [ ] RM-001 Do the thing\n'):
    project = Path(directory) / 'plain'
    project.mkdir()
    (project / 'TODO.md').write_text(todo, encoding='utf-8')
    return project


def state_of(project):
    return json.loads((project / '.ai-workbench' / 'state.json').read_text(encoding='utf-8'))


def save_state(project, state):
    (project / '.ai-workbench' / 'state.json').write_text(json.dumps(state), encoding='utf-8')


class StateLockTests(unittest.TestCase):
    def test_concurrent_claims_have_exactly_one_winner(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            original = handoff_plan._write_private_state

            def slow_write(path, state):
                time.sleep(0.3)  # without the lock both claims would read before either writes
                original(path, state)

            results, errors = {}, {}

            def claim(owner):
                try:
                    results[owner] = claim_task(project, 'RM-001', owner)
                except ValueError as error:
                    errors[owner] = str(error)

            with mock.patch.object(handoff_plan, '_write_private_state', slow_write):
                threads = [threading.Thread(target=claim, args=(owner,)) for owner in ('codex', 'claude')]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
            self.assertEqual(len(results), 1, (results, errors))
            self.assertEqual(len(errors), 1, (results, errors))
            winner = next(iter(results))
            loser = next(iter(errors))
            self.assertEqual(results[winner]['action'], 'claimed')
            self.assertIn(f'already claimed by {winner}', errors[loser])
            task = next(t for t in state_of(project)['tasks'] if t['id'] == 'RM-001')
            self.assertEqual(task['claimed_by'], winner)
            self.assertFalse((project / '.ai-workbench' / 'state.lock').exists())

    def test_resume_keeps_a_claim_written_while_it_scanned(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            real_inspect = continuity.inspect_project

            def inspect_then_claim(path):
                data = real_inspect(path)
                claim_task(project, 'RM-001', 'codex')  # lands after resume's scan
                return data

            with mock.patch.object(continuity, 'inspect_project', inspect_then_claim):
                resume(project)
            task = next(t for t in state_of(project)['tasks'] if t['id'] == 'RM-001')
            self.assertEqual(task.get('claimed_by'), 'codex')

    def test_stale_lock_from_dead_process_is_broken(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            dead = subprocess.Popen([sys.executable, '-c', 'pass'], stdin=subprocess.DEVNULL)
            dead.wait()
            lock = project / '.ai-workbench' / 'state.lock'
            lock.write_text(json.dumps({'pid': dead.pid, 'created': time.time()}), encoding='utf-8')
            self.assertEqual(claim_task(project, 'RM-001', 'codex')['action'], 'claimed')
            self.assertFalse(lock.exists())

    def test_old_lock_is_broken_and_live_lock_times_out(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            lock = project / '.ai-workbench' / 'state.lock'
            lock.write_text(json.dumps({'pid': os.getpid(), 'created': time.time() - 3600}), encoding='utf-8')
            self.assertEqual(record_decision(project, 'D-1', text='t', rationale='r')['action'], 'added')
            self.assertFalse(lock.exists())

            lock.write_text(json.dumps({'pid': os.getpid(), 'created': time.time()}), encoding='utf-8')
            with mock.patch.object(continuity, 'STATE_LOCK_WAIT', 0.2):
                with self.assertRaisesRegex(ValueError, 'locked by another writer'):
                    claim_task(project, 'RM-001', 'codex')
            self.assertTrue(lock.exists())  # someone else's lock is left alone
            lock.unlink()

    def test_lock_is_exclusive_between_threads(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            inside, overlap = [], []

            def worker():
                with state_lock(folder):
                    inside.append(1)
                    if len(inside) > 1:
                        overlap.append(1)
                    time.sleep(0.05)
                    inside.pop()

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(overlap, [])
            self.assertFalse((folder / 'state.lock').exists())


class PrivateFolderTests(unittest.TestCase):
    def test_resume_without_init_keeps_private_folder_out_of_git(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = repository(temporary)
            resume(project)
            ignore = project / '.ai-workbench' / '.gitignore'
            self.assertIn('*', ignore.read_text(encoding='utf-8').splitlines())
            self.assertFalse((project / '.gitignore').exists())
            status = git(project, 'status', '--porcelain', '-uall').stdout.decode()
            self.assertNotIn('.ai-workbench', status)

    def test_existing_private_gitignore_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            (project / '.ai-workbench').mkdir()
            (project / '.ai-workbench' / '.gitignore').write_text('custom\n', encoding='utf-8')
            resume(project)
            self.assertEqual((project / '.ai-workbench' / '.gitignore').read_text(encoding='utf-8'), 'custom\n')

    def test_dry_run_creates_nothing(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project, dry_run=True)
            self.assertFalse((project / '.ai-workbench').exists())


class TaskIdTests(unittest.TestCase):
    def test_version_like_words_are_not_task_ids_and_no_item_is_dropped(self):
        data = {'pending_documented': [
            {'path': 'TODO.md', 'text': '- [ ] Switch checksums to SHA-256 everywhere'},
            {'path': 'TODO.md', 'text': '- [ ] Document SHA-256 migration for users'},
            {'path': 'TODO.md', 'text': '- [ ] Parse ISO-8601 dates'},
        ]}
        tasks = _documented_tasks(data)
        self.assertEqual(len(tasks), 3)
        self.assertTrue(all(task['id'].startswith('task-') for task in tasks))
        self.assertEqual(tasks[0]['title'], 'Switch checksums to SHA-256 everywhere')

    def test_leading_ids_with_markup_are_recognized(self):
        data = {'pending_documented': [
            {'path': 'TODO.md', 'text': '- [ ] **RM-123**: Bold task'},
            {'path': 'TODO.md', 'text': '- [ ] `RM-124` Code task'},
            {'path': 'TODO.md', 'text': '1. RM-125 - Numbered task'},
            {'path': 'TODO.md', 'text': '- [ ] RM-126 Move to SHA-256'},
        ]}
        tasks = _documented_tasks(data)
        self.assertEqual([(t['id'], t['title']) for t in tasks],
                         [('RM-123', 'Bold task'), ('RM-124', 'Code task'), ('RM-125', 'Numbered task'),
                          ('RM-126', 'Move to SHA-256')])


class DocumentedClaimTests(unittest.TestCase):
    def test_claim_accepts_a_task_documented_after_the_last_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            todo = project / 'TODO.md'
            todo.write_text('- [ ] RM-777 Urgent new item\n' + todo.read_text(encoding='utf-8'), encoding='utf-8')
            plan = build_plan(project)
            self.assertEqual(plan['task']['id'], 'RM-777')
            result = claim_task(project, 'RM-777', 'codex')
            self.assertEqual(result['action'], 'claimed')
            task = next(t for t in state_of(project)['tasks'] if t['id'] == 'RM-777')
            self.assertEqual((task['claimed_by'], task['title'], task['source']), ('codex', 'Urgent new item', 'TODO.md'))
            with self.assertRaisesRegex(ValueError, 'Unknown task: RM-999'):
                claim_task(project, 'RM-999', 'codex')


class GitFailureTests(unittest.TestCase):
    def test_git_failure_is_a_gap_not_a_clean_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = repository(temporary)
            (project / 'TODO.md').write_text('- [ ] RM-001 Changed\n', encoding='utf-8')
            first = resume(project)
            self.assertEqual(first['data']['working_tree_changes'], [' M TODO.md'])
            self.assertNotIn('git_errors', first['data'])

            def failing(project_path, *args):
                return None, 'fatal: detected dubious ownership in repository'

            with mock.patch.object(continuity, '_git_result', failing):
                second = resume(project)
            data = second['data']
            self.assertIsNone(data['head_commit'])
            self.assertEqual(data['git_errors'][0]['command'], 'status')
            delta = state_of(project)['latest_delta']['observed']
            self.assertEqual(delta['files_resolved'], [])
            self.assertIsNone(delta['branch_change'])
            self.assertTrue(any('Git commands failed' in gap and 'dubious ownership' in gap
                                for gap in state_gaps(data, state_of(project))))

    def test_not_a_repository_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            data = inspect_project(plain_project(temporary))
            self.assertNotIn('git_errors', data)
            self.assertEqual(data['branch'], '(unknown or detached)')
            self.assertEqual((data['tracked_files'], data['recent_commits']), (0, []))

    def test_git_never_inherits_stdin_and_tolerates_undecodable_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = repository(temporary)
            message = Path(temporary) / 'msg.txt'
            message.write_bytes('Correção'.encode('latin-1'))
            (project / 'a.txt').write_text('y', encoding='utf-8')
            git(project, 'add', '.')
            git(project, '-c', 'i18n.commitEncoding=', 'commit', '-q', '-F', str(message))
            calls = []
            real_run = subprocess.run

            def recording_run(*args, **kwargs):
                calls.append(kwargs)
                return real_run(*args, **kwargs)

            with mock.patch.object(continuity.subprocess, 'run', recording_run):
                data = inspect_project(project)
            self.assertEqual(len(data['recent_commits']), 2)
            self.assertNotIn('git_errors', data)
            self.assertTrue(calls)
            for kwargs in calls:
                self.assertIs(kwargs.get('stdin'), subprocess.DEVNULL)
                self.assertEqual(kwargs.get('errors'), 'replace')

    def test_status_matches_porcelain_v1(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = repository(temporary, todo='- [ ] x\n')
            for name in ('a.txt', 'b c.txt', 'd.txt'):
                (project / name).write_text(name + '\n' * 20, encoding='utf-8')
            git(project, 'add', '.')
            git(project, 'commit', '-qm', 'files')
            (project / 'a.txt').write_text('changed', encoding='utf-8')
            (project / 'b c.txt').unlink()
            git(project, 'mv', 'd.txt', 'renamed d.txt')
            expected = git(project, 'status', '--porcelain=v1', '-uno').stdout.decode('utf-8').splitlines()
            data = inspect_project(project)
            self.assertEqual(data['working_tree_changes'], expected)
            self.assertEqual(data['tracked_files'], len(git(project, 'ls-files').stdout.splitlines()))
            self.assertEqual(data['head_commit'], git(project, 'rev-parse', 'HEAD').stdout.decode().strip())
            self.assertEqual(data['branch'], git(project, 'branch', '--show-current').stdout.decode().strip())


class StateEncodingAndExportTests(unittest.TestCase):
    def test_state_with_bom_is_readable(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            path = project / '.ai-workbench' / 'state.json'
            path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
            self.assertEqual(claim_task(project, 'RM-001', 'codex')['action'], 'claimed')
            path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
            self.assertTrue(resume(project)['written'])
            path.write_bytes(b'\xef\xbb\xbf' + path.read_bytes())
            self.assertEqual(export_handoff(project, 'json')['format'], 'json')

    def test_json_and_toon_exports_do_not_leak_the_absolute_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            for fmt in ('json', 'toon'):
                content = next(iter(export_handoff(project, fmt)['files'].values()))
                self.assertNotIn(str(Path(temporary).resolve()), content)
                self.assertNotIn(str(Path(temporary).resolve()).replace('\\', '\\\\'), content)
            payload = json.loads(export_handoff(project, 'json')['files']['handoff.json'])
            self.assertEqual(payload['observed']['project'], 'plain')


class DriftBaselineTests(unittest.TestCase):
    def test_invalid_baselines_are_unknown_and_never_reach_git(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = repository(temporary)
            resume(project)
            state = state_of(project)
            for baseline in ('a', '--output=pwned.txt', 'abc', 'zzzzzzz'):
                state['observed']['head_commit'] = baseline
                save_state(project, state)
                result = check_drift(project)
                self.assertEqual(result['status'], 'unknown', baseline)
            self.assertFalse((project / 'pwned.txt').exists())
            head = git(project, 'rev-parse', 'HEAD').stdout.decode().strip()
            state['observed']['head_commit'] = head[:7]
            save_state(project, state)
            self.assertEqual(check_drift(project)['status'], 'current')

    def test_drift_still_reports_commits_and_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = repository(temporary)
            resume(project)
            (project / 'new.txt').write_text('x', encoding='utf-8')
            git(project, 'add', '.')
            git(project, 'commit', '-qm', 'more')
            result = check_drift(project)
            self.assertEqual((result['status'], result['commits_since'], result['changed_files']),
                             ('drifted', 1, ['new.txt']))


class ContextFileTests(unittest.TestCase):
    def test_context_is_written_atomically_and_refuses_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = plain_project(temporary)
            resume(project)
            context = project / '.ai-workbench' / 'CONTEXT.md'
            self.assertTrue(context.read_text(encoding='utf-8').startswith('# Forge Workbench'))
            leftovers = [p.name for p in context.parent.iterdir() if p.name.startswith(('.context-', '.state-'))]
            self.assertEqual(leftovers, [])
            outside = Path(temporary) / 'outside.md'
            outside.write_text('keep\n', encoding='utf-8')
            context.unlink()
            try:
                context.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks are not available')
            with self.assertRaisesRegex(ValueError, 'symlinked'):
                resume(project)
            self.assertEqual(outside.read_text(encoding='utf-8'), 'keep\n')


if __name__ == '__main__':
    unittest.main()
