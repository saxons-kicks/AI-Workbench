"""Audit regression tests: release tag gate, MCP registry hygiene, workflow pins, packaging consistency."""
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from forge_workbench.mcp_plan import mcp_plan  # noqa: E402
from forge_workbench.references import reference_catalog  # noqa: E402
from forge_workbench.workbench import registry  # noqa: E402

RELEASE_TAG_SCRIPT = ROOT / 'scripts' / 'check_release_tag.py'
WORKFLOWS = ROOT / '.github' / 'workflows'
PINNED_ACTION = re.compile(r'^[\w.-]+/[\w./-]+@[0-9a-f]{40}$')
EXACT_NPX_PACKAGE = re.compile(r'^(?:@[^/@\s]+/)?[^/@\s]+@\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?$')


def load_release_tag_module():
    return runpy.run_path(str(RELEASE_TAG_SCRIPT))


def npx_problems(server):
    """Return the reasons a stdio server entry is not a pinned, non-interactive npx launch."""
    problems = []
    if server.get('command') != 'npx':
        return problems
    args = server.get('args', [])
    if '-y' not in args:
        problems.append('npx without -y')
    if any(arg.endswith('@latest') or '@latest' in arg for arg in args):
        problems.append('@latest')
    package = next((arg for arg in args if not arg.startswith('-')), None)
    if package is None or not EXACT_NPX_PACKAGE.match(package):
        problems.append(f'unversioned package {package}')
    return problems


def global_install_mentions(value):
    text = json.dumps(value)
    return re.findall(r'npm\s+(?:install|i)\s+(?:-g|--global)\b|npm\s+(?:-g|--global)\s+(?:install|i)\b', text)


class ReleaseTagGateTests(unittest.TestCase):
    def setUp(self):
        self.module = load_release_tag_module()

    def test_stable_matching_tag_passes(self):
        self.module['check_tag']('v1.2.3', '1.2.3')

    def test_prerelease_mismatch_and_malformed_tags_are_refused(self):
        cases = [('v0.4.0rc2', '0.4.0rc2'), ('v1.2.4', '1.2.3'), ('1.2.3', '1.2.3'), ('v1.2', '1.2'),
                 ('v1.2.3-beta', '1.2.3-beta'), ('v1.2.3\n', '1.2.3'), ('', '1.2.3'), (None, '1.2.3')]
        for tag, version in cases:
            with self.subTest(tag=tag, version=version), self.assertRaisesRegex(ValueError, 'Refusing release'):
                self.module['check_tag'](tag, version)

    def test_main_reads_pyproject_and_returns_status(self):
        with tempfile.TemporaryDirectory() as directory:
            pyproject = Path(directory) / 'pyproject.toml'
            pyproject.write_text('[build-system]\nrequires = []\n\n[project]\nname = "x"\nversion = "2.0.1"\n',
                                 encoding='utf-8')
            main = self.module['main']
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main(['v2.0.1', '--pyproject', str(pyproject)]), 0)
                self.assertEqual(main(['v2.0.2', '--pyproject', str(pyproject)]), 1)
                self.assertEqual(main(['v2.0.1', '--pyproject', str(Path(directory) / 'missing.toml')]), 1)

    def test_python_310_fallback_reads_only_the_project_version(self):
        with tempfile.TemporaryDirectory() as directory:
            pyproject = Path(directory) / 'pyproject.toml'
            pyproject.write_text('[tool.other]\nversion = "9.9.9"\n\n[project]\nname = "x"\nversion = "3.4.5"  # c\n',
                                 encoding='utf-8')
            with patch.dict(sys.modules, {'tomllib': None}):
                self.assertEqual(self.module['read_version'](pyproject), '3.4.5')
            self.assertEqual(self.module['read_version'](pyproject), '3.4.5')

    def test_repository_version_is_only_releasable_as_its_own_tag(self):
        version = self.module['read_version'](ROOT / 'pyproject.toml')
        with self.assertRaises(ValueError):
            self.module['check_tag'](f'v{version}.1', version)
        stable = re.fullmatch(r'\d+\.\d+\.\d+', version) is not None
        if stable:
            self.module['check_tag'](f'v{version}', version)
        else:
            with self.assertRaises(ValueError):
                self.module['check_tag'](f'v{version}', version)


class McpRegistryTests(unittest.TestCase):
    def test_validator_helpers_reject_bad_launches(self):
        self.assertTrue(npx_problems({'command': 'npx', 'args': ['@scope/pkg@latest']}))
        self.assertIn('@latest', npx_problems({'command': 'npx', 'args': ['-y', 'pkg@latest']}))
        self.assertTrue(npx_problems({'command': 'npx', 'args': ['-y', '@scope/pkg']}))
        self.assertTrue(npx_problems({'command': 'npx', 'args': ['pkg@1.2.3']}))
        self.assertEqual(npx_problems({'command': 'npx', 'args': ['-y', '@scope/pkg@1.2.3', 'serve']}), [])
        self.assertEqual(npx_problems({'command': 'npx', 'args': ['-y', 'pkg@1.2.3-rc.1']}), [])
        self.assertTrue(global_install_mentions({'setup_note': 'run `npm install -g pkg` first'}))
        self.assertTrue(global_install_mentions({'setup_note': 'npm i --global pkg'}))
        self.assertFalse(global_install_mentions({'setup_note': 'use npx -y pkg@1.2.3'}))

    def test_npx_servers_are_pinned_and_non_interactive(self):
        servers = {name: entry['server'] for name, entry in registry()['mcps'].items() if 'server' in entry}
        self.assertTrue(any(server.get('command') == 'npx' for server in servers.values()))
        for name, server in servers.items():
            with self.subTest(mcp=name):
                self.assertEqual(npx_problems(server), [])
                self.assertFalse(any('@latest' in str(arg) for arg in server.get('args', [])))

    def test_catalog_never_recommends_global_installs(self):
        for name, entry in registry()['mcps'].items():
            with self.subTest(mcp=name):
                self.assertEqual(global_install_mentions(entry), [])

    def test_every_entry_has_known_risk_labels(self):
        labels = set(reference_catalog()['risk_labels'])
        for name, entry in registry()['mcps'].items():
            with self.subTest(mcp=name):
                self.assertIsInstance(entry.get('risk'), list)
                self.assertEqual(len(entry['risk']), len(set(entry['risk'])))
                self.assertTrue(all(isinstance(label, str) for label in entry['risk']))
                self.assertLessEqual(set(entry['risk']), labels)

    def test_risky_entries_are_labelled(self):
        mcps = registry()['mcps']
        for name in ('x64dbg-mcp', 'mcp-reverse', 'rea', 'ghidra-mcp'):
            with self.subTest(mcp=name):
                self.assertIn('authorized-only', mcps[name]['risk'])
        self.assertIn('licensing-check', mcps['serena']['risk'])

    def test_plan_shows_risk_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            result = mcp_plan(directory, mcps=['serena', 'x64dbg-mcp', 'codegraph'], windows=False)
        self.assertEqual(result['risks']['serena'], ['licensing-check'])
        self.assertEqual(result['risks']['x64dbg-mcp'], ['authorized-only', 'experimental'])
        self.assertNotIn('codegraph', result['risks'])
        self.assertTrue(any(note.startswith('Risk (serena): licensing-check') for note in result['notes']))
        snippet = json.loads(result['snippet'])['mcpServers']
        self.assertEqual(snippet['codegraph']['command'], 'npx')
        self.assertIn('-y', snippet['codegraph']['args'])

    def test_readme_lists_every_catalog_entry_with_a_launch_note(self):
        readme = (ROOT / 'capabilities/mcp/README.md').read_text(encoding='utf-8')
        for name in ('codegraph', 'serena'):
            self.assertIn(f'`{name}`', readme)


@unittest.skipUnless(WORKFLOWS.is_dir(), 'workflow files are not part of the source distribution')
class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import yaml
        cls.workflows = {path.name: yaml.safe_load(path.read_text(encoding='utf-8'))
                         for path in sorted(WORKFLOWS.glob('*.yml'))}

    def steps(self, workflow):
        for job_name, job in self.workflows[workflow]['jobs'].items():
            for step in job.get('steps', []):
                yield job_name, step

    def test_third_party_actions_are_pinned_to_commit_shas(self):
        pinned = 0
        for workflow in self.workflows:
            text = (WORKFLOWS / workflow).read_text(encoding='utf-8')
            for job_name, step in self.steps(workflow):
                action = step.get('uses')
                if action and not action.startswith('./'):
                    with self.subTest(workflow=workflow, job=job_name, action=action):
                        self.assertRegex(action, PINNED_ACTION)
                        self.assertRegex(text, re.escape(action) + r'\s+# v\d')
                        pinned += 1
        self.assertGreater(pinned, 0)

    def test_checkouts_do_not_persist_credentials(self):
        for workflow in self.workflows:
            for job_name, step in self.steps(workflow):
                if step.get('uses', '').startswith('actions/checkout@'):
                    with self.subTest(workflow=workflow, job=job_name):
                        self.assertIs(step['with']['persist-credentials'], False)

    def test_release_separates_verification_from_publication(self):
        jobs = self.workflows['release.yml']['jobs']
        self.assertEqual(self.workflows['release.yml']['permissions'], {})
        self.assertEqual(jobs['verify']['permissions'], {'contents': 'read'})
        release = jobs['release']
        self.assertEqual(release['needs'], 'verify')
        self.assertEqual(release['environment'], 'release')
        self.assertEqual(release['permissions'],
                         {'contents': 'write', 'id-token': 'write', 'attestations': 'write'})
        commands = '\n'.join(step.get('run', '') for step in release['steps'])
        self.assertIn('git merge-base --is-ancestor "$GITHUB_SHA" origin/main', commands)
        self.assertRegex(commands, r'gh release create "\$TAG" --verify-tag --generate-notes .*dist/\*')
        uses = ' '.join(step.get('uses', '') for step in release['steps'])
        self.assertIn('actions/attest-build-provenance@', uses)
        verify_runs = '\n'.join(step.get('run', '') for step in jobs['verify']['steps'])
        self.assertNotIn('gh release', verify_runs)
        self.assertIn('scripts/check_release_tag.py', verify_runs)

    def test_ci_avoids_duplicate_runs_and_has_limits(self):
        ci = self.workflows['ci.yml']
        triggers = ci.get('on', ci.get(True))
        self.assertEqual(triggers['push']['branches'], ['main'])
        self.assertIn('pull_request', triggers)
        self.assertTrue(ci['concurrency']['cancel-in-progress'])
        self.assertLessEqual(ci['jobs']['test']['timeout-minutes'], 20)
        self.assertTrue(any('ruff check' in step.get('run', '') for _, step in self.steps('ci.yml')))

    def test_dependabot_updates_actions_weekly(self):
        import yaml
        config = yaml.safe_load((ROOT / '.github/dependabot.yml').read_text(encoding='utf-8'))
        update = config['updates'][0]
        self.assertEqual(update['package-ecosystem'], 'github-actions')
        self.assertEqual(update['schedule']['interval'], 'weekly')


class PackagingConsistencyTests(unittest.TestCase):
    def test_changelog_mentions_the_package_version(self):
        version = load_release_tag_module()['read_version'](ROOT / 'pyproject.toml')
        changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.assertIn(version, changelog)
        self.assertNotEqual(version, '0.4.0rc1', 'rc1 was already used by the pre-rebrand ai-workbench candidate')

    def test_taxonomy_copies_are_byte_identical(self):
        self.assertEqual((ROOT / 'config/taxonomy.json').read_bytes(),
                         (ROOT / 'src/forge_workbench/taxonomy.json').read_bytes())

    def test_source_distribution_carries_files_read_by_tests(self):
        manifest = (ROOT / 'MANIFEST.in').read_text(encoding='utf-8')
        verifier = (ROOT / 'scripts/Verify-Package.py').read_text(encoding='utf-8')
        for relative in ('docs/REFERENCES.md', 'CHANGELOG.md', 'scripts/check_release_tag.py', 'tests/_gitenv.py'):
            with self.subTest(file=relative):
                self.assertIn(f'include {relative}', manifest)
                self.assertIn(relative, verifier)
                self.assertTrue((ROOT / relative).is_file())

    def test_package_metadata_is_complete_without_personal_data(self):
        text = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        for field in ('readme = ', 'authors = ', '[project.urls]', 'classifiers = ['):
            self.assertIn(field, text)
        authors = next(line for line in text.splitlines() if line.startswith('authors'))
        self.assertNotIn('@', authors)
        self.assertNotIn('email', authors)

    def test_security_policy_names_private_vulnerability_reporting(self):
        self.assertIn('private vulnerability reporting', (ROOT / 'SECURITY.md').read_text(encoding='utf-8'))


class AiwhAliasTests(unittest.TestCase):
    def environment(self):
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
        environment['PYTHONPATH'] = str(ROOT / 'src')
        return environment

    def test_alias_modules_are_the_canonical_module_objects(self):
        import aiwh
        import aiwh.cli
        import forge_workbench.cli
        import forge_workbench.workbench
        from aiwh import workbench
        self.assertIs(aiwh.cli, forge_workbench.cli)
        self.assertIs(workbench, forge_workbench.workbench)
        self.assertEqual(forge_workbench.cli.__spec__.name, 'forge_workbench.cli')
        self.assertEqual(forge_workbench.cli.__name__, 'forge_workbench.cli')
        self.assertEqual(aiwh.__version__, forge_workbench.__version__)
        with self.assertRaises(ModuleNotFoundError):
            import aiwh.no_such_module  # noqa: F401

    def test_clean_interpreter_loads_each_module_once(self):
        code = ('import sys, aiwh.cli, forge_workbench.cli\n'
                'assert aiwh.cli is forge_workbench.cli\n'
                'assert sys.modules["aiwh.cli"] is sys.modules["forge_workbench.cli"]\n'
                'assert aiwh.cli.main is forge_workbench.cli.main\n')
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                                env=self.environment(), cwd=ROOT, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_module_entry_point_still_works(self):
        result = subprocess.run([sys.executable, '-m', 'aiwh', '--help'], capture_output=True, text=True,
                                env=self.environment(), cwd=ROOT, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('usage:', result.stdout)


class StandaloneTestModuleTests(unittest.TestCase):
    """Every test module must import from the checkout when run alone (``python -m unittest tests.test_x``)."""

    def test_modules_add_source_and_helper_directories_before_importing_them(self):
        project_import = re.compile(r'^(?:from|import)\s+(?:forge_workbench|aiwh)\b', re.MULTILINE)
        helper_import = re.compile(r'^(?:from|import)\s+_gitenv\b', re.MULTILINE)
        source_insert = re.compile(r"sys\.path\.insert\(0, str\([^\n]*'src'\)\)")
        tests_insert = re.compile(r'sys\.path\.insert\(0, str\(Path\(__file__\)\.resolve\(\)\.parent\)\)')
        for path in sorted((ROOT / 'tests').glob('test_*.py')):
            text = path.read_text(encoding='utf-8')
            with self.subTest(module=path.name):
                for needs, imports, insert in (('project', project_import, source_insert),
                                               ('helper', helper_import, tests_insert)):
                    first = imports.search(text)
                    if first is None:
                        continue
                    inserted = insert.search(text)
                    self.assertIsNotNone(inserted, f'{path.name} imports the {needs} without extending sys.path')
                    self.assertLess(inserted.start(), first.start(), f'{path.name}: sys.path insert comes too late')


if __name__ == '__main__':
    unittest.main()
