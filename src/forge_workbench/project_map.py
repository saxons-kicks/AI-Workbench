"""Deterministic AST and manifest project mapper (offline, non-executing).

Builds a structural map of modules, symbols, entrypoints and internal edges
without running project code or calling external LLMs.
"""
from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path

from .areas import IGNORED
from .core import now

MAX_MAP_FILES = 1000
MAX_SOURCE_BYTES = 512 * 1024


def _walk_files(project: Path):
    found = []
    for base, dirs, files in os.walk(project):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED and not d.startswith('.'))
        for name in sorted(files):
            path = Path(base) / name
            try:
                rel = path.relative_to(project).as_posix()
            except ValueError:
                continue
            found.append((rel, path))
            if len(found) >= MAX_MAP_FILES:
                return found, True
    return found, False


def _parse_python(rel: str, path: Path):
    try:
        if path.stat().st_size > MAX_SOURCE_BYTES:
            return None
        data = path.read_bytes()
        source = data.decode('utf-8-sig', errors='replace')
        try:
            # Bytes honour a UTF-8 BOM and PEP 263 coding cookies; text fallback tolerates stray bytes.
            tree = ast.parse(data, filename=rel)
        except (SyntaxError, ValueError):
            tree = ast.parse(source, filename=rel)
        classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
        functions = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        imports = []
        has_main = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                mod = ('.' * node.level) + (node.module or '')
                if node.module:
                    imports.append(mod)
                elif mod:  # ``from . import x``: the imported names are the modules
                    imports.extend(mod + alias.name for alias in node.names if alias.name != '*')
            elif isinstance(node, ast.If):
                test = ast.unparse(node.test)
                if '__name__' in test and '__main__' in test:
                    has_main = True
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    return {
        'path': rel,
        'language': 'python',
        'lines': len(source.splitlines()),
        'classes': classes[:20],
        'functions': functions[:30],
        'imports': list(dict.fromkeys(imports))[:30],
        'entrypoint': has_main,
    }


def _manifest_summary(project: Path):
    manifests = {}
    pkg = project / 'package.json'
    if pkg.is_file() and not pkg.is_symlink() and pkg.stat().st_size <= MAX_SOURCE_BYTES:
        try:
            data = json.loads(pkg.read_text(encoding='utf-8'))
            manifests['package.json'] = {
                'name': data.get('name'),
                'scripts': sorted((data.get('scripts') or {}).keys())[:20],
                'dependencies': sorted((data.get('dependencies') or {}).keys())[:30],
            }
        except (OSError, ValueError):
            pass
    pyproj = project / 'pyproject.toml'
    if pyproj.is_file() and not pyproj.is_symlink() and pyproj.stat().st_size <= MAX_SOURCE_BYTES:
        try:
            import tomllib
            data = tomllib.loads(pyproj.read_text(encoding='utf-8'))
            proj = data.get('project', {})
            manifests['pyproject.toml'] = {
                'name': proj.get('name'),
                'scripts': dict(proj.get('scripts', {})),
                'dependencies': list(proj.get('dependencies', []))[:30],
            }
        except (OSError, ValueError, ImportError):
            pass
    return manifests


def _internal_edges(modules):
    paths = {mod['path'] for mod in modules}
    # Every dotted-name suffix of a module path ("a/b/c.py" -> c, b.c, a.b.c) maps to that module.
    by_suffix = {}
    for path in sorted(paths):
        parts = list(Path(path).with_suffix('').parts)
        if parts[-1] == '__init__':
            parts.pop()
        for start in range(len(parts)):
            by_suffix.setdefault(tuple(parts[start:]), []).append(path)

    def relative_targets(source, imp):
        level = len(imp) - len(imp.lstrip('.'))
        base = Path(source).parent
        for _ in range(level - 1):
            base = base.parent
        rest = imp[level:].split('.') if imp[level:] else []
        stem = base.joinpath(*rest)
        for candidate in (stem.with_suffix('.py') if rest else None, stem / '__init__.py'):
            if candidate is not None and candidate.as_posix() in paths:
                return [candidate.as_posix()]
        return []

    def absolute_targets(imp):
        parts = tuple(imp.split('.'))
        for size in range(len(parts), 0, -1):
            hits = by_suffix.get(parts[:size])
            if hits:
                return hits
        return []

    edges, seen = [], set()
    for mod in modules:
        source = mod['path']
        for imp in mod.get('imports', []):
            targets = relative_targets(source, imp) if imp.startswith('.') else absolute_targets(imp)
            for target in targets:
                key = (source, target, imp)
                if target == source or key in seen:
                    continue
                seen.add(key)
                edges.append({'from': source, 'to': target, 'import': imp})
    return edges[:200]


def map_project(project):
    """Build a deterministic structural map of ``project`` without executing code."""
    root = Path(project).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f'Project not found: {root}')
    files, truncated = _walk_files(root)
    modules = []
    entrypoints = []
    for rel, path in files:
        if path.suffix == '.py':
            parsed = _parse_python(rel, path)
            if parsed:
                modules.append(parsed)
                if parsed['entrypoint']:
                    entrypoints.append(rel)
    manifests = _manifest_summary(root)
    if 'pyproject.toml' in manifests:
        for script_name, target in manifests['pyproject.toml'].get('scripts', {}).items():
            entrypoints.append(f'{script_name} -> {target}')
    edges = _internal_edges(modules)
    summary = graphify_summary(root)
    return {
        'schema': 'aiwh-map/1',
        'project': str(root),
        'generated_at': now(),
        'files_scanned': len(files),
        'truncated': truncated,
        'entrypoints': sorted(dict.fromkeys(entrypoints)),
        'manifests': manifests,
        'modules': modules,
        'edges': edges,
        **({'graphify': summary} if summary else {}),
    }


def project_map_markdown(mapping):
    """Render a compact Markdown summary of the project map."""
    lines = [
        f'# Project Map — {Path(mapping["project"]).name}',
        '',
        f'Generated: {mapping["generated_at"]}',
        f'Files scanned: {mapping["files_scanned"]}' + (' (truncated)' if mapping['truncated'] else ''),
        f'Python modules: {len(mapping["modules"])} | Internal edges: {len(mapping["edges"])}',
        '',
        '## Entrypoints',
        '',
    ]
    lines += [f'- `{ep}`' for ep in mapping['entrypoints']] or ['- None detected.']
    lines += ['', '## Modules', '']
    for mod in mapping['modules'][:80]:
        symbols = mod['classes'] + mod['functions']
        preview = ', '.join(symbols[:6]) + ('...' if len(symbols) > 6 else '')
        lines.append(f'- `{mod["path"]}` ({mod["lines"]}L)' + (f': {preview}' if preview else ''))
    if not mapping['modules']:
        lines.append('- No Python AST modules parsed.')
    if mapping['edges']:
        lines += ['', '## Internal dependencies', '']
        lines += [f'- `{e["from"]}` -> `{e["to"]}` (`{e["import"]}`)' for e in mapping['edges'][:50]]
    gfy = mapping.get('graphify')
    if gfy:
        lines += ['', '## Graphify graph', '',
                  f'`graphify-out/graph.json`: {gfy["nodes"]} nodes, {gfy["edges"]} edges', '']
        lines += [f'- `{n["label"]}` (degree {n["degree"]})' for n in gfy['top_nodes']]
    return '\n'.join(lines) + '\n'


def save_project_map(project, mapping):
    """Persist ``PROJECT_MAP.json`` and ``PROJECT_MAP.md`` inside ``.ai-workbench/``."""
    folder = Path(project).expanduser().resolve() / '.ai-workbench'
    folder.mkdir(exist_ok=True)
    json_path = folder / 'PROJECT_MAP.json'
    md_path = folder / 'PROJECT_MAP.md'
    json_path.write_text(json.dumps(mapping, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
    md_path.write_text(project_map_markdown(mapping), encoding='utf-8', newline='\n')
    return {'json': str(json_path), 'markdown': str(md_path)}


def project_map_to_graph(mapping):
    """Convert a project map to graphify-compatible networkx node-link JSON (``nodes`` + ``links``)."""
    def node_id(path):
        return re.sub(r'[^a-z0-9]+', '_', Path(path).with_suffix('').as_posix().lower()).strip('_')

    nodes, links, known = [], [], {}
    for mod in mapping['modules']:
        nid = node_id(mod['path'])
        known[mod['path']] = nid
        nodes.append({'id': nid, 'label': Path(mod['path']).name, 'file_type': 'code',
                      'source_file': mod['path'], 'source_location': None})
        for symbol in mod.get('classes', []) + mod.get('functions', []):
            sid = f'{nid}_{re.sub(r"[^a-z0-9]+", "_", symbol.lower()).strip("_")}'
            nodes.append({'id': sid, 'label': symbol, 'file_type': 'code',
                          'source_file': mod['path'], 'source_location': None})
            links.append({'source': nid, 'target': sid, 'relation': 'contains', 'confidence': 'EXTRACTED',
                          'confidence_score': 1.0, 'source_file': mod['path'], 'weight': 1.0})
    for edge in mapping['edges']:
        if edge['from'] in known and edge['to'] in known:
            links.append({'source': known[edge['from']], 'target': known[edge['to']], 'relation': 'imports',
                          'confidence': 'EXTRACTED', 'confidence_score': 1.0,
                          'source_file': edge['from'], 'weight': 1.0})
    return {'directed': False, 'multigraph': False, 'graph': {'generator': 'aiwh-map', 'schema': mapping['schema']},
            'nodes': nodes, 'links': links, 'hyperedges': []}


def save_graph(repo, mapping, path=None):
    """Write the graph JSON (default ``.ai-workbench/graph.json``, a gitignored area)."""
    target = Path(path) if path else Path(repo).expanduser().resolve() / '.ai-workbench' / 'graph.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(project_map_to_graph(mapping), indent=2, ensure_ascii=False) + '\n',
                      encoding='utf-8', newline='\n')
    return str(target)


def graphify_summary(project, top=10):
    """Summarise an existing ``graphify-out/graph.json`` (read-only); None when absent or unreadable."""
    path = Path(project).expanduser().resolve() / 'graphify-out' / 'graph.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        nodes = data.get('nodes', [])
        links = data.get('links', data.get('edges', []))
    except (OSError, ValueError, AttributeError):
        return None
    degree = {}
    for link in links:
        for end in (link.get('source'), link.get('target')):
            degree[end] = degree.get(end, 0) + 1
    labels = {n.get('id'): n.get('label', n.get('id')) for n in nodes if isinstance(n, dict)}
    ranked = sorted(degree.items(), key=lambda kv: (-kv[1], str(kv[0])))[:top]
    return {'path': str(path), 'nodes': len(nodes), 'edges': len(links),
            'top_nodes': [{'id': k, 'label': labels.get(k, k), 'degree': v} for k, v in ranked]}
