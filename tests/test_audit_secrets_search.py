import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from forge_workbench import doc_index, security_audit as audit_mod, semantic  # noqa: E402
from forge_workbench.cleanroom import spec_check  # noqa: E402
from forge_workbench.core import merged_index, save_catalog  # noqa: E402
from forge_workbench.secret_scan import redact_text, scan_text  # noqa: E402
from forge_workbench.security_audit import security_audit  # noqa: E402
from forge_workbench.semantic import build_index, search_index  # noqa: E402
from forge_workbench.validate import _split_windows, redact_secrets, run_validation  # noqa: E402

SECRET_POSITIVES = {
    'env-github-token': ('GITHUB_TOKEN=abcd1234efgh', 'abcd1234efgh'),
    'env-openai-key': ('OPENAI_API_KEY=proj1234abcd5678', 'proj1234abcd5678'),
    'json-api-key': ('{"api_key": "abcd1234efgh"}', 'abcd1234efgh'),
    'yaml-db-password': ('DB_PASSWORD: hunter22', 'hunter22'),
    'basic-auth-header': ('Authorization: Basic dXNlcjpwYXNzd29yZA==', 'dXNlcjpwYXNzd29yZA=='),
    'bearer-header': ('Authorization: Bearer secret12345678', 'secret12345678'),
    'slack-token': ('posted with xoxb-1234567890-abcdefghij', 'xoxb-1234567890-abcdefghij'),
    'github-pat': ('ghp_1234567890abcdef12345', 'ghp_1234567890abcdef12345'),
    'openai-sk': ('key sk-abc123def456ghi789', 'sk-abc123def456ghi789'),
    'aws-key': ('AKIAABCDEFGHIJKLMNOP', 'AKIAABCDEFGHIJKLMNOP'),
    'google-key': ('AIzaSyA1234567890abcdefghijklmnop', 'AIzaSyA1234567890abcdefghijklmnop'),
    'pem-block': ('-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA1234\nabcdEFGH==\n'
                  '-----END RSA PRIVATE KEY-----', 'MIIEowIBAAKCAQEA1234'),
    'pem-header-only': ('-----BEGIN OPENSSH PRIVATE KEY-----', 'BEGIN OPENSSH PRIVATE KEY'),
    'camel-case': ('apiKey: "Zx9Kq2Lm8Np4"', 'Zx9Kq2Lm8Np4'),
}

SECRET_NEGATIVES = (
    'token_count = 5',
    'max_tokens: 4096',
    'password: ${{ secrets.DB_PASSWORD }}',
    'api_key: <your-key>',
    'token: xxx',
    'password=changeme',
    'API_KEY=your_api_key_here',
    'def login(token: str, password: str):',
    'password = os.environ["PW"]',
    'token = get_token()',
    'secret: true',
    'Bearer authentication is used for the API.',
    'Uses sk-learn-compatible-models for ranking.',
    'Authorization: Bearer <token>',
    'The basic idea is simple.',
)


class SecretScanTests(unittest.TestCase):
    def test_positive_table(self):
        for name, (text, secret) in SECRET_POSITIVES.items():
            with self.subTest(name=name):
                self.assertTrue(scan_text(text), text)
                redacted = redact_text(text)
                self.assertNotIn(secret, redacted)
                self.assertIn('[REDACTED]', redacted)

    def test_negative_table(self):
        for text in SECRET_NEGATIVES:
            with self.subTest(text=text):
                self.assertEqual(scan_text(text), [])
                self.assertEqual(redact_text(text), text)

    def test_redaction_keeps_key_names_and_counts_overlaps_once(self):
        cleaned = redact_secrets('Authorization: Bearer secret12345678\nGITHUB_TOKEN=abcd1234efgh\n')
        self.assertEqual(cleaned.count('[REDACTED]'), 2)
        self.assertIn('GITHUB_TOKEN=[REDACTED]', cleaned)

    def test_mcp_json_env_secrets_are_flagged_by_audit(self):
        with tempfile.TemporaryDirectory() as d:
            project = Path(d)
            (project / '.mcp.json').write_text(json.dumps({'mcpServers': {'demo': {
                'command': 'demo-server',
                'env': {'API_KEY': 'abcd1234efgh5678', 'SLACK_TOKEN': 'xoxb-123456789012-abcdefghij'},
            }}}, indent=2), encoding='utf-8')
            result = security_audit(project)
            self.assertFalse(result['ok'])
            findings = [f for f in result['findings'] if f['rule'] == 'secret-exposure']
            self.assertEqual([f['path'] for f in findings], ['.mcp.json'])
            self.assertNotIn('abcd1234efgh5678', json.dumps(result))

    def test_audit_ignores_placeholders(self):
        with tempfile.TemporaryDirectory() as d:
            project = Path(d)
            (project / '.mcp.json').write_text(json.dumps({'mcpServers': {'demo': {
                'command': 'demo', 'env': {'API_KEY': '${API_KEY}', 'TOKEN': '<your-token>'}}}}), encoding='utf-8')
            self.assertTrue(security_audit(project)['ok'])

    def test_audit_collection_is_bounded_and_skips_vendor_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            project = Path(d)
            skills = project / '.agents' / 'skills'
            vendor = skills / 'x' / 'node_modules'
            vendor.mkdir(parents=True)
            (vendor / 'leak.md').write_text('GITHUB_TOKEN=abcd1234efgh\n', encoding='utf-8')
            for i in range(30):
                (skills / f'f{i:02}.md').write_text('ok\n', encoding='utf-8')
            with mock.patch.object(audit_mod, 'MAX_AUDIT_FILES', 10):
                result = security_audit(project)
            self.assertLessEqual(result['files_checked'], 10)
            self.assertTrue(result['truncated'])
            full = security_audit(project)
            self.assertTrue(full['ok'], full['findings'])
            self.assertFalse(full['truncated'])


def _seed_catalog(home):
    save_catalog(merged_index([], [
        {'url': f'https://github.com/example/alpha-{i}', 'title': f'alpha tool {i}',
         'description': 'alpha beta search fixture', 'source': 'github:starred'}
        for i in range(20)
    ]), home=home)


class SearchIndexTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / 'home'
        self.home.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_limit_must_be_positive(self):
        for bad in (0, -1, -5):
            with self.subTest(limit=bad), self.assertRaises(ValueError):
                search_index('alpha', home=self.home, source='catalog', limit=bad)

    def test_concurrent_full_rebuild_and_search(self):
        _seed_catalog(self.home)
        build_index(self.home, source='all', use_vectors=False)
        errors = []
        stop = threading.Event()

        def writer():
            try:
                for _ in range(4):
                    build_index(self.home, source='all', use_vectors=False)
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(f'writer: {exc!r}')
            finally:
                stop.set()

        def reader():
            try:
                while not stop.is_set():
                    res = search_index('alpha', home=self.home, source='catalog', limit=5)
                    if not res['results']:
                        errors.append('reader: empty results')
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(f'reader: {exc!r}')

        threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])

    def test_corrupt_db_self_heals(self):
        _seed_catalog(self.home)
        db = self.home / 'catalog.db'
        db.write_bytes(b'this is definitely not a sqlite database' * 100)
        res = search_index('alpha', home=self.home, source='catalog', limit=5, reindex=True)
        self.assertTrue(res['results'])
        self.assertTrue(list(self.home.glob('catalog.db.corrupt-*')))
        db.write_bytes(b'garbage again' * 200)
        res = search_index('alpha', home=self.home, source='catalog', limit=5)
        self.assertTrue(res['results'])
        self.assertTrue(res['reindexed'])

    def test_docs_edit_triggers_reindex_with_vendor_dirs(self):
        root = Path(self._tmp.name) / 'docs'
        (root / '.git' / 'objects').mkdir(parents=True)
        (root / 'node_modules' / 'pkg').mkdir(parents=True)
        for i in range(250):
            (root / '.git' / 'objects' / f'o{i}.txt').write_text('x', encoding='utf-8')
        (root / 'node_modules' / 'pkg' / 'README.md').write_text('vendored', encoding='utf-8')
        note = root / 'zz-notes.md'
        note.write_text('narwhal facts', encoding='utf-8')
        doc_index.add_doc_roots([root], home=self.home)

        self.assertTrue(search_index('narwhal', home=self.home, source='docs')['results'])
        fp = semantic._source_fingerprint('docs', self.home)
        (root / 'node_modules' / 'pkg' / 'README.md').write_text('vendored changed', encoding='utf-8')
        self.assertEqual(semantic._source_fingerprint('docs', self.home), fp)

        st = note.stat()
        note.write_text('narwhal facts plus axolotl', encoding='utf-8')
        os.utime(note, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        res = search_index('axolotl', home=self.home, source='docs')
        self.assertTrue(res['reindexed'])
        self.assertTrue(res['results'])

    def test_hybrid_sql_without_full_outer_join_and_source_prefilter(self):
        _seed_catalog(self.home)
        build_index(self.home, source='all', use_vectors=False)
        conn = sqlite3.connect(str(self.home / 'catalog.db'))
        try:
            conn.create_function('match', 2, lambda *_: 1)
            conn.execute('CREATE TABLE docs_vec(rowid INTEGER PRIMARY KEY, embedding BLOB, distance REAL, k INTEGER)')
            fetch = 20
            ids = [r[0] for r in conn.execute('SELECT id FROM docs ORDER BY id')]
            cat_ids = {r[0] for r in conn.execute("SELECT id FROM docs WHERE source = 'catalog'")}
            for n, doc_id in enumerate(ids):
                conn.execute('INSERT INTO docs_vec VALUES (?, x\'00\', ?, ?)',
                             (doc_id, float(n), semantic._knn_k('catalog', fetch)))
            rows = semantic._hybrid_rows(conn, semantic._fts_query('alpha', operator='OR'), b'\0',
                                         source='catalog', fetch_limit=fetch)
            self.assertTrue(rows)
            self.assertEqual({r[1] for r in rows}, {'catalog'})
            keys = {r[0] for r in rows}
            id_by_key = dict(conn.execute('SELECT doc_key, id FROM docs'))
            self.assertTrue({id_by_key[k] for k in keys} <= cat_ids)
            scores = [r[5] for r in rows]
            self.assertEqual(scores, sorted(scores, reverse=True))
        finally:
            conn.close()


def _git(project, *args):
    subprocess.run(['git', '-C', str(project), *args], check=True, capture_output=True)


def _repo(directory):
    project = Path(directory) / 'proj'
    project.mkdir()
    (project / 'AGENTS.md').write_text('Run tests.\n', encoding='utf-8')
    _git(project, 'init', '-q', str(project))
    _git(project, 'config', 'user.email', 'test@example.org')
    _git(project, 'config', 'user.name', 'Test Runner')
    _git(project, 'add', '.')
    _git(project, 'commit', '-qm', 'Baseline')
    return project


def _pid_alive(pid):
    if os.name == 'nt':
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class ValidateProcessTests(unittest.TestCase):
    def test_timeout_kills_grandchildren(self):
        with tempfile.TemporaryDirectory() as d:
            project = _repo(d)
            pid_file = Path(d) / 'grandchild.pid'
            child = ('import subprocess, sys; subprocess.run([sys.executable, "-c", '
                     '"import os, sys, time; open(sys.argv[1], \'w\').write(str(os.getpid())); time.sleep(20)", '
                     f'{str(pid_file)!r}])')
            started = time.monotonic()
            res = run_validation(project, command=[sys.executable, '-c', child], timeout=2, approve=True)
            elapsed = time.monotonic() - started
            self.assertEqual(res['status'], 'timed_out')
            self.assertLess(elapsed, 2 + 3, f'took {elapsed:.1f}s')
            if pid_file.is_file():
                pid = int(pid_file.read_text(encoding='utf-8'))
                deadline = time.monotonic() + 5
                while _pid_alive(pid) and time.monotonic() < deadline:
                    time.sleep(0.2)
                self.assertFalse(_pid_alive(pid), 'grandchild survived the timeout')

    @unittest.skipUnless(os.name == 'nt', 'Windows .cmd launcher resolution')
    def test_cmd_launcher_on_path(self):
        with tempfile.TemporaryDirectory() as d:
            project = _repo(d)
            bindir = Path(d) / 'bin'
            bindir.mkdir()
            (bindir / 'fwlaunch.cmd').write_text('@echo off\r\necho launched %*\r\n', encoding='utf-8')
            env_path = str(bindir) + os.pathsep + os.environ.get('PATH', '')
            with mock.patch.dict(os.environ, {'PATH': env_path}):
                res = run_validation(project, command='fwlaunch "a b" \'x&y\'', timeout=30, approve=True)
            self.assertEqual(res['status'], 'passed', res['output'])
            self.assertIn('launched \"a b\" \"x&y\"', res['output'])

    def test_windows_splitter_accepts_both_quote_styles(self):
        cases = {
            '"C:\\Program Files\\Python312\\python.exe" -c "print(\'ok\')"':
                ['C:\\Program Files\\Python312\\python.exe', '-c', "print('ok')"],
            "python -c 'print(\"ok\")' tail": ['python', '-c', 'print("ok")', 'tail'],
            'C:\\Py\\python.exe -c "print(\\"hi\\")"': ['C:\\Py\\python.exe', '-c', 'print("hi")'],
            "npm run 'test:unit'": ['npm', 'run', 'test:unit'],
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(_split_windows(command), expected)
        with self.assertRaises(ValueError):
            _split_windows('python -c "unterminated')


class CleanroomFalsePositiveTests(unittest.TestCase):
    def check(self, line):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'SPEC.md'
            path.write_text('# Spec\n## Test cases\n## Open questions\n' + line + '\n', encoding='utf-8')
            return spec_check(path)

    def test_prose_is_not_flagged(self):
        for line in ('Test the sp, al and x1 paths before release.',
                     'Add support for x1 and sp devices.',
                     'Push al, sp and the rest to later.',
                     'Call var_add and field_bad helpers by name.',
                     'Use var_beef as the sample identifier.'):
            with self.subTest(line=line):
                result = self.check(line)
                self.assertTrue(result['ok'], result['leaks'])

    def test_real_leaks_still_flagged(self):
        for line, rule in (('stp x29, x30, [sp, #-16]!', 'assembly'),
                           ('ldr x0, [sp, #8]', 'assembly'),
                           ('xor eax, eax', 'assembly'),
                           ('See DAT_0040c0de for the table.', 'decompiler-name'),
                           ('Mirrors var_18 + sub_401000.', 'decompiler-name')):
            with self.subTest(line=line):
                rules = {leak['rule'] for leak in self.check(line)['leaks']}
                self.assertIn(rule, rules)


if __name__ == '__main__':
    unittest.main()
