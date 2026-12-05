"""Regression tests for the MCP server, CLI error handling, usage and project-map audit fixes."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from forge_workbench import __version__  # noqa: E402
from forge_workbench.mcp_server import (MAX_REQUEST_CHARS, PROTOCOL_VERSION,  # noqa: E402
                                         SUPPORTED_PROTOCOL_VERSIONS, coerce_arguments, handle_request,
                                         serve_stdio)
from forge_workbench.project_map import map_project  # noqa: E402
from forge_workbench.usage import encode_project, usage_report  # noqa: E402


def call(name, arguments, req_id=1):
    return {'jsonrpc': '2.0', 'id': req_id, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}


def subprocess_env():
    env = dict(os.environ)
    env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
    env.pop('FORGE_WORKBENCH_DEBUG', None)
    return env


def run_cli(*args, home, cwd=None):
    return subprocess.run([sys.executable, '-m', 'forge_workbench', '--home', str(home), *args],
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          env=subprocess_env(), cwd=str(cwd or home), timeout=120)


class McpSubprocessTests(unittest.TestCase):
    def test_real_stdio_round_trip_is_utf8_and_lf_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'home'
            requests = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                call('workbench_search', {'query': 'café ação', 'source': 'catalog'}, req_id=2),
                call('workbench_map', {'project': str(Path(tmp) / 'não-existe')}, req_id=3),
                {'jsonrpc': '2.0', 'id': 4, 'method': 'ping'},
            ]
            payload = ''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in requests).encode('utf-8')
            result = subprocess.run([sys.executable, '-m', 'forge_workbench', '--home', str(home), 'mcp', 'serve'],
                                    input=payload, capture_output=True, env=subprocess_env(), timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
            self.assertNotIn(b'\r\n', result.stdout)
            responses = [json.loads(line) for line in result.stdout.decode('utf-8').splitlines()]
            self.assertEqual([r['id'] for r in responses], [1, 2, 3, 4])
            self.assertEqual(responses[0]['result']['protocolVersion'], '2025-06-18')
            self.assertFalse(responses[1]['result']['isError'])
            self.assertIn('café ação', responses[1]['result']['content'][0]['text'])
            self.assertNotIn('Ã', responses[1]['result']['content'][0]['text'])
            self.assertTrue(responses[2]['result']['isError'])
            self.assertIn('não-existe', responses[2]['result']['content'][0]['text'])
            self.assertEqual(responses[3]['result'], {})


class McpRobustnessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / 'home'
        self.stderr = io.StringIO()  # tracebacks logged by the server go here instead of the test output
        patcher = mock.patch.object(sys, 'stderr', self.stderr)
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, lines):
        stdin = io.StringIO(''.join((line if isinstance(line, str) else json.dumps(line)) + '\n' for line in lines))
        stdout = io.StringIO()
        self.assertEqual(serve_stdio(stdin, stdout, home=self.home), 0)
        return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]

    def test_bad_arguments_return_tool_errors_and_server_keeps_answering(self):
        bad = [
            ('workbench_search', {'query': 'x', 'limit': None}),
            ('workbench_search', {'query': 'x', 'limit': 1e309}),
            ('workbench_search', {'query': 'x', 'limit': True}),
            ('workbench_search', {'query': 'x', 'limit': 51}),
            ('workbench_search', {'query': 'x', 'limit': 2.5}),
            ('workbench_search', {'query': 123}),
            ('workbench_search', {}),
            ('workbench_search', {'query': 'x', 'source': 'bogus'}),
            ('workbench_map', {'project': 123}),
            ('workbench_recommend', {'areas': 'security'}),
            ('workbench_recommend', {'areas': [1]}),
            ('workbench_references', {'areas': 'security'}),
            ('workbench_resume_preview', {'max_tokens': 5}),
            ('workbench_map', ['not', 'an', 'object']),
        ]
        lines = [call(name, args, req_id=index) for index, (name, args) in enumerate(bad, start=10)]
        lines.append({'jsonrpc': '2.0', 'id': 99, 'method': 'ping'})
        responses = self.serve(lines)
        self.assertEqual(len(responses), len(bad) + 1)
        for response in responses[:-1]:
            self.assertTrue(response['result']['isError'], response)
        self.assertEqual(responses[-1], {'jsonrpc': '2.0', 'id': 99, 'result': {}})

    def test_unexpected_exceptions_do_not_kill_the_server(self):

        with mock.patch('forge_workbench.project_map.map_project', side_effect=TypeError('boom')):
            responses = self.serve([call('workbench_map', {}, req_id=1), {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}])
        self.assertTrue(responses[0]['result']['isError'])
        self.assertIn('TypeError', responses[0]['result']['content'][0]['text'])
        self.assertEqual(responses[1]['result'], {})

    def test_internal_error_in_dispatch_returns_32603(self):

        with mock.patch('forge_workbench.mcp_server.handle_request', side_effect=RuntimeError('x')):
            responses = self.serve([{'jsonrpc': '2.0', 'id': 5, 'method': 'ping'}, {'jsonrpc': '2.0', 'method': 'ping'}])
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]['error']['code'], -32603)
        self.assertEqual(responses[0]['id'], 5)

    def test_keyerror_in_tool_is_not_reported_as_unknown_tool(self):

        with mock.patch('forge_workbench.project_map.map_project', side_effect=KeyError('inner')):
            reply = handle_request(call('workbench_map', {}), home=self.home)
        self.assertTrue(reply['result']['isError'])
        unknown = handle_request(call('nope', {}), home=self.home)
        self.assertEqual(unknown['error']['code'], -32602)
        self.assertIn('Unknown tool', unknown['error']['message'])

    def test_valid_arguments_are_coerced(self):
        self.assertEqual(coerce_arguments('workbench_search', {'query': 'q', 'limit': 5.0, 'extra': 1}),
                         {'query': 'q', 'limit': 5})
        self.assertEqual(coerce_arguments('workbench_recommend', {'areas': ['a', 'b']}), {'areas': ['a', 'b']})

    def test_protocol_negotiation(self):
        def negotiate(version):
            params = {} if version is None else {'protocolVersion': version}
            return handle_request({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': params})
        for version in SUPPORTED_PROTOCOL_VERSIONS:
            self.assertEqual(negotiate(version)['result']['protocolVersion'], version)
        self.assertEqual(negotiate('1999-01-01')['result']['protocolVersion'], PROTOCOL_VERSION)
        self.assertEqual(negotiate(None)['result']['protocolVersion'], PROTOCOL_VERSION)
        self.assertEqual(negotiate(7)['result']['protocolVersion'], PROTOCOL_VERSION)
        self.assertEqual(PROTOCOL_VERSION, max(SUPPORTED_PROTOCOL_VERSIONS))
        self.assertEqual(negotiate('2025-06-18')['result']['serverInfo']['version'], __version__)

    def test_client_responses_are_ignored_and_notifications_with_id_are_answered(self):
        self.assertIsNone(handle_request({'jsonrpc': '2.0', 'id': 3, 'result': {}}))
        self.assertIsNone(handle_request({'jsonrpc': '2.0', 'id': 3, 'error': {'code': -1, 'message': 'x'}}))
        self.assertIsNone(handle_request({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
        self.assertIsNone(handle_request({'jsonrpc': '2.0', 'method': 'unknown/thing'}))
        answered = handle_request({'jsonrpc': '2.0', 'id': 8, 'method': 'notifications/whatever'})
        self.assertEqual(answered['id'], 8)
        self.assertEqual(answered['error']['code'], -32601)
        self.assertEqual(handle_request({'jsonrpc': '2.0', 'id': 9})['error']['code'], -32600)
        self.assertEqual(handle_request({'jsonrpc': '2.0', 'id': [1], 'method': 'ping'})['error']['code'], -32600)

    def test_oversized_request_line_is_rejected_without_stopping_the_server(self):
        huge = '{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":"' + 'a' * MAX_REQUEST_CHARS + '"}}'
        responses = self.serve([huge, {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}])
        self.assertEqual(responses[0]['error']['code'], -32600)
        self.assertEqual(responses[1]['result'], {})

    def test_giant_integer_literal_is_a_parse_error_not_a_crash(self):
        responses = self.serve(['{"jsonrpc":"2.0","id":1,"method":"ping","params":{"n":' + '9' * 5000 + '}}',
                                {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}])
        self.assertEqual(responses[-1]['result'], {})


class CliErrorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / 'home'
        self.home.mkdir()
        self.missing = str(self.tmp / 'missing')

    def assert_user_error(self, *args):
        result = run_cli(*args, home=self.home)
        self.assertEqual(result.returncode, 2, (args, result.stdout[-300:], result.stderr))
        self.assertNotIn('Traceback', result.stderr, args)
        self.assertTrue(result.stderr.strip(), args)

    def test_ordinary_user_errors_exit_2_without_traceback(self):
        cases = [
            ['map', self.missing],
            ['audit', self.missing, '--security'],
            ['mcp', 'plan'],
            ['mcp', 'plan', '--mcp', 'bogus'],
            ['game-port', '--binary', self.missing],
            ['doctor', '--usage', '--since', 'garbage'],
            ['inspect', self.missing],
            ['spec', 'check', self.missing],
            ['cleanroom', 'init', str(self.tmp / 'room'), '--rea-tools', self.missing],
            ['handoff', 'plan', self.missing],
        ]
        for case in cases:
            with self.subTest(case=case[:2]):
                self.assert_user_error(*case)

    def test_search_with_corrupt_database_self_heals_without_traceback(self):
        (self.home / 'catalog.db').write_bytes(b'this is definitely not a sqlite database' * 50)
        for args in (('search', 'anything', '--reindex'), ('search', 'anything')):
            result = run_cli(*args, home=self.home)
            self.assertEqual(result.returncode, 0, (args, result.stdout[-300:], result.stderr))
            self.assertNotIn('Traceback', result.stderr, args)
        self.assertTrue(list(self.home.glob('catalog.db.corrupt-*')))

    def test_unexpected_errors_hint_at_debug_variable(self):

        from forge_workbench import cli
        stderr = io.StringIO()
        with mock.patch.object(cli, '_main', side_effect=ZeroDivisionError('bug')), \
                mock.patch.object(sys, 'stderr', stderr), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('FORGE_WORKBENCH_DEBUG', None)
            code = cli.main(['profiles'])
        self.assertEqual(code, 3)
        self.assertIn('FORGE_WORKBENCH_DEBUG=1', stderr.getvalue())
        self.assertNotIn('Traceback', stderr.getvalue())
        with mock.patch.object(cli, '_main', side_effect=ZeroDivisionError('bug')), \
                mock.patch.dict(os.environ, {'FORGE_WORKBENCH_DEBUG': '1'}):
            with self.assertRaises(ZeroDivisionError):
                cli.main(['profiles'])
        with mock.patch.object(cli, '_main', side_effect=KeyboardInterrupt()), mock.patch.object(sys, 'stderr', io.StringIO()):
            self.assertEqual(cli.main(['profiles']), 130)

    def test_audit_strict_keeps_exit_1_for_findings(self):
        project = self.tmp / 'proj'
        project.mkdir()
        (project / 'README.md').write_text('# x\n', encoding='utf-8')
        result = run_cli('audit', str(project), '--security', '--strict', home=self.home)
        self.assertIn(result.returncode, (0, 1))
        self.assertNotIn('Traceback', result.stderr)

    def test_version_flag_and_doctor_diagnostics(self):
        result = run_cli('--version', home=self.home)
        self.assertEqual(result.returncode, 0)
        self.assertIn(__version__, result.stdout)
        doctor = run_cli('doctor', '--project', str(self.tmp), home=self.home)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertIn('Forge Workbench version: ' + __version__, doctor.stdout)
        self.assertIn(str((ROOT / 'src' / 'forge_workbench').resolve()), doctor.stdout)


class UsageEncodingTests(unittest.TestCase):
    def test_every_non_alphanumeric_character_becomes_dash(self):
        self.assertEqual(encode_project('C:\\projetos\\X'), 'C--projetos-X')
        self.assertEqual(encode_project('C:\\Users\\Mateus\\my project_v1.2'), 'C--Users-Mateus-my-project-v1-2')
        self.assertEqual(encode_project('/home/u/.config/app'), '-home-u--config-app')

    def test_relative_project_is_resolved(self):
        self.assertEqual(encode_project('.'), encode_project(Path.cwd()))
        self.assertEqual(encode_project(Path('.')), encode_project(str(Path.cwd())))

    def test_usage_report_matches_relative_dot_and_case_insensitively_on_windows(self):
        line = json.dumps({'timestamp': '2026-01-01T00:00:00Z',
                           'message': {'model': 'm', 'usage': {'input_tokens': 3}}})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / encode_project(Path.cwd())
            folder.mkdir()
            (folder / 's.jsonl').write_text(line + '\n', encoding='utf-8')
            self.assertEqual(usage_report(root, project='.')['totals']['input_tokens'], 3)
            self.assertEqual(usage_report(root, project=folder.name)['totals']['input_tokens'], 3)
            self.assertEqual(usage_report(root, project='C--no-such-project')['sessions'], 0)
            if os.name == 'nt':
                swapped = folder.name.swapcase()
                self.assertEqual(usage_report(root, project=swapped)['totals']['input_tokens'], 3)


class ProjectMapTests(unittest.TestCase):
    def test_bom_files_nul_bytes_and_deep_nesting_do_not_break_the_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'bom.py').write_bytes(b'\xef\xbb\xbfdef from_bom():\n    return 1\n')
            (root / 'nul.py').write_bytes(b'x = 1\x00\n')
            (root / 'deep.py').write_text('x = ' + '(' * 400 + '1' + ')' * 400 + '\n', encoding='utf-8')
            (root / 'broken.py').write_text('def (:\n', encoding='utf-8')
            mapping = map_project(root)
            by_path = {m['path']: m for m in mapping['modules']}
            self.assertEqual(by_path['bom.py']['functions'], ['from_bom'])
            self.assertNotIn('nul.py', by_path)
            self.assertNotIn('broken.py', by_path)
            self.assertEqual(mapping['files_scanned'], 4)

    def test_internal_edges_cover_relative_and_absolute_package_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / 'src' / 'pkg'
            package.mkdir(parents=True)
            (package / '__init__.py').write_text('', encoding='utf-8')
            (package / 'core.py').write_text('VALUE = 1\n', encoding='utf-8')
            (package / 'helpers.py').write_text('VALUE = 2\n', encoding='utf-8')
            (package / 'app.py').write_text(
                'from . import helpers\nfrom .core import VALUE\nimport pkg.core\nfrom pkg import helpers as h\n',
                encoding='utf-8')
            edges = {(e['from'], e['to']) for e in map_project(root)['edges']}
            self.assertIn(('src/pkg/app.py', 'src/pkg/helpers.py'), edges)
            self.assertIn(('src/pkg/app.py', 'src/pkg/core.py'), edges)
            self.assertIn(('src/pkg/app.py', 'src/pkg/__init__.py'), edges)


if __name__ == '__main__':
    unittest.main()
