import os
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from forge_workbench import core  # noqa: E402
from forge_workbench import cli  # noqa: E402
from forge_workbench import doc_index, semantic  # noqa: E402


class HomeMigrationTests(unittest.TestCase):
    def test_cli_dry_run_reads_legacy_without_copying(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = root / 'old', root / 'new'
            old.mkdir()
            (old / 'catalog.json').write_text(
                '{"version": 1, "items": [{"id": "x", "url": "https://example.org/tool", '
                '"title": "Old", "sources": []}]}', encoding='utf-8')
            stars = root / 'stars.json'
            stars.write_text('[]', encoding='utf-8')
            output = io.StringIO()
            with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                  mock.patch.object(core, 'DEFAULT_HOME', new),
                  mock.patch.object(cli, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(cli, 'NEW_DEFAULT_HOME', new),
                  mock.patch.object(cli, 'DEFAULT_HOME', new),
                  mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': ''}),
                  contextlib.redirect_stdout(output)):
                self.assertEqual(cli.main(['sync', '--stars-json', str(stars), '--dry-run']), 0)
                self.assertFalse(new.exists())
            self.assertIn('1 unique', output.getvalue())

    def test_new_environment_override_precedes_legacy_override(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, AIWH_HOME=str(Path(directory) / 'legacy'),
                       FORGE_WORKBENCH_HOME=str(Path(directory) / 'forge'))
            command = [sys.executable, '-c', 'from forge_workbench.core import DEFAULT_HOME; print(DEFAULT_HOME)']
            source = Path(__file__).resolve().parents[1] / 'src'
            result = subprocess.run(command, cwd=source, env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), env['FORGE_WORKBENCH_HOME'])
            env.pop('FORGE_WORKBENCH_HOME')
            result = subprocess.run(command, cwd=source, env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), env['AIWH_HOME'])

    def test_copy_once_preserves_legacy_and_existing_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = root / '.ai-workbench-hub', root / '.forge-workbench'
            old.mkdir()
            (old / 'catalog.json').write_bytes(b'{"items": []}')
            (old / 'nested').mkdir()
            (old / 'nested' / 'docs.json').write_bytes(b'{"roots": []}')
            with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                  mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': ''})):
                self.assertEqual(core.prepare_private_home(new), new)
                self.assertEqual((new / 'catalog.json').read_bytes(), b'{"items": []}')
                self.assertEqual((new / 'nested' / 'docs.json').read_bytes(), b'{"roots": []}')
                (new / 'catalog.json').write_bytes(b'new data')
                (old / 'catalog.json').write_bytes(b'old data')
                self.assertEqual(core.prepare_private_home(new), new)
                self.assertEqual((new / 'catalog.json').read_bytes(), b'new data')
                self.assertEqual((old / 'catalog.json').read_bytes(), b'old data')

    def test_overrides_do_not_trigger_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = root / 'old', root / 'new'
            old.mkdir()
            with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                  mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': str(new), 'AIWH_HOME': ''})):
                self.assertEqual(core.prepare_private_home(new), new)
                self.assertFalse(new.exists())
            with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                  mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': str(old)})):
                self.assertEqual(core.prepare_private_home(old), old)
                self.assertFalse(new.exists())

    def test_programmatic_default_readers_migrate_before_access(self):
        for reader in (lambda: core.read_catalog(), lambda: core.catalog_metadata(),
                       lambda: doc_index.list_doc_roots(),
                       lambda: semantic.search_index('test', source='catalog')):
            with self.subTest(reader=reader), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                old, new = root / 'old', root / 'new'
                old.mkdir()
                (old / 'catalog.json').write_text('{"version": 1, "items": []}', encoding='utf-8')
                (old / 'docs.json').write_text('{"roots": []}', encoding='utf-8')
                with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                      mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                      mock.patch.object(core, 'DEFAULT_HOME', new),
                      mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': ''})):
                    reader()
                    self.assertEqual((new / 'catalog.json').read_bytes(),
                                     (old / 'catalog.json').read_bytes())
                    self.assertTrue((new / 'docs.json').is_file())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = root / 'old', root / 'new'
            old.mkdir()
            with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                  mock.patch.object(core, 'DEFAULT_HOME', new),
                  mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': ''})):
                self.assertEqual(core.read_catalog(new), [])
                self.assertFalse(new.exists())
                self.assertEqual(core.prepare_private_home(new, explicit=True), new)
                self.assertFalse(new.exists())

    def test_programmatic_default_writers_migrate_before_write(self):
        for writer in (lambda: core.save_catalog([]),
                       lambda: semantic.build_index(source='catalog')):
            with self.subTest(writer=writer), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                old, new = root / 'old', root / 'new'
                old.mkdir()
                legacy = b'{"version": 1, "items": []}'
                (old / 'catalog.json').write_bytes(legacy)
                with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                      mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                      mock.patch.object(core, 'DEFAULT_HOME', new),
                      mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': ''})):
                    writer()
                    self.assertTrue((new / 'catalog.json').is_file())
                    self.assertEqual((old / 'catalog.json').read_bytes(), legacy)

    def test_link_in_legacy_home_fails_before_creating_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old, new = root / 'old', root / 'new'
            old.mkdir()
            target = root / 'outside.txt'
            target.write_text('private', encoding='utf-8')
            try:
                (old / 'link.txt').symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')
            with (mock.patch.object(core, 'LEGACY_DEFAULT_HOME', old),
                  mock.patch.object(core, 'NEW_DEFAULT_HOME', new),
                  mock.patch.dict(os.environ, {'FORGE_WORKBENCH_HOME': '', 'AIWH_HOME': ''})):
                with self.assertRaisesRegex(ValueError, 'contains a link'):
                    core.prepare_private_home(new)
                self.assertFalse(new.exists())


if __name__ == '__main__':
    unittest.main()
