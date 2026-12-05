"""Inspect local distributions and smoke-test an offline temporary installation."""
import argparse
import json
import os
import subprocess
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path, PurePosixPath


def expected_payload(source):
    files = {f'forge_workbench/{path.name}': path for path in (source / 'src/forge_workbench').glob('*.py')}
    files['forge_workbench/taxonomy.json'] = source / 'src/forge_workbench/taxonomy.json'
    for name in ('__init__.py', '__main__.py'):
        files[f'aiwh/{name}'] = source / 'src/aiwh' / name
    capabilities = source / 'capabilities'
    patterns = ('__init__.py', 'agents/*.md', 'areas/catalog.json', 'game-porting/*.json', 'mcp/catalog.json',
                'plugins/catalog.json', 'references/catalog.json', 'profiles/*.json', 'routing/*.json',
                'skills/*/*/*', 'skills/*/*/**/*')
    for pattern in patterns:
        for path in capabilities.glob(pattern):
            if path.is_file():
                files[f'forge_workbench/capabilities/{path.relative_to(capabilities).as_posix()}'] = path
    return files


def check_member(name):
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name:
        raise ValueError(f'Unsafe archive member: {name}')
    if any(part in {'.ai-workbench', '.ai-workbench-hub', '.forge-workbench',
                    '.forge-workbench-hub', '.git', '__pycache__'}
           for part in path.parts):
        raise ValueError(f'Private/generated archive member: {name}')


def inspect_distributions(wheel, sdist, source):
    expected = expected_payload(source)
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Duplicate wheel members')
        metadata_files = {'METADATA', 'WHEEL', 'RECORD', 'entry_points.txt', 'top_level.txt',
                          'LICENSE', 'licenses/LICENSE'}
        for name in names:
            check_member(name)
            parts = PurePosixPath(name).parts
            metadata = (parts[0].startswith('forge_workbench-') and parts[0].endswith('.dist-info')
                        and '/'.join(parts[1:]) in metadata_files)
            if name not in expected and not metadata:
                raise ValueError(f'Unexpected wheel payload: {name}')
        for name, path in expected.items():
            if name not in names or archive.read(name) != path.read_bytes():
                raise ValueError(f'Missing or stale wheel payload: {name}')
        taxonomy = json.loads(archive.read('forge_workbench/taxonomy.json'))
        if taxonomy != json.loads((source / 'config/taxonomy.json').read_text(encoding='utf-8')):
            raise ValueError('Packaged taxonomy differs from canonical configuration')
    if sdist:
        with tarfile.open(sdist, 'r:gz') as archive:
            members = archive.getmembers()
            names = [member.name for member in members]
            if len(names) != len(set(names)):
                raise ValueError('Duplicate sdist members')
            roots = {PurePosixPath(name).parts[0] for name in names}
            if len(roots) != 1:
                raise ValueError('Expected a single sdist root')
            root = next(iter(roots))
            allowed = {path.relative_to(source).as_posix() for path in expected.values()}
            support_files = [source / 'config/taxonomy.json', source / 'scripts/Verify-Package.py',
                             source / 'scripts/check_release_tag.py', source / 'docs/REFERENCES.md',
                             source / 'CHANGELOG.md', source / 'tests/_gitenv.py', source / 'pyproject.toml']
            allowed.update({'README.md', 'LICENSE', 'PKG-INFO', 'setup.cfg', 'MANIFEST.in'})
            allowed.update(path.relative_to(source).as_posix() for path in support_files)
            allowed.update(path.relative_to(source).as_posix() for path in (source / 'tests').glob('test_*.py'))
            allowed.update(f'src/forge_workbench.egg-info/{name}' for name in
                           ('PKG-INFO', 'SOURCES.txt', 'dependency_links.txt', 'entry_points.txt',
                            'requires.txt', 'top_level.txt'))
            for member in members:
                check_member(member.name)
                if not member.isfile() and not member.isdir():
                    raise ValueError(f'Unsupported sdist member: {member.name}')
                relative = PurePosixPath(member.name).relative_to(root).as_posix()
                if member.isfile() and relative not in allowed:
                    raise ValueError(f'Unexpected sdist payload: {relative}')
            for path in [*expected.values(), *support_files]:
                name = f'{root}/{path.relative_to(source).as_posix()}'
                member = archive.extractfile(name)
                if member is None:
                    raise ValueError(f'Missing sdist payload: {name}')
                with member:
                    if member.read() != path.read_bytes():
                        raise ValueError(f'Stale sdist payload: {name}')
    return len(expected)


def run(command, directory):
    environment = os.environ.copy()
    for name in ('PYTHONPATH', 'PYTHONHOME', 'FORGE_WORKBENCH_HOME', 'FORGE_WORKBENCH_TAXONOMY',
                 'AIWH_HOME', 'AIWH_TAXONOMY'):
        environment.pop(name, None)
    result = subprocess.run([str(part) for part in command], cwd=directory, env=environment,
                            capture_output=True, text=True, encoding='utf-8', errors='replace',
                            timeout=120)
    if result.returncode:
        raise RuntimeError(f'Command failed ({result.returncode}): {command}\n'
                           f'{result.stdout}\n{result.stderr}')
    return result.stdout


def smoke_install(wheel, expected_version, wheelhouse=None, reuse_dependencies=False):
    with tempfile.TemporaryDirectory(prefix='forge-workbench-package-') as temporary:
        directory = Path(temporary)
        runtime = directory / 'runtime'
        venv.EnvBuilder(with_pip=True, system_site_packages=reuse_dependencies).create(runtime)
        executable = runtime / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        install = [executable, '-I', '-m', 'pip', 'install', '--no-index',
                   '--disable-pip-version-check', '--ignore-installed']
        if reuse_dependencies:
            install.append('--no-deps')
        if wheelhouse:
            install.extend(['--find-links', wheelhouse])
        run([*install, wheel], directory)
        if 'Name: forge-workbench' not in run([executable, '-I', '-m', 'pip', 'show',
                                              'forge-workbench'], directory):
            raise ValueError('The installed Forge Workbench distribution was not found by pip')
        run([executable, '-I', '-m', 'pip', 'check'], directory)
        probe = ('import json, sys, forge_workbench, aiwh, yaml; from pathlib import Path; '
                 'from importlib.metadata import version, requires, distributions; '
                 'from forge_workbench.core import load_taxonomy; '
                 'assert Path(forge_workbench.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()); '
                 'assert load_taxonomy(); '
                 'assert forge_workbench.__version__ == version("forge-workbench"); '
                 'assert aiwh.__version__ == forge_workbench.__version__; '
                 'assert not any(r.lower().startswith("ai-workbench") for r in (requires("forge-workbench") or [])); '
                 'assert "ai-workbench" not in {d.metadata["Name"].lower() for d in distributions()}; '
                 'print(json.dumps({"python":sys.version.split()[0], "pyyaml":yaml.__version__, '
                 '"workbench":version("forge-workbench")}))')
        evidence = json.loads(run([executable, '-I', '-c', probe], directory))
        if evidence['workbench'] != expected_version:
            raise ValueError(f'Installed version {evidence["workbench"]} differs from pyproject.toml ({expected_version})')
        private = directory / 'private'
        cli = [executable, '-I', '-m', 'forge_workbench', '--home', private]
        for command in ('init', 'managed', 'resume', 'audit', 'profiles', 'areas', 'recommend',
                        'capabilities', 'sync', 'attach', 'report', 'favorite', 'doctor', 'global-integration'):
            run([*cli, command, '--help'], directory)
        run([*cli, 'managed', 'remove', '--help'], directory)
        for command in ('profiles', 'areas', 'capabilities', 'report'):
            run([*cli, command], directory)
        project = directory / 'project with spaces'
        options = ['init', project, '--create', '--agent', 'all', '--profile', 'frontend']
        preview = json.loads(run([*cli, *options, '--dry-run'], directory))
        if project.exists() or not preview['operations']:
            raise ValueError('Bootstrap preview changed disk or omitted operations')
        first = json.loads(run([*cli, *options], directory))
        for location in ('.agents/skills', '.claude/skills', '.openclaude/skills'):
            for skill in first['skills']:
                if not (project / location / skill / 'SKILL.md').is_file():
                    raise ValueError(f'Missing installed skill: {location}/{skill}')
        if '@AGENTS.md' not in (project / 'CLAUDE.md').read_text(encoding='utf-8').splitlines():
            raise ValueError('Claude project instructions did not import AGENTS.md')
        again = json.loads(run([*cli, *options], directory))
        if any(operation['action'] in ('create', 'update', 'copy') for operation in again['operations']):
            raise ValueError('Repeated bootstrap changed managed files')
        run([*cli, 'doctor', '--project', project], directory)
        launcher = runtime / ('Scripts/forge-workbench.exe' if os.name == 'nt' else 'bin/forge-workbench')
        run([launcher, '--help'], directory)
        legacy_launcher = runtime / ('Scripts/aiwh.exe' if os.name == 'nt' else 'bin/aiwh')
        run([legacy_launcher, '--help'], directory)
        run([launcher, '--home', private, 'doctor', '--project', project], directory)
        json.loads(run([*cli, 'audit', project], directory))
        json.loads(run([*cli, 'recommend', project, '--area', 'frontend', '--json'], directory))
        run([*cli, 'resume', project, '--dry-run'], directory)
        if (project / '.ai-workbench/CONTEXT.md').exists():
            raise ValueError('Resume preview wrote a handoff')
        run([*cli, 'resume', project], directory)
        if not (project / '.ai-workbench/CONTEXT.md').is_file():
            raise ValueError('Resume did not write a handoff')
        stars = directory / 'stars.json'
        stars.write_text(json.dumps([
            {'html_url': 'https://github.com/example/alpha', 'full_name': 'Alpha Playwright'},
            {'html_url': 'https://github.com/example/zeta', 'full_name': 'Zeta Playwright'},
        ]), encoding='utf-8')
        run([launcher, '--home', private, 'sync', '--stars-json', stars], directory)
        run([launcher, '--home', private, 'favorite', 'add', 'resource',
             'https://github.com/example/alpha'], directory)
        favorites = json.loads(run([launcher, '--home', private, 'favorite', 'list', '--json'], directory))
        if len(favorites) != 1 or favorites[0]['key'] != 'https://github.com/example/alpha':
            raise ValueError('Installed favorite command did not persist its resource')
        run([launcher, '--home', private, 'report', '--html'], directory)
        if '"favorite": true' not in (private / 'catalog.html').read_text(encoding='utf-8'):
            raise ValueError('Installed HTML report omitted the favorite indicator')
        task_command = [launcher, '--home', private, 'recommend', project, '--goal',
                        'Investigate Playwright screenshot differences', '--json']
        baseline = json.loads(run([*task_command, '--no-feedback'], directory))['task_resources']
        if [item['title'] for item in baseline] != ['Alpha Playwright', 'Zeta Playwright']:
            raise ValueError('Recommendation baseline did not match the saved resources')
        run([launcher, '--home', private, 'handoff', 'feedback', project, '--id', baseline[1]['id'],
             '--selection', 'selected', '--usefulness', 'useful', '--goal', 'Compare Playwright screenshots',
             '--rationale', 'Helped compare screenshot differences'], directory)
        state_file = project / '.ai-workbench/state.json'
        catalog_file = private / 'catalog.json'
        before = state_file.read_bytes(), catalog_file.read_bytes()
        ranked = json.loads(run(task_command, directory))['task_resources']
        feedback = ranked[0].get('feedback', {})
        if (ranked[0]['id'], feedback.get('base_rank'), feedback.get('rank')) != (baseline[1]['id'], 2, 1):
            raise ValueError('Useful feedback did not promote the saved resource')
        if json.loads(run([*task_command, '--no-feedback'], directory))['task_resources'] != baseline:
            raise ValueError('Relevance-only ranking changed after recording feedback')
        if before != (state_file.read_bytes(), catalog_file.read_bytes()):
            raise ValueError('Recommendation wrote to private state or the catalog')
        evidence['recommendation_feedback'] = {'base_rank': 2, 'rank': 1}
        run([*cli, 'attach', '--project', project, '--dry-run'], directory)
        handoff = project / '.ai-workbench/CONTEXT.md'
        private_before = (state_file.read_bytes(), handoff.read_bytes(), catalog_file.read_bytes())
        update = [*options, '--profile', 'backend']
        preview = json.loads(run([*cli, *update, '--dry-run'], directory))
        added = preview['managed_files']['added']
        if not added or any((project / name).exists() for name in added):
            raise ValueError('Profile update preview wrote files or found no additions')
        updated = json.loads(run([*cli, *update], directory))
        if updated['managed_files'] != preview['managed_files'] or any(not (project / name).is_file() for name in added):
            raise ValueError('Profile update did not match its preview')
        modified = next(name for name in added if name.endswith('/SKILL.md'))
        customized = project / modified
        customized.write_bytes(customized.read_bytes() + b'\nLocal customization.\n')
        custom_bytes = customized.read_bytes()
        removal = [*cli, 'managed', 'remove', project]
        preview = json.loads(run([*removal, '--dry-run'], directory))
        if not preview['removed'] or modified not in preview['conflicting']:
            raise ValueError('Removal preview did not distinguish owned and modified files')
        if any(not (project / name).is_file() for name in preview['removed']):
            raise ValueError('Removal preview removed a file')
        removed = json.loads(run(removal, directory))
        if removed['removed'] != preview['removed'] or any((project / name).exists() for name in removed['removed']):
            raise ValueError('Managed removal did not match its preview')
        if modified not in removed['conflicting'] or customized.read_bytes() != custom_bytes:
            raise ValueError('Managed removal did not preserve the customized skill')
        if (state_file.read_bytes(), handoff.read_bytes(), catalog_file.read_bytes()) != private_before:
            raise ValueError('The managed lifecycle changed private state or catalog data')
        evidence['managed_lifecycle'] = 'passed'
        evidence['dependency_mode'] = 'host reuse' if reuse_dependencies else 'isolated wheelhouse'
        return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheel', type=Path, required=True)
    parser.add_argument('--sdist', type=Path)
    parser.add_argument('--wheelhouse', type=Path, help='local dependency wheels; never downloads')
    parser.add_argument('--reuse-installed-dependencies', action='store_true',
                        help='reuse host dependencies; does not certify a clean dependency install')
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1]
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib  # Python 3.10 uses the parser installed by build.
    with (source / 'pyproject.toml').open('rb') as project_file:
        expected_version = tomllib.load(project_file)['project']['version']
    payload_count = inspect_distributions(args.wheel, args.sdist, source)
    evidence = smoke_install(args.wheel.resolve(), expected_version,
                             args.wheelhouse.resolve() if args.wheelhouse else None,
                             args.reuse_installed_dependencies)
    evidence.update({'expected_version': expected_version, 'payload_files': payload_count, 'sdist_checked': bool(args.sdist),
                     'status': 'passed'})
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    main()
