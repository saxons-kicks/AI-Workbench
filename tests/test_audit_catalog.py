"""Regression tests for audited catalog, reference and favorites defects."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from forge_workbench import core, enrich, favorites, references as refs  # noqa: E402
from forge_workbench.cli import main  # noqa: E402
from forge_workbench.core import (atomic_replace, canonical_url, merged_index, new_since, read_catalog,  # noqa: E402
                                  redact_url, sanitize_resources, save_catalog, url_privacy_issue)
from forge_workbench.html_report import catalog_html  # noqa: E402


def _temp_dir(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _tmp_catalog(test):
    path = _temp_dir(test) / 'catalog.json'
    path.write_bytes(refs.CATALOG_PATH.read_bytes())
    return path


def _entry(**changes):
    data = refs.reference_catalog()
    category = next(iter(data['categories']))
    area = data['categories'][category]['areas'][0]
    return {'url': 'https://example.org/new-tool', 'category': category, 'areas': [area], **changes}


def _local_ref(**changes):
    data = refs.reference_catalog()
    category = next(iter(data['categories']))
    ref = {'title': 'Private tool', 'url': 'https://private.example.org/tool', 'category': category,
           'kind': 'site', 'areas': [data['categories'][category]['areas'][0]], 'risk': []}
    ref.update(changes)
    return ref


class RedactionTests(unittest.TestCase):
    """H1: credentials never survive redaction or reach the public catalog."""

    LEAKS = ['https://app.example.com/cb#access_token=SECRET&token_type=bearer',
             'https://maps.googleapis.com/x?key=SECRET',
             'https://acct.blob.core.windows.net/c/f?sv=1&se=2&sig=SECRET',
             'https://app.example.com/cb?code=SECRET&state=SECRET',
             'https://gitlab.com/api?private_token=SECRET',
             'https://x.example/?client_secret=SECRET&X-Goog-Signature=SECRET&AWSAccessKeyId=SECRET',
             'https://x.example/?my_token=SECRET&dbPassword=SECRET&upload_signature=SECRET&app_secret_v2=SECRET']

    def test_secret_params_and_fragments_are_removed(self):
        for url in self.LEAKS:
            kept, _ = sanitize_resources([{'url': url}])
            self.assertNotIn('SECRET', kept[0]['url'], url)
            self.assertNotIn('SECRET', canonical_url(kept[0]['url']), url)
            self.assertEqual(url_privacy_issue(kept[0]['url']), '', url)
            self.assertTrue(url_privacy_issue(url), url)

    def test_userinfo_is_dropped_and_flagged(self):
        self.assertEqual(redact_url('https://user:p4ss@example.com/x'), 'https://example.com/x')
        self.assertTrue(core.sensitive_url_reason('https://user:p4ss@example.com/x'))
        self.assertEqual(sanitize_resources([{'url': 'https://user:p4ss@example.com/x'}]), ([], 1))

    def test_route_fragments_and_anchors_are_kept(self):
        self.assertEqual(redact_url('https://app.example.com/#/docs/a'), 'https://app.example.com/#/docs/a')
        self.assertEqual(redact_url('https://app.example.com/#!/x'), 'https://app.example.com/#!/x')
        self.assertEqual(redact_url('https://example.com/p#section-2'), 'https://example.com/p#section-2')
        self.assertEqual(redact_url('https://app.example.com/#/cb?access_token=S&tab=1'),
                         'https://app.example.com/#/cb?tab=1')
        self.assertEqual(redact_url('https://example.com/p?q=x&page=2'), 'https://example.com/p?q=x&page=2')

    def test_validate_references_rejects_unpublishable_urls(self):
        for url in ('https://user:tok@example.net/repo', 'https://example.org/p?api_key=x',
                    'https://example.org/page#access_token=x'):
            data = refs.reference_catalog()
            key = next(iter(data['references']))
            data['references'][key]['url'] = url
            with self.assertRaisesRegex(ValueError, key):
                refs.validate_references(data)

    def test_accept_reference_refuses_secret_urls(self):
        path = _tmp_catalog(self)
        before = path.read_bytes()
        for url in ('https://example.org/page#access_token=SECRET', 'https://user:tok@example.net/repo',
                    'https://example.org/x?sig=SECRET'):
            with self.assertRaisesRegex(ValueError, 'Refusing'):
                refs.accept_reference(_entry(url=url), catalog_path=path)
        self.assertEqual(path.read_bytes(), before)

    def test_public_catalog_still_validates(self):
        self.assertGreater(refs.validate_references()['references'], 0)
        for key, ref in refs.reference_catalog()['references'].items():
            self.assertEqual(url_privacy_issue(ref['url']), '', key)


class ExportOverlayTests(unittest.TestCase):
    """H2: the public catalog is pruned only after the overlay is safely written."""

    def test_failed_overlay_write_keeps_public_entries(self):
        path = _tmp_catalog(self)
        home = _temp_dir(self) / 'home'
        home.mkdir()
        data = json.loads(path.read_text(encoding='utf-8'))
        category = next(iter(data['categories']))
        exported = [k for k, v in data['references'].items() if v['category'] == category]
        self.assertTrue(exported)
        # An existing overlay entry duplicating a public URL that is not exported makes validation fail.
        other = next(v for v in data['references'].values() if v['category'] != category)
        (home / 'local-references.json').write_text(
            json.dumps({'schema_version': 1, 'references': {'mine': dict(other)}}), encoding='utf-8')
        with self.assertRaises(ValueError):
            refs.export_local_references(home, category=category, prune=True, catalog_path=path)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), data)

    def test_export_validates_against_passed_catalog(self):
        path = _tmp_catalog(self)
        home = _temp_dir(self) / 'home'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['categories']['custom-only'] = {'label': 'Custom', 'areas': [next(iter(data['categories'].values()))['areas'][0]]}
        key = next(iter(data['references']))
        data['references'][key]['category'] = 'custom-only'
        path.write_text(json.dumps(data), encoding='utf-8')
        result = refs.export_local_references(home, category='custom-only', prune=True, catalog_path=path)
        self.assertEqual(result['moved'], 1)
        self.assertTrue(result['pruned'])
        self.assertNotIn(key, json.loads(path.read_text(encoding='utf-8'))['references'])


class MergeCollisionTests(unittest.TestCase):
    """M1: entries whose keys now collide are merged, not overwritten."""

    def test_colliding_old_entries_keep_history(self):
        old = [{'id': 'a', 'url': 'https://example.com/p?token=1', 'title': 'A', 'sources': ['s1'],
                'active_sources': ['s1'], 'first_seen': '2026-01-01T00:00:00+00:00',
                'last_seen': '2026-02-01T00:00:00+00:00'},
               {'id': 'b', 'url': 'https://example.com/p?token=2', 'title': '', 'description': 'desc',
                'sources': ['s2'], 'active_sources': ['s2'], 'first_seen': '2026-03-01T00:00:00Z',
                'last_seen': '2026-04-01T00:00:00Z'}]
        merged = merged_index(old, [])
        self.assertEqual(len(merged), 1)
        item = merged[0]
        self.assertEqual(item['sources'], ['s1', 's2'])
        self.assertEqual(item['active_sources'], ['s1', 's2'])
        self.assertEqual(item['first_seen'], '2026-01-01T00:00:00+00:00')
        self.assertEqual(item['last_seen'], '2026-04-01T00:00:00Z')
        self.assertEqual((item['title'], item['description']), ('A', 'desc'))
        self.assertNotIn('token', item['url'])


class LocalOverlayValidationTests(unittest.TestCase):
    """M2: malformed overlay entries fail with a ValueError naming the key."""

    def test_missing_fields_raise_value_error(self):
        home = _temp_dir(self)
        for broken in ({k: v for k, v in _local_ref().items() if k != 'areas'},
                       {k: v for k, v in _local_ref().items() if k != 'title'},
                       {k: v for k, v in _local_ref().items() if k != 'url'}):
            (home / 'local-references.json').write_text(
                json.dumps({'schema_version': 1, 'references': {'broken-one': broken}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'broken-one'):
                refs.references_for(['ai-automation'], home=home)

    def test_valid_overlay_with_bom_is_merged(self):
        home = _temp_dir(self)
        payload = json.dumps({'schema_version': 1, 'references': {'mine': _local_ref()}})
        (home / 'local-references.json').write_bytes(b'\xef\xbb\xbf' + payload.encode('utf-8'))
        rows = refs.references_for(home=home)
        self.assertTrue(any(row['id'] == 'mine' and row.get('local') for row in rows))


class FavoriteUrlTests(unittest.TestCase):
    """M3: favorites open the original address, not the canonical key."""

    def test_canonical_url_keeps_github_path_case_and_route_fragments(self):
        self.assertEqual(canonical_url('https://GitHub.com/Owner/Repo/blob/Main/README.md'),
                         'https://github.com/owner/repo/blob/Main/README.md')
        self.assertEqual(canonical_url('https://app.example.com/#/docs/a'), 'https://app.example.com/#/docs/a')
        self.assertEqual(canonical_url('https://example.com/p#anchor'), 'https://example.com/p')

    def test_open_uses_stored_url(self):
        home = _temp_dir(self)
        url = 'https://github.com/Owner/Repo/blob/Main/README.md'
        _, item = favorites.set_favorite(home, 'resource', url)
        self.assertEqual(item['url'], url)
        opened = []
        target = favorites.open_favorite(home, 'resource', url, launch=lambda u: opened.append(u) or True)
        self.assertEqual(target, url)
        spa = 'https://app.example.com/#/settings/profile'
        favorites.set_favorite(home, 'resource', spa)
        self.assertEqual(favorites.open_favorite(home, 'resource', spa, launch=lambda u: True), spa)

    def test_legacy_items_without_url_fall_back_to_key(self):
        home = _temp_dir(self)
        legacy = 'https://github.com/owner/repo/blob/main/readme.md'
        (home / 'favorites.json').write_text(json.dumps({'version': 1, 'items': [
            {'kind': 'resource', 'key': legacy, 'title': 'Old', 'category': 'resources',
             'added_at': '2026-01-01T00:00:00+00:00'}]}), encoding='utf-8')
        self.assertEqual(favorites.open_favorite(home, 'resource', legacy, launch=lambda u: True), legacy)
        # A legacy (fully lowercased) key is still found from the original-case address, which is opened.
        original = 'https://github.com/Owner/Repo/blob/main/README.md'
        target = favorites.open_favorite(home, 'resource', original, launch=lambda u: True)
        self.assertEqual(target, 'https://github.com/owner/repo/blob/main/README.md')


class EnrichTests(unittest.TestCase):
    """M4: malformed model output and odd candidate fields become per-item errors."""

    def test_bad_model_output_is_per_item(self):
        responses = iter([['not', 'a', 'dict'], {'summary': None, 'areas': 'ai-automation', 'category': ['x'],
                                                   'kind': None, 'risk': None}])
        candidates = [{'title': None, 'url': 'https://a.example', 'description': None, 'topics': None},
                      {'title': 'B', 'url': 'https://b.example', 'topics': ['x', 3]}]
        with mock.patch.object(enrich, 'area_catalog', return_value={'ai-automation': {}}):
            result = enrich.enrich_candidates(candidates, model='m', chat_fn=lambda *a, **k: next(responses))
        self.assertIn('error', result[0]['enrichment'])
        self.assertEqual(result[1]['enrichment']['areas'], [])
        self.assertEqual(result[1]['enrichment']['summary'], '')


class AtomicReplaceTests(unittest.TestCase):
    """L1: transient Windows sharing violations are retried."""

    def test_retries_permission_error(self):
        real = core.os.replace
        calls = []

        def flaky(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError(5, 'Access is denied')
            return real(src, dst)

        directory = _temp_dir(self)
        src, dst = directory / 'a.tmp', directory / 'b.json'
        src.write_text('x', encoding='utf-8')
        with mock.patch.object(core.os, 'replace', flaky):
            atomic_replace(src, dst, delay=0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(dst.read_text(encoding='utf-8'), 'x')

    def test_gives_up_after_attempts(self):
        with mock.patch.object(core.os, 'replace', side_effect=PermissionError(5, 'denied')) as replace:
            with self.assertRaises(PermissionError):
                atomic_replace('a', 'b', attempts=3, delay=0)
        self.assertEqual(replace.call_count, 3)


class RejectionTests(unittest.TestCase):
    """L2 and L8: rejections are keyed by redacted URL and written safely."""

    def test_rejection_key_is_redacted(self):
        home = _temp_dir(self)
        key = refs.reject_reference(home, 'https://example.org/tool?token=SECRET', 'noise')
        self.assertEqual(key, 'https://example.org/tool')
        self.assertNotIn('SECRET', (home / 'curation-rejections.json').read_text(encoding='utf-8'))
        candidates = refs.curate([{'url': 'https://example.org/tool?token=OTHER', 'title': 'T'}],
                                 known=set(), rejected=refs.read_rejections(home))
        self.assertEqual(candidates, [])
        self.assertEqual([p.name for p in home.iterdir() if p.suffix == '.tmp'], [])

    def test_sensitive_rejection_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'Refusing'):
            refs.reject_reference(_temp_dir(self), 'https://tokenized.play.google.com/x')

    def test_decisions_reject_without_url_is_value_error(self):
        path = _temp_dir(self) / 'decisions.json'
        path.write_text(json.dumps({'reject': [{'reason': 'x'}]}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'reject entry 1 needs a non-empty url'):
            refs.load_decisions(path)


class HtmlExportSourceTests(unittest.TestCase):
    """L3: each HTML export is its own source."""

    PAGE = '<DL><DT><A HREF="{url}">{title}</A></DL>'

    def test_syncing_one_export_keeps_the_other_active(self):
        directory = _temp_dir(self)
        home = directory / 'home'
        a, b = directory / 'a.html', directory / 'b.html'
        a.write_text(self.PAGE.format(url='https://a.example/x', title='A'), encoding='utf-8')
        b.write_text(self.PAGE.format(url='https://b.example/y', title='B'), encoding='utf-8')
        self.assertNotEqual(core.browser_html_export(a)[0]['source'], core.browser_html_export(b)[0]['source'])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--home', str(home), 'sync', '--html', str(a)]), 0)
            self.assertEqual(main(['--home', str(home), 'sync', '--html', str(b)]), 0)
        items = {item['url']: item for item in read_catalog(home)}
        self.assertTrue(items['https://a.example/x']['active'])
        self.assertTrue(items['https://b.example/y']['active'])


class HtmlReportTests(unittest.TestCase):
    """L4: malformed catalog fields do not crash the report."""

    def test_none_title_and_non_string_topics(self):
        page = catalog_html([{'id': 'x', 'title': None, 'url': 'https://e.example', 'description': None,
                              'topics': [1, None, 'ok'], 'categories': None, 'sources': 'src'}],
                            generated='now')
        self.assertIn('https://e.example', page)
        self.assertIn('"sources": ["src"]', page)


class NewSinceTests(unittest.TestCase):
    """L5: timestamps are compared as instants, not strings."""

    def test_timezones_and_invalid_since(self):
        items = [{'id': 'a', 'first_seen': '2026-11-05T01:00:00+02:00'},  # 2026-11-04T23:00Z
                 {'id': 'b', 'first_seen': '2026-11-05T00:30:00Z'},
                 {'id': 'c', 'first_seen': 'garbage'}, {'id': 'd'}]
        self.assertEqual([x['id'] for x in new_since(items, '2026-11-05')], ['b'])
        self.assertEqual([x['id'] for x in new_since(items, '2026-11-04T22:00:00Z')], ['a', 'b'])
        with self.assertRaises(ValueError):
            new_since(items, 'last week')


class BomTests(unittest.TestCase):
    """L6: UTF-8 BOM files are accepted."""

    def test_favorites_and_rejections_with_bom(self):
        home = _temp_dir(self)
        (home / 'favorites.json').write_bytes(b'\xef\xbb\xbf' + json.dumps({'version': 1, 'items': []}).encode())
        (home / 'curation-rejections.json').write_bytes(
            b'\xef\xbb\xbf' + json.dumps({'version': 1, 'rejected': {'k': {}}}).encode())
        self.assertEqual(favorites.read_favorites(home), [])
        self.assertEqual(refs.read_rejections(home), {'k': {}})


class MarkdownTitleTests(unittest.TestCase):
    """L7: titles cannot break the generated table."""

    def test_accept_normalizes_and_validation_rejects_control_chars(self):
        path = _tmp_catalog(self)
        key = refs.accept_reference(_entry(title='Line one\nline ] two\t'), catalog_path=path)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['references'][key]['title'],
                         'Line one line ] two')
        data = refs.reference_catalog()
        first = next(iter(data['references']))
        data['references'][first]['title'] = 'bad\ntitle'
        with self.assertRaisesRegex(ValueError, 'control characters'):
            refs.validate_references(data)

    def test_table_row_escapes_brackets(self):
        data = refs.reference_catalog()
        first = next(iter(data['references']))
        data['references'][first]['title'] = 'Odd ] title | pipe'
        with mock.patch.object(refs, 'reference_catalog', return_value=data):
            document = refs.references_markdown()
        self.assertIn('[Odd \\] title \\| pipe](', document)


class CatalogFileTests(unittest.TestCase):
    """L8: invalid catalog shapes and taxonomy reloads."""

    def test_list_catalog_is_clear_value_error(self):
        home = _temp_dir(self)
        (home / 'catalog.json').write_text('[]', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Invalid private catalog'):
            read_catalog(home)

    def test_taxonomy_loaded_once_per_merge(self):
        incoming = [{'url': f'https://e.example/{i}', 'title': str(i), 'source': 's'} for i in range(50)]
        with mock.patch.object(core, 'load_taxonomy', wraps=core.load_taxonomy) as loader:
            merged_index([], incoming)
        self.assertEqual(loader.call_count, 1)

    def test_save_catalog_round_trip(self):
        home = _temp_dir(self)
        save_catalog(merged_index([], [{'url': 'https://e.example/a', 'source': 's'}]), home)
        self.assertEqual(len(read_catalog(home)), 1)


if __name__ == '__main__':
    unittest.main()
