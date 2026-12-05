import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from forge_workbench.cli import main  # noqa: E402
from forge_workbench.core import merged_index, read_catalog, save_catalog  # noqa: E402
from forge_workbench.enrich import enrich_candidates  # noqa: E402
from forge_workbench.html_report import catalog_html  # noqa: E402
from forge_workbench.mcp_server import TOOLS, handle_request, serve_stdio  # noqa: E402
from forge_workbench.references import (  # noqa: E402
    CATALOG_PATH,
    _gh_repos_graphql,
    check_references,
    curate,
    draft_decisions,
    export_local_references,
    load_decisions,
    read_local_references,
    references_for,
    risk_index,
    suggest_areas,
    write_local_references,
    write_readme_counts,
)
from forge_workbench.semantic import build_index, search_index  # noqa: E402


def _run(argv):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = main(argv)
    return code, output.getvalue()


class SearchImprovementsTests(unittest.TestCase):
    def test_unicode_diacritics_and_first_dedup_and_auto_reindex(self):
        with tempfile.TemporaryDirectory() as home_dir:
            home = Path(home_dir)
            items = merged_index([], [
                {
                    'url': 'https://github.com/microsoft/playwright',
                    'title': 'microsoft/playwright',
                    'description': 'Automação de testes e ciência de dados para navegadores',
                    'topics': ['playwright', 'e2e-testing'],
                    'source': 'github:starred',
                },
                {
                    'url': 'https://example.test/alpha-only',
                    'title': 'Alpha Only Tool',
                    'description': 'Covers alpha diagnostics without beta support',
                    'source': 'browser:chrome:Default',
                },
                {
                    'url': 'https://example.test/alpha-beta',
                    'title': 'Alpha Beta Suite',
                    'description': 'Covers both alpha and beta workflows together',
                    'source': 'browser:chrome:Default',
                },
            ])
            save_catalog(items, home)

            # 1) Diacritics-insensitive Portuguese query works in FTS5
            pt_res = search_index('automacao ciencia', home=home, source='catalog', limit=5)
            self.assertTrue(pt_res['reindexed'])
            self.assertEqual(pt_res['results'][0]['url'], 'https://github.com/microsoft/playwright')

            # Second query without changes does not rebuild
            cached = search_index('automacao', home=home, source='catalog', limit=5)
            self.assertFalse(cached['reindexed'])

            # 2) Reindexing a single source does NOT wipe other sources
            search_index('playwright', home=home, source='references', reindex=True, limit=5)
            still_in_cat = search_index('Alpha Beta', home=home, source='catalog', limit=5)
            self.assertTrue(still_in_cat['results'])
            self.assertEqual(still_in_cat['results'][0]['url'], 'https://example.test/alpha-beta')

            # 3) AND-first ranking puts multi-term match ahead of single-term match
            and_res = search_index('alpha beta', home=home, source='catalog', limit=5)
            urls = [r['url'] for r in and_res['results']]
            self.assertEqual(urls[0], 'https://example.test/alpha-beta')
            self.assertIn('https://example.test/alpha-only', urls)

            # 4) Deduplication merges catalog + references entries sharing the same URL
            dedup = search_index('playwright', home=home, source='all', limit=10)
            pw_hits = [r for r in dedup['results'] if r['url'] == 'https://github.com/microsoft/playwright']
            self.assertEqual(len(pw_hits), 1)
            self.assertEqual(set(pw_hits[0]['sources']), {'catalog', 'references'})

            # 5) Auto-reindex detects modified catalog.json automatically
            more = merged_index(items, [{
                'url': 'https://example.test/brand-new-zephyr',
                'title': 'Zephyr Quantum Analyzer',
                'description': 'Unique keyword xylophonique for staleness detection',
                'source': 'github:starred',
            }])
            save_catalog(more, home)
            fresh = search_index('xylophonique', home=home, source='catalog', limit=5)
            self.assertTrue(fresh['reindexed'])
            self.assertEqual(fresh['results'][0]['url'], 'https://example.test/brand-new-zephyr')


class CurationAndSyncImprovementsTests(unittest.TestCase):
    def test_suggest_areas_weights_topics_and_applies_negative_keywords(self):
        pw = suggest_areas({
            'title': 'microsoft/playwright',
            'url': 'https://github.com/microsoft/playwright',
            'description': 'Web testing and browser automation framework',
            'topics': ['playwright', 'e2e-testing', 'electron'],
        })
        self.assertTrue(pw)
        self.assertEqual(pw[0]['area'], 'qa-testing')

        op = suggest_areas({
            'title': 'opf/openproject',
            'url': 'https://github.com/opf/openproject',
            'description': 'Open source project and portfolio management Jira alternative with Gantt charts',
            'topics': ['project-management', 'jira-alternative', 'gantt', 'kanban'],
        })
        areas = [entry['area'] for entry in op]
        self.assertIn('product-management', areas)
        self.assertNotIn('quant-finance', areas)

    def test_draft_decisions_and_enrich_category_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            candidates = curate([
                {
                    'url': 'https://github.com/example/awesome-testing',
                    'title': 'example/awesome-testing',
                    'description': 'Curated list of web testing tools',
                    'topics': ['awesome', 'playwright', 'e2e-testing'],
                    'license': 'GPL-3.0',
                    'stars': 1234,
                    'source': 'github:starred',
                },
            ], known=set())
            self.assertEqual(candidates[0]['stars'], 1234)
            self.assertEqual(candidates[0]['license'], 'GPL-3.0')

            enriched = enrich_candidates(
                candidates,
                model='fake-model',
                chat_fn=lambda url, model, prompt, schema: {
                    'summary': 'Curated web testing resources.',
                    'category': 'qa',
                    'kind': 'list',
                    'areas': ['qa-testing', 'invalid-area'],
                    'risk': ['experimental', 'unknown-risk'],
                },
            )
            self.assertEqual(enriched[0]['enrichment']['category'], 'qa')
            self.assertEqual(enriched[0]['enrichment']['kind'], 'list')
            self.assertEqual(enriched[0]['enrichment']['areas'], ['qa-testing'])

            draft = draft_decisions(enriched)
            draft_file = tmp_path / 'draft.json'
            draft_file.write_text(json.dumps(draft, indent=2), encoding='utf-8')
            loaded = load_decisions(draft_file)
            self.assertEqual(len(loaded['accept']), 1)
            entry = loaded['accept'][0]
            self.assertEqual(entry['category'], 'qa')
            self.assertEqual(entry['kind'], 'list')
            self.assertIn('licensing-check', entry['risk'])
            self.assertIn('experimental', entry['risk'])

    def test_graphql_batch_check_and_fallback(self):
        fake_stdout = json.dumps({
            'data': {
                'r0': {
                    'url': 'https://github.com/owner/one',
                    'isArchived': False,
                    'isFork': False,
                    'pushedAt': '2026-12-01T00:00:00Z',
                    'licenseInfo': {'spdxId': 'MIT'},
                },
                'r1': None,
            }
        })
        completed = mock.Mock(returncode=0, stdout=fake_stdout, stderr='')
        with mock.patch('forge_workbench.references.subprocess.run', return_value=completed):
            batch = _gh_repos_graphql(['owner/one', 'owner/missing'])
        self.assertIn('owner/one', batch)
        self.assertEqual(batch['owner/one']['license']['spdx_id'], 'MIT')
        self.assertNotIn('owner/missing', batch)

        fake_catalog = {
            'schema_version': 1,
            'references': {
                'a': {'url': 'https://github.com/owner/one', 'title': 'one', 'category': 'other', 'kind': 'repository', 'areas': ['backend']},
                'b': {'url': 'https://github.com/owner/missing', 'title': 'missing', 'category': 'other', 'kind': 'repository', 'areas': ['backend']},
            },
        }
        rest_calls = []

        def fake_rest(slug):
            rest_calls.append(slug)
            return {'_error': 'HTTP 404 Not Found'}

        with (mock.patch('forge_workbench.references.reference_catalog', return_value=fake_catalog),
              mock.patch('forge_workbench.references._gh_repo', side_effect=fake_rest)):
            report = check_references(
                batch_fetch=lambda slugs, batch_size=50: {
                    'owner/one': {'html_url': 'https://github.com/owner/one', 'archived': False, 'fork': False,
                                  'pushed_at': '2026-12-01T00:00:00Z', 'license': {'spdx_id': 'MIT'}},
                },
            )
        by_id = {row['id']: row for row in report}
        self.assertEqual(by_id['a']['status'], 'ok')
        self.assertEqual(by_id['b']['status'], 'missing')
        self.assertEqual(rest_calls, ['owner/missing'])

    def test_sync_tracks_active_sources_and_html_report_shortcuts(self):
        with tempfile.TemporaryDirectory() as home_dir:
            home = Path(home_dir)
            first_stars = [
                {'url': 'https://github.com/example/kept', 'title': 'Kept Repo', 'source': 'github:starred'},
                {'url': 'https://github.com/example/unstarred', 'title': 'Old Repo', 'source': 'github:starred'},
            ]
            with mock.patch('forge_workbench.cli.github_from_gh', return_value=first_stars):
                self.assertEqual(_run(['--home', str(home), 'sync', '--github'])[0], 0)
            second_stars = [first_stars[0]]
            with mock.patch('forge_workbench.cli.github_from_gh', return_value=second_stars):
                self.assertEqual(_run(['--home', str(home), 'sync', '--github'])[0], 0)
            items = {i['url']: i for i in read_catalog(home)}
            self.assertEqual(len(items), 2)
            self.assertTrue(items['https://github.com/example/kept']['active'])
            self.assertEqual(items['https://github.com/example/kept']['active_sources'], ['github:starred'])
            self.assertFalse(items['https://github.com/example/unstarred']['active'])
            self.assertEqual(items['https://github.com/example/unstarred']['active_sources'], [])

            html_doc = catalog_html(list(items.values()), generated='2026-12-05T00:00:00+00:00')
            self.assertIn('id="activity"', html_doc)
            self.assertIn('Copy +fav', html_doc)
            self.assertIn('forge-workbench favorite add resource ', html_doc)
            self.assertIn('"active": false', html_doc)


class LocalReferencesAndMcpServerTests(unittest.TestCase):
    def test_local_references_overlay_and_export_prune(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / 'home'
            custom_ref = {
                'private-demo-tool': {
                    'title': 'Private Demo Tool',
                    'url': 'https://private-demo.example.org/tool',
                    'category': 'other',
                    'kind': 'tool',
                    'areas': ['operations'],
                    'risk': ['experimental'],
                    'reviewed': '2026-12-05',
                    'description': 'Private overlay reference only stored locally.',
                }
            }
            write_local_references(home, custom_ref)
            self.assertIn('private-demo-tool', read_local_references(home))

            # Public-only excludes local; home-aware includes local
            pub_urls = {r['url'] for r in references_for(home=None)}
            eff_urls = {r['url'] for r in references_for(home=home)}
            self.assertNotIn('https://private-demo.example.org/tool', pub_urls)
            self.assertIn('https://private-demo.example.org/tool', eff_urls)
            self.assertEqual(risk_index(home=home).get('https://private-demo.example.org/tool'), ['experimental'])

            # Search picks up local references automatically
            res = search_index('Private Demo Tool', home=home, source='references', limit=5)
            self.assertTrue(any(r['url'] == 'https://private-demo.example.org/tool' for r in res['results']))

            # export_local_references with prune on a copied catalog
            cat_copy = tmp_path / 'catalog.json'
            cat_data = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
            cat_data['references']['sample-piracy'] = {
                'title': 'Sample High Risk Index',
                'url': 'https://sample-risk.example.org/list',
                'category': 'piracy-indexes',
                'kind': 'list',
                'areas': ['content-creation'],
                'risk': ['piracy'],
            }
            cat_copy.write_text(json.dumps(cat_data, indent=2), encoding='utf-8')
            exported = export_local_references(home, category='piracy-indexes', prune=True, catalog_path=cat_copy)
            self.assertGreaterEqual(exported['moved'], 1)
            self.assertTrue(exported['pruned'])
            pruned_cat = json.loads(cat_copy.read_text(encoding='utf-8'))
            self.assertNotIn('sample-piracy', pruned_cat['references'])
            self.assertIn('sample-piracy', read_local_references(home))

    def test_mcp_stdio_server_is_read_only_and_handles_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home = tmp_path / 'home'
            project = tmp_path / 'proj'
            project.mkdir()
            (project / 'README.md').write_text('# Demo\nFastAPI backend\n', encoding='utf-8')
            (project / 'app.py').write_text('def hello():\n    return 1\n', encoding='utf-8')
            save_catalog(merged_index([], [{
                'url': 'https://github.com/example/mcp-target',
                'title': 'MCP Target Repo',
                'description': 'FastAPI helper for local MCP tests',
                'source': 'github:starred',
            }]), home)

            requests = [
                json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05'}}),
                json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}),
                json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}),
                json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'}),
                json.dumps({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {
                    'name': 'workbench_search', 'arguments': {'query': 'MCP Target', 'source': 'catalog'}}}),
                json.dumps({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {
                    'name': 'workbench_resume_preview', 'arguments': {'project': str(project)}}}),
                json.dumps({'jsonrpc': '2.0', 'id': 6, 'method': 'tools/call', 'params': {
                    'name': 'workbench_map', 'arguments': {'project': str(project)}}}),
                json.dumps({'jsonrpc': '2.0', 'id': 7, 'method': 'unknown/method'}),
                '{not valid json',
            ]
            stdin = io.StringIO('\n'.join(requests) + '\n')
            stdout = io.StringIO()
            code = serve_stdio(stdin, stdout, home=home)
            self.assertEqual(code, 0)

            responses = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
            # Notification produces no response -> 8 responses for 9 lines
            self.assertEqual(len(responses), 8)
            self.assertEqual(responses[0]['result']['serverInfo']['name'], 'forge-workbench')
            self.assertEqual(responses[1]['result'], {})
            self.assertEqual(len(responses[2]['result']['tools']), len(TOOLS))
            search_payload = json.loads(responses[3]['result']['content'][0]['text'])
            self.assertEqual(search_payload['results'][0]['title'], 'MCP Target Repo')
            # Resume preview MUST NOT write .ai-workbench/
            self.assertFalse((project / '.ai-workbench').exists())
            map_payload = json.loads(responses[5]['result']['content'][0]['text'])
            self.assertEqual(map_payload['files_scanned'], 2)
            self.assertEqual(len(map_payload['modules']), 1)
            self.assertEqual(responses[6]['error']['code'], -32601)
            self.assertEqual(responses[7]['error']['code'], -32700)

            bad_tool = handle_request({'jsonrpc': '2.0', 'id': 9, 'method': 'tools/call',
                                       'params': {'name': 'no_such_tool', 'arguments': {}}}, home=home)
            self.assertEqual(bad_tool['error']['code'], -32602)

    def test_write_readme_counts_preserves_by_default_and_can_normalize_lf(self):
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / 'README.md'
            readme.write_bytes(b'Includes **1** curated public references\r\nFilter 1 curated public references\r\n')
            self.assertTrue(write_readme_counts(readme))
            self.assertIn(b'\r\n', readme.read_bytes())
            self.assertTrue(write_readme_counts(readme, normalize_lf=True))
            raw = readme.read_bytes()
            self.assertNotIn(b'\r\n', raw)
            self.assertIn(b'curated public references\n', raw)


if __name__ == '__main__':
    unittest.main()
