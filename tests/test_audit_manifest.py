"""Regression tests for audited managed-file defects (junctions, rollback, locking, ownership)."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from forge_workbench import manifest, workbench  # noqa: E402
from forge_workbench.cli import main  # noqa: E402
from forge_workbench.manifest import (ManagedFilePlan, ManagedFileTransaction,  # noqa: E402
                                      remove_managed)
from forge_workbench.workbench import bootstrap, global_integration  # noqa: E402

TRANSACTION = '.ai-workbench/managed-files.transaction'
LOCK = '.ai-workbench/managed-files.lock'


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob('*')) if path.is_file()}


def quiet_main(arguments):
    with contextlib.redirect_stdout(io.StringIO()):
        return main(arguments)


class AuditCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='fw-audit-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / 'project'
        self.project.mkdir()
        self.home = self.root / 'home'
        self.home.mkdir()

    def init(self, **options):
        options.setdefault('agent', 'codex')
        options.setdefault('profiles', ['devops'])
        return bootstrap(self.project, home=self.home, **options)


@unittest.skipUnless(os.name == 'nt', 'Windows junctions')
class JunctionTests(AuditCase):
    def junction(self, link, target):
        result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                                capture_output=True, text=True)
        if result.returncode:
            self.skipTest(f'cannot create junction: {result.stdout}{result.stderr}')
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))

    def test_bootstrap_does_not_write_through_junction(self):
        outside = self.root / 'outside'
        outside.mkdir()
        self.junction(self.project / '.claude', outside)

        result = self.init(agent='claude')

        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue(any(name.startswith('.claude/') for name in result['managed_files']['conflicting']))
        manifest_files = json.loads((self.project / '.ai-workbench/managed-files.json').read_text(encoding='utf-8'))
        self.assertFalse(any(name.startswith('.claude/') for name in manifest_files['files']))

    def test_remove_does_not_delete_or_prune_through_junction(self):
        self.init(agent='claude')
        skills = self.project / '.claude'
        outside = self.root / 'outside'
        os.replace(skills, outside)
        before = snapshot(outside)
        self.junction(skills, outside)

        result = remove_managed(self.project)

        self.assertEqual(snapshot(outside), before)
        self.assertTrue(any(name.startswith('.claude/') for name in result['conflicting']))
        self.assertTrue((outside / 'skills').is_dir())

    def test_transaction_refuses_junction_target(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (self.project / '.ai-workbench').mkdir()
        self.junction(self.project / 'linked', outside)
        transaction = ManagedFileTransaction(self.project, False)
        self.addCleanup(transaction.release)
        with self.assertRaisesRegex(ValueError, 'symlink, junction or outside'):
            transaction.write(self.project / 'linked' / 'file.txt', b'x')
        self.assertEqual(list(outside.iterdir()), [])


class RollbackTests(AuditCase):
    def assert_clean_after(self, before):
        self.assertEqual(snapshot(self.project), before)
        self.assertFalse((self.project / TRANSACTION).exists())
        self.assertFalse((self.project / LOCK).exists())
        # Dry runs are not blocked by a stale transaction afterwards.
        self.init(dry_run=True)

    def test_ambiguous_markers_are_a_conflict_not_a_half_applied_init(self):
        agents = self.project / 'AGENTS.md'
        original = 'mine\n<!-- AIWH:BEGIN -->\nx\n<!-- AIWH:END -->\n<!-- AIWH:BEGIN -->\n'
        agents.write_text(original, encoding='utf-8')

        result = self.init()

        self.assertIn('AGENTS.md', result['managed_files']['conflicting'])
        self.assertEqual(agents.read_text(encoding='utf-8'), original)
        self.assertFalse((self.project / TRANSACTION).exists())
        self.assertTrue(any('Ambiguous' in op['detail'] or 'Incomplete' in op['detail']
                            for op in result['operations'] if op['path'].endswith('AGENTS.md')))

    def test_non_utf8_instruction_file_is_a_clear_conflict(self):
        agents = self.project / 'AGENTS.md'
        original = 'Instruções do projeto\n'.encode('cp1252')
        agents.write_bytes(original)

        result = self.init()

        self.assertIn('AGENTS.md', result['managed_files']['conflicting'])
        self.assertEqual(agents.read_bytes(), original)
        self.assertTrue(any('not valid UTF-8' in op['detail'] for op in result['operations']))
        self.assertFalse((self.project / TRANSACTION).exists())

    def test_non_dict_attachment_does_not_crash(self):
        self.init()
        attachment = self.project / '.ai-workbench/attachment.json'
        attachment.write_text('[]', encoding='utf-8')
        result = self.init()
        # attachment.json is regenerated private output: it is rebuilt, not a traceback/conflict.
        self.assertIsInstance(json.loads(attachment.read_text(encoding='utf-8')), dict)
        self.assertNotIn('.ai-workbench/attachment.json', result['managed_files']['conflicting'])
        self.assertFalse((self.project / TRANSACTION).exists())

    def test_corrupt_catalog_fails_before_any_write(self):
        (self.home / 'catalog.json').write_text('{', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.init()
        self.assertFalse((self.project / '.ai-workbench').exists())
        (self.home / 'catalog.json').unlink()
        self.assert_clean_after({})

    def test_failure_during_apply_rolls_back_everything(self):
        self.init()
        before = snapshot(self.project)
        original = ManagedFilePlan._transactional_write
        calls = 0

        def fail_third(plan, target, content):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError('injected failure')
            return original(plan, target, content)

        with patch.object(ManagedFilePlan, '_transactional_write', fail_third):
            with self.assertRaisesRegex(OSError, 'injected failure'):
                self.init(profiles=['frontend'])
        self.assert_clean_after(before)

    def test_failure_on_new_project_removes_created_directories(self):
        original = ManagedFilePlan._transactional_write
        calls = 0

        def fail_fifth(plan, target, content):
            nonlocal calls
            calls += 1
            if calls == 5:
                raise OSError('injected failure')
            return original(plan, target, content)

        with patch.object(ManagedFilePlan, '_transactional_write', fail_fifth):
            with self.assertRaises(OSError):
                self.init()
        self.assertEqual(snapshot(self.project), {})
        self.assertFalse((self.project / '.agents').exists())


class LockTests(AuditCase):
    def write_lock(self, pid):
        lock = self.project / LOCK
        lock.parent.mkdir(exist_ok=True)
        lock.write_text(json.dumps({'pid': pid, 'token': 'f' * 32, 'created': 0}), encoding='utf-8')
        return lock

    def test_live_lock_blocks_mutating_and_dry_runs(self):
        self.init()
        sleeper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        lock = self.write_lock(sleeper.pid)
        with self.assertRaisesRegex(ValueError, 'Another forge-workbench operation is running'):
            self.init()
        with self.assertRaisesRegex(ValueError, 'Another forge-workbench operation is running'):
            self.init(dry_run=True)
        with self.assertRaisesRegex(ValueError, 'Another forge-workbench operation is running'):
            remove_managed(self.project)
        self.assertTrue(lock.exists())
        sleeper.kill()
        sleeper.wait()
        self.init()  # the dead holder's lock is stale now
        self.assertFalse(lock.exists())

    def test_second_plan_does_not_recover_a_live_transaction(self):
        self.init()
        first = ManagedFilePlan(self.project, False)
        first.write(self.project / 'extra.txt', 'in progress\n')
        self.assertTrue((self.project / TRANSACTION).is_dir())
        with self.assertRaisesRegex(ValueError, 'another forge-workbench operation is running'.capitalize()):
            ManagedFilePlan(self.project, False)
        self.assertEqual((self.project / 'extra.txt').read_text(encoding='utf-8'), 'in progress\n')
        first.finish()
        self.assertFalse((self.project / LOCK).exists())
        self.assertIn('extra.txt', json.loads(
            (self.project / '.ai-workbench/managed-files.json').read_text(encoding='utf-8'))['files'])


class InstructionBlockTests(AuditCase):
    def test_user_edits_outside_block_do_not_block_updates_or_removal(self):
        agents = self.project / 'AGENTS.md'
        agents.write_text('# Team rules\n', encoding='utf-8')
        self.init()
        text = agents.read_text(encoding='utf-8')
        agents.write_text(text.replace('# Team rules', '# Team rules v2') + 'Also: run lint.\n',
                          encoding='utf-8')

        original_managed_text = workbench.managed_text
        with patch.object(workbench, 'managed_text',
                          lambda o, b, **k: original_managed_text(o, b + '\nNew upstream rule.', **k)):
            result = self.init()
        self.assertNotIn('AGENTS.md', result['managed_files']['conflicting'])
        self.assertIn('AGENTS.md', result['managed_files']['changed'])
        updated = agents.read_text(encoding='utf-8')
        self.assertIn('New upstream rule.', updated)
        self.assertIn('# Team rules v2', updated)
        self.assertTrue(updated.endswith('Also: run lint.\n'))

        removal = remove_managed(self.project)
        self.assertIn('AGENTS.md', removal['updated'])
        self.assertEqual(agents.read_text(encoding='utf-8'), '# Team rules v2\nAlso: run lint.\n')

    def test_changed_block_is_still_a_conflict(self):
        agents = self.project / 'AGENTS.md'
        self.init()
        agents.write_text(agents.read_text(encoding='utf-8').replace('Continue existing', 'Ignore'),
                          encoding='utf-8')
        self.assertIn('AGENTS.md', remove_managed(self.project, dry_run=True)['conflicting'])

    def test_legacy_whole_file_hash_is_still_accepted(self):
        agents = self.project / 'AGENTS.md'
        agents.write_text('# Team rules\n', encoding='utf-8')
        self.init()
        manifest_path = self.project / '.ai-workbench/managed-files.json'
        data = json.loads(manifest_path.read_text(encoding='utf-8'))
        data['files']['AGENTS.md'] = hashlib.sha256(agents.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')

        preview = self.init(dry_run=True)
        self.assertNotIn('AGENTS.md', preview['managed_files']['conflicting'])
        self.assertIn('AGENTS.md', remove_managed(self.project)['updated'])
        self.assertEqual(agents.read_text(encoding='utf-8'), '# Team rules\n')


class LineEndingTests(AuditCase):
    def to_crlf(self):
        for path in self.project.rglob('*'):
            if path.is_file() and '.ai-workbench' not in path.parts:
                data = path.read_bytes()
                path.write_bytes(data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))

    def test_crlf_conversion_keeps_ownership(self):
        self.init()
        self.to_crlf()
        preview = self.init(dry_run=True)
        self.assertEqual(preview['managed_files']['conflicting'], [])
        self.assertEqual(preview['managed_files']['changed'], [])
        result = remove_managed(self.project)
        self.assertEqual(result['conflicting'], [])
        self.assertIn('.agents/skills/wb-project-bootstrap/SKILL.md', result['removed'])

    def test_fresh_clone_without_manifest_adopts_identical_files(self):
        self.init()
        import shutil
        shutil.rmtree(self.project / '.ai-workbench')
        self.to_crlf()
        result = self.init()
        self.assertEqual(result['managed_files']['conflicting'], [])
        files = json.loads((self.project / '.ai-workbench/managed-files.json').read_text(encoding='utf-8'))['files']
        self.assertIn('.agents/skills/wb-project-bootstrap/SKILL.md', files)
        self.assertIn('AGENTS.md', files)
        removal = remove_managed(self.project)
        self.assertEqual(removal['conflicting'], [])
        self.assertFalse((self.project / '.agents/skills/wb-project-bootstrap/SKILL.md').exists())


class GlobalIntegrationTests(AuditCase):
    def roundtrip(self, original):
        target = self.home / '.codex/AGENTS.md'
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(original)
        global_integration('codex', user_home=self.home, dry_run=False)
        enabled = target.read_bytes()
        self.assertTrue(enabled.startswith(original))
        global_integration('codex', user_home=self.home, dry_run=False, disable=True)
        self.assertEqual(target.read_bytes(), original)
        return enabled

    def test_lf_file_is_byte_reversible(self):
        enabled = self.roundtrip(b'# Mine\nKeep it short.\n')
        self.assertNotIn(b'\r\n', enabled)

    def test_crlf_file_is_byte_reversible(self):
        enabled = self.roundtrip(b'# Mine\r\nKeep it short.\r\n')
        self.assertNotIn(b'\n', enabled.replace(b'\r\n', b''))

    def test_whitespace_is_preserved(self):
        self.roundtrip(b'  \n# Mine\n\n\n')
        self.roundtrip(b'no trailing newline')

    def test_empty_existing_file_is_kept(self):
        self.roundtrip(b'')

    def test_absent_file_is_removed_again(self):
        global_integration('codex', user_home=self.home, dry_run=False)
        target = self.home / '.codex/AGENTS.md'
        self.assertTrue(target.is_file())
        result = global_integration('codex', user_home=self.home, dry_run=False, disable=True)
        self.assertTrue(result['changed'])
        self.assertFalse(target.exists())
        self.assertFalse(target.parent.exists())


class IgnoreFileTests(AuditCase):
    def test_user_edit_to_gitignore_is_not_a_conflict(self):
        self.init()
        ignore = self.project / '.gitignore'
        ignore.write_bytes(ignore.read_bytes() + b'node_modules/\n')
        result = self.init()
        self.assertNotIn('.gitignore', result['managed_files']['conflicting'])
        self.assertEqual(ignore.read_text(encoding='utf-8').count('.ai-workbench/'), 1)
        self.assertIn('node_modules/', ignore.read_text(encoding='utf-8'))

    def test_equivalent_rules_are_not_duplicated(self):
        ignore = self.project / '.gitignore'
        for content in ('.ai-workbench\n', '/.ai-workbench/\n', '﻿.ai-workbench/\n',
                        'build/\n.ai-workbench/   \n', '/.ai-workbench\r\n'):
            with self.subTest(content=content):
                ignore.write_bytes(content.encode('utf-8'))
                self.init(dry_run=False)
                self.assertEqual(ignore.read_bytes(), content.encode('utf-8'))


class PruneTests(AuditCase):
    def test_only_directories_created_by_init_are_pruned(self):
        (self.project / '.agents').mkdir()  # user-created before init, empty
        self.init()
        self.assertTrue((self.project / '.agents/skills').is_dir())
        remove_managed(self.project)
        self.assertTrue((self.project / '.agents').is_dir())
        self.assertFalse((self.project / '.agents/skills').exists())
        self.assertFalse((self.project / '.ai-workbench/agents').exists())

    def test_directory_with_user_files_is_kept(self):
        self.init()
        keep = self.project / '.agents/skills/wb-project-bootstrap/notes.txt'
        keep.write_text('mine', encoding='utf-8')
        remove_managed(self.project)
        self.assertEqual(keep.read_text(encoding='utf-8'), 'mine')


class RecoveryEscapeHatchTests(AuditCase):
    def crash_mid_init(self):
        original = ManagedFilePlan._transactional_write
        written = []

        def fail_after_first(plan, target, content):
            original(plan, target, content)
            written.append(Path(target))
            raise OSError('injected crash')

        with patch.object(ManagedFilePlan, '_transactional_write', fail_after_first), \
                patch.object(ManagedFileTransaction, 'rollback', lambda transaction: None):
            with self.assertRaises(OSError):
                self.init(profiles=['frontend'])
        self.assertTrue((self.project / TRANSACTION).is_dir())
        return written[0]

    def test_abandon_keeps_current_files(self):
        self.init()
        target = self.crash_mid_init()
        target.write_text('user edit after the crash', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'managed recover PROJECT --abandon'):
            self.init()

        self.assertEqual(quiet_main(['--home', str(self.home), 'managed', 'recover', str(self.project),
                                     '--abandon']), 0)

        self.assertFalse((self.project / TRANSACTION).exists())
        self.assertEqual(target.read_text(encoding='utf-8'), 'user edit after the crash')
        self.assertTrue(list((self.project / '.ai-workbench').glob('managed-files.abandoned-*')))
        self.assertFalse(list(target.parent.glob('*.aiwh-*.tmp')))
        self.init(dry_run=True)

    def test_recover_without_abandon_restores(self):
        self.init()
        before = snapshot(self.project)
        self.crash_mid_init()
        self.assertEqual(quiet_main(['--home', str(self.home), 'managed', 'recover', str(self.project)]), 0)
        self.assertEqual(snapshot(self.project), before)


class RemoveRaceTests(AuditCase):
    def test_file_changed_before_unlink_is_kept_and_removal_rolled_back(self):
        self.init()
        original = ManagedFilePlan._transactional_remove
        touched = []

        def edit_then_remove(plan, target):
            if len(touched) == 1:
                Path(target).write_text('edited concurrently', encoding='utf-8')
            touched.append(Path(target))
            return original(plan, target)

        with patch.object(ManagedFilePlan, '_transactional_remove', edit_then_remove):
            with self.assertRaisesRegex(ValueError, 'changed while the operation was running'):
                remove_managed(self.project)
        self.assertTrue(touched[0].is_file())
        self.assertEqual(touched[1].read_text(encoding='utf-8'), 'edited concurrently')
        self.assertFalse((self.project / TRANSACTION).exists())


class InitExitCodeTests(AuditCase):
    def test_init_exits_1_on_conflicts(self):
        arguments = ['--home', str(self.home), 'init', str(self.project), '--profile', 'devops']
        self.assertEqual(quiet_main(arguments), 0)
        (self.project / 'AI-WORKBENCH.md').write_text('user owned', encoding='utf-8')
        self.assertEqual(quiet_main(arguments + ['--dry-run']), 1)
        self.assertEqual(quiet_main(arguments), 1)


class HelperTests(unittest.TestCase):
    def test_content_digest_normalizes_text_only(self):
        self.assertEqual(manifest.content_digest(b'a\r\nb\r\n'), manifest.content_digest(b'a\nb\n'))
        self.assertNotEqual(manifest.content_digest(b'\0a\r\n'), manifest.content_digest(b'\0a\n'))

    def test_has_ignore_rule(self):
        self.assertTrue(manifest.has_ignore_rule('**/.ai-workbench/\n'))
        self.assertFalse(manifest.has_ignore_rule('.ai-workbench-other/\n# .ai-workbench/\n'))


if __name__ == '__main__':
    unittest.main()


class AttachInteropTests(AuditCase):
    ITEMS = [{'id': 'abc', 'url': 'https://example.com/tool', 'title': 'Tool',
              'categories': ['devops'], 'sources': ['test']}]

    def attach(self):
        from forge_workbench.core import attach
        return attach(self.project, self.ITEMS, profiles=['devops'])

    def test_attach_then_init_adopts_attach_output(self):
        self.attach()
        result = self.init()
        self.assertEqual(result['managed_files']['conflicting'], [])
        agents = (self.project / 'AGENTS.md').read_text(encoding='utf-8')
        self.assertIn('## Forge Workbench project context', agents)
        self.assertEqual(agents.count('<!-- AIWH:BEGIN -->'), 1)

    def test_init_attach_init_and_remove_have_no_conflicts(self):
        self.init()
        self.attach()
        self.assertEqual(self.init()['managed_files']['conflicting'], [])
        self.attach()
        removed = workbench.remove_managed(self.project)
        self.assertEqual(removed['conflicting'], [])
        self.assertFalse((self.project / '.ai-workbench' / 'RESOURCES.md').exists())


@unittest.skipUnless(os.name == 'nt', 'Windows 8.3 short names')
class ShortPathTests(AuditCase):
    def test_short_8dot3_path_maps_inside_project(self):
        import ctypes
        project = self.root / 'project-with-a-long-directory-name'
        project.mkdir()
        buffer = ctypes.create_unicode_buffer(32768)
        ctypes.windll.kernel32.GetShortPathNameW(str(project), buffer, len(buffer))
        if '~' not in buffer.value:
            self.skipTest('8.3 names are disabled on this volume')
        plan = ManagedFilePlan(project, dry_run=True)
        self.assertEqual(str(plan._relative(Path(buffer.value) / 'extra.txt')), 'extra.txt')
