import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from forge_workbench.cli import main  # noqa: E402
from forge_workbench.core import merged_index, save_catalog  # noqa: E402
from forge_workbench.favorites import list_favorites, open_favorite, read_favorites, set_favorite  # noqa: E402


class FavoriteTests(unittest.TestCase):
    def test_all_capability_kinds_and_open_shortcuts(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / 'private'
            project = Path(directory) / 'project'
            project.mkdir()
            keys = {'project': str(project), 'resource': 'https://example.org/tool',
                    'skill': 'wb-repo-intake', 'profile': 'frontend',
                    'agent': 'frontend-engineer', 'area': 'frontend',
                    'mcp': 'github', 'plugin': 'figma'}
            for kind, key in keys.items():
                self.assertTrue(set_favorite(home, kind, key)[0])
            self.assertEqual(len(read_favorites(home)), len(keys))
            targets = {}
            for kind, key in keys.items():
                targets[kind] = open_favorite(home, kind, key, launch=lambda target: True)
            self.assertEqual(targets['resource'], keys['resource'])
            self.assertTrue(targets['project'].startswith('file:'))
            self.assertTrue(targets['skill'].endswith('/SKILL.md'))
            self.assertTrue(targets['profile'].endswith('/frontend.json'))
            self.assertTrue(targets['agent'].endswith('/frontend-engineer.md'))
            self.assertTrue(targets['area'].endswith('/areas/catalog.json'))
            self.assertTrue(targets['mcp'].startswith('https://'))
            self.assertTrue(targets['plugin'].endswith('/plugins/catalog.json'))
            with mock.patch('forge_workbench.favorites.webbrowser.open', return_value=True) as launcher:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(['--home', str(home), 'favorite', 'open',
                                           'resource', keys['resource']]), 0)
                launcher.assert_called_once_with(keys['resource'])

    def test_open_requires_saved_item_and_available_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with self.assertRaisesRegex(ValueError, 'Favorite not found'):
                open_favorite(home, 'resource', 'https://example.org/no', launch=lambda target: True)
            set_favorite(home, 'resource', 'https://example.org/tool')
            with self.assertRaisesRegex(RuntimeError, 'No application opened'):
                open_favorite(home, 'resource', 'https://example.org/tool', launch=lambda target: False)
            with self.assertRaisesRegex(ValueError, 'Unknown profile'):
                set_favorite(home, 'profile', 'missing-profile')

    def test_resource_favorite_survives_catalog_sync_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            catalog = merged_index([], [{'url': 'https://github.com/Owner/Repo',
                                         'title': 'Repository', 'source': 'github:starred',
                                         'stars': 5}])
            save_catalog(catalog, home)
            changed, favorite = set_favorite(home, 'resource', catalog[0]['id'], category='Tools')
            self.assertTrue(changed)
            self.assertEqual(favorite['key'], 'https://github.com/owner/repo')
            self.assertFalse(set_favorite(home, 'resource', 'https://github.com/owner/repo',
                                          category='Tools')[0])
            self.assertEqual(len(read_favorites(home)), 1)
            save_catalog(merged_index(catalog, [{'url': 'https://github.com/owner/repo',
                                                 'source': 'github:starred', 'stars': 9}]), home)
            self.assertEqual(read_favorites(home)[0]['key'], favorite['key'])
            self.assertTrue(set_favorite(home, 'resource', favorite['key'], remove=True)[0])
            self.assertFalse(set_favorite(home, 'resource', favorite['key'], remove=True)[0])
            self.assertEqual(read_favorites(home), [])

    def test_projects_skills_filters_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / 'private'
            project = Path(directory) / 'my-project'
            project.mkdir()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(['--home', str(home), 'favorite', 'add', 'project', str(project),
                                       '--category', 'Current']), 0)
                self.assertEqual(main(['--home', str(home), 'favorite', 'add', 'skill', 'wb-repo-intake']), 0)
            self.assertEqual(len(list_favorites(home)), 2)
            self.assertEqual([x['title'] for x in list_favorites(home, kind='project', category='current')],
                             ['my-project'])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(['--home', str(home), 'favorite', 'list', '--json']), 0)
            self.assertEqual(len(json.loads(out.getvalue())), 2)
            project.rmdir()
            self.assertTrue(set_favorite(home, 'project', str(project), remove=True)[0])

    def test_invalid_input_does_not_replace_existing_favorites(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            set_favorite(home, 'resource', 'https://example.org/tool')
            before = (home / 'favorites.json').read_bytes()
            for key in ('not-a-url', 'https://name:password@example.org/tool'):
                with self.assertRaises(ValueError):
                    set_favorite(home, 'resource', key)
            self.assertEqual((home / 'favorites.json').read_bytes(), before)
            set_favorite(home, 'resource', 'https://example.org/?token=secret')
            self.assertNotIn('secret', (home / 'favorites.json').read_text(encoding='utf-8'))

    def test_html_report_reflects_private_favorite_state(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            url = 'https://github.com/a/b'
            save_catalog(merged_index([], [{'url': url, 'title': 'Repo',
                                           'source': 'github:starred', 'stars': 0}]), home)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--home', str(home), 'report', '--html']), 0)
                self.assertEqual(main(['--home', str(home), 'favorite', 'add', 'resource', url]), 0)
            page = (home / 'catalog.html').read_text(encoding='utf-8')
            self.assertIn('"favorite": true', page)
            self.assertIn('"stars": 0', page)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(['--home', str(home), 'favorite', 'remove', 'resource', url]), 0)
            self.assertIn('"favorite": false', (home / 'catalog.html').read_text(encoding='utf-8'))

    def test_report_refresh_failure_keeps_saved_favorite(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / 'catalog.html').write_text('previous', encoding='utf-8')
            errors = io.StringIO()
            with (mock.patch('forge_workbench.cli._write_html_report', side_effect=OSError('disk busy')),
                  contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors)):
                self.assertEqual(main(['--home', str(home), 'favorite', 'add', 'resource',
                                       'https://example.org/tool']), 0)
            self.assertEqual(len(read_favorites(home)), 1)
            self.assertEqual((home / 'catalog.html').read_text(encoding='utf-8'), 'previous')
            self.assertIn('Catalog HTML refresh failed', errors.getvalue())


if __name__ == '__main__':
    unittest.main()
