"""Curated public reference catalog, risk labels, freshness checks and curation.

Safety properties:
- References are suggestions; nothing is cloned, installed or executed.
- Freshness checks only read public repository metadata through an already
  authenticated ``gh`` binary, and only when the user explicitly runs them.
- Curation reads user-selected sources and prints candidates. Only an explicit
  ``--accept``/``--decisions`` edits the canonical catalog, and it stores public
  fields only (never folders, dates added or other personal bookmark metadata).
- Rejections live in the private home directory, never in the repository.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from .core import (atomic_replace, canonical_url, catalog_write_lock, json_read, md_target, md_text,
                   redact_url, repo_key, sensitive_url_reason, url_privacy_issue)
from .handoff_checks import parse_day
from .workbench import CAPABILITIES, ROOT

CATALOG_PATH = CAPABILITIES / 'references' / 'catalog.json'
KINDS = {'repository', 'list', 'guide', 'site', 'tool', 'book', 'paper', 'course'}
REFERENCE_KEYS = {'title', 'url', 'category', 'kind', 'areas', 'risk', 'group', 'reviewed', 'license',
                  'license_source', 'description', 'compatibility'}
DESCRIPTION_LIMIT = 300
DEFAULT_LIMIT = 10
DEFAULT_DOCUMENT = ROOT / 'docs' / 'REFERENCES.md'
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


def _one_line(value):
    """Whitespace-collapsed single line without control characters."""
    return ' '.join(_CONTROL.sub(' ', str(value or '')).split())


def _string_list(key, name, value):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f'Reference {key} {name} must be a list of strings')
    return value


def _validate_source(key, field, source):
    if isinstance(source, str) and not any(char.isspace() or char in '<>\\' for char in source):
        try:
            url = urlsplit(source)
        except ValueError:
            pass
        else:
            if (url.scheme == 'https' and url.hostname and url.username is None and not url.query
                    and not sensitive_url_reason(source)):
                return
    raise ValueError(f'Reference {key} {field} must be a public HTTPS URL without query parameters')


def _validate_compatibility(key, evidence):
    if not isinstance(evidence, dict) or evidence.keys() != {'claim', 'source', 'checked'}:
        raise ValueError(f'Reference {key} compatibility needs claim, source and checked')
    claim, source, checked = (evidence[field] for field in ('claim', 'source', 'checked'))
    if not isinstance(claim, str) or not claim.strip() or len(claim) > DESCRIPTION_LIMIT or len(claim.splitlines()) != 1:
        raise ValueError(f'Reference {key} compatibility claim must be one line and at most {DESCRIPTION_LIMIT} characters')
    if not isinstance(checked, str) or parse_day(checked) is None:
        raise ValueError(f'Reference {key} compatibility checked date must be YYYY-MM-DD')
    _validate_source(key, 'compatibility source', source)


def reference_catalog():
    data = json_read(CATALOG_PATH)
    if not isinstance(data, dict) or data.get('schema_version') != 1:
        raise ValueError(f'Unsupported reference catalog version: {CATALOG_PATH}')
    return data


def validate_references(data=None):
    from .areas import catalog as area_catalog
    data = data or reference_catalog()
    areas = set(area_catalog())
    labels = set(data.get('risk_labels', {}))
    categories = data.get('categories', {})
    seen = {}
    reviewed = 0
    for category, entry in categories.items():
        missing = set(entry.get('areas', [])) - areas
        if not entry.get('label') or missing:
            raise ValueError(f'Invalid reference category {category}: label or areas {sorted(missing)}')
    for key, ref in data.get('references', {}).items():
        if not isinstance(ref, dict):
            raise ValueError(f'Reference {key} must be an object')
        unknown_keys = set(ref) - REFERENCE_KEYS
        if unknown_keys:
            raise ValueError(f'Reference {key} has unknown keys {sorted(unknown_keys)}')
        for field in ('url', 'title', 'category', 'kind'):
            if not isinstance(ref.get(field, ''), str):
                raise ValueError(f'Reference {key} {field} must be a string')
        url = ref.get('url', '')
        if not url.startswith('https://'):
            raise ValueError(f'Reference {key} must use an https URL')
        if any(char.isspace() for char in url) or _CONTROL.search(url):
            raise ValueError(f'Reference {key} URL must not contain whitespace or control characters')
        privacy = url_privacy_issue(url)
        if privacy:
            # Privacy gate for the public catalog: `references --check` fails before anything is published.
            raise ValueError(f'Reference {key} URL is not publishable: {privacy}')
        if _CONTROL.search(ref.get('title', '')):
            raise ValueError(f'Reference {key} title must be one line without control characters')
        if ref.get('category') not in categories:
            raise ValueError(f'Reference {key} has unknown category {ref.get("category")}')
        if ref.get('kind') not in KINDS:
            raise ValueError(f'Reference {key} has invalid kind {ref.get("kind")}')
        ref_areas = _string_list(key, 'areas', ref.get('areas', []))
        ref_risk = _string_list(key, 'risk', ref.get('risk', []))
        if not ref.get('title') or not ref_areas:
            raise ValueError(f'Reference {key} needs a title and at least one area')
        if set(ref_areas) - areas:
            raise ValueError(f'Reference {key} has unknown areas {sorted(set(ref_areas) - areas)}')
        if set(ref_risk) - labels:
            raise ValueError(f'Reference {key} has unknown risk labels')
        if 'group' in ref and (not isinstance(ref['group'], str) or not ref['group'].strip()):
            raise ValueError(f'Reference {key} group must be a non-empty string when present')
        if 'reviewed' in ref and (not isinstance(ref['reviewed'], str) or parse_day(ref['reviewed']) is None):
            raise ValueError(f'Reference {key} reviewed date must be YYYY-MM-DD')
        if 'license' in ref and (not isinstance(ref['license'], str) or not ref['license'].strip()):
            raise ValueError(f'Reference {key} license note must be a non-empty string')
        if 'license_source' in ref:
            if 'license' not in ref:
                raise ValueError(f'Reference {key} license source requires a license note')
            _validate_source(key, 'license source', ref['license_source'])
        if 'description' in ref and (not isinstance(ref['description'], str) or not ref['description'].strip()
                                     or len(ref['description']) > DESCRIPTION_LIMIT):
            raise ValueError(f'Reference {key} description must be a non-empty string of at most '
                             f'{DESCRIPTION_LIMIT} characters')
        if 'compatibility' in ref:
            _validate_compatibility(key, ref['compatibility'])
        reviewed += 'reviewed' in ref
        canonical = canonical_url(url)
        if canonical in seen:
            raise ValueError(f'Duplicate reference URL in {seen[canonical]} and {key}')
        seen[canonical] = key
    return {'references': len(data.get('references', {})), 'categories': len(categories),
            'risk_labels': len(labels), 'reviewed': reviewed}


def local_references_path(home):
    return Path(home) / 'local-references.json'


def read_local_references(home, *, catalog=None):
    """Read optional private overlay references from ``<home>/local-references.json``.

    Entries are validated with the same rules as the public catalog (against ``catalog``'s
    categories, areas and risk labels), so a malformed overlay fails with a ValueError
    naming the reference instead of a traceback later.
    """
    if home is None:
        return {}
    path = local_references_path(home)
    if not path.is_file():
        return {}
    data = json_read(path)
    if not isinstance(data, dict) or data.get('schema_version', 1) != 1:
        raise ValueError(f'Unsupported local references schema: {path}')
    refs = data.get('references', {})
    if not isinstance(refs, dict):
        raise ValueError(f'Local references must map IDs to objects: {path}')
    if refs:
        base = catalog if catalog is not None else reference_catalog()
        try:
            validate_references({**base, 'references': refs})
        except ValueError as error:
            raise ValueError(f'Invalid local reference overlay {path}: {error}') from error
    return refs


def _write_json_atomic(path, payload):
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.stem}-', suffix='.tmp', dir=path.parent)
    try:
        with open(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(payload, indent=2, ensure_ascii=False) + '\n')
        atomic_replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_local_references(home, references, *, catalog=None, catalog_path=None):
    """Atomically write private overlay references to ``<home>/local-references.json``.

    Validation runs against ``catalog`` (or the file at ``catalog_path``, or the canonical
    public catalog) merged with the overlay, before anything is written.
    """
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    path = local_references_path(home)
    if catalog is None:
        catalog = json_read(catalog_path) if catalog_path is not None else reference_catalog()
    merged_check = {**catalog, 'references': {**catalog.get('references', {}), **references}}
    validate_references(merged_check)
    payload = {
        'schema_version': 1,
        'description': 'Private local reference overlay. Never committed to Git; merged at runtime for search, recommendations and HTML reports.',
        'references': references,
    }
    _write_json_atomic(path, payload)
    return path


def effective_references(home=None):
    """Return canonical public references merged with optional private overlay when ``home`` is given."""
    data = reference_catalog()
    if home is None:
        return data
    local = read_local_references(home)
    if not local:
        return data
    merged = dict(data['references'])
    seen_urls = {canonical_url(ref['url']) for ref in merged.values()}
    for key, ref in local.items():
        if key in merged or canonical_url(ref.get('url', '')) in seen_urls:
            continue
        merged[key] = {**ref, '_local': True}
        seen_urls.add(canonical_url(ref.get('url', '')))
    return {**data, 'references': merged}


def export_local_references(home, *, category=None, risk=None, prune=False, catalog_path=None):
    """Copy matching public references to ``<home>/local-references.json`` and optionally prune them from public catalog."""
    if not category and not risk:
        raise ValueError('export_local_references requires category or risk filter')
    path = Path(catalog_path or CATALOG_PATH)
    data = json_read(path)
    existing_local = read_local_references(home, catalog=data)
    matched = {}
    remaining = {}
    for key, ref in data.get('references', {}).items():
        hit_cat = (category is None) or (ref.get('category') == category)
        hit_risk = (risk is None) or (risk in ref.get('risk', []))
        if hit_cat and hit_risk:
            matched[key] = ref
        else:
            remaining[key] = ref
    updated_local = {**existing_local, **matched}
    # Validate and write the private overlay first; prune the public catalog only after it is safe,
    # so a failure leaves entries in both places rather than in neither.
    local_path = write_local_references(home, updated_local, catalog=data)
    if prune and matched:
        new_public = {**data, 'references': remaining}
        _write_catalog(path, new_public)
    return {'moved': len(matched), 'local_total': len(updated_local), 'pruned': bool(prune and matched),
            'local_path': str(local_path)}


def references_for(areas=None, risk=None, limit=None, *, home=None):
    """Return references for areas (all when None); unlabeled items rank first."""
    data = effective_references(home=home) if home is not None else reference_catalog()
    wanted = set(areas or [])
    rows = []
    for key, ref in data['references'].items():
        if wanted and not wanted & set(ref['areas']):
            continue
        if risk and risk not in ref.get('risk', []):
            continue
        overlap = len(wanted & set(ref['areas'])) if wanted else 0
        row = {k: v for k, v in ref.items() if k != '_local'}
        if ref.get('_local'):
            row['local'] = True
        rows.append({'id': key, **row, '_rank': (-overlap, len(ref.get('risk', [])), ref['title'].lower())})
    rows.sort(key=lambda row: row['_rank'])
    for row in rows:
        row.pop('_rank')
    return rows[:limit] if limit else rows


def risk_index(home=None):
    data = effective_references(home=home) if home is not None else reference_catalog()
    return {canonical_url(ref['url']): ref.get('risk', []) for ref in data['references'].values()}


def risk_suffix(labels):
    return f' (risk: {", ".join(labels)})' if labels else ''


def compatibility_markdown(evidence):
    claim = md_text(escape(evidence['claim']))
    return f"Upstream documentation checked {evidence['checked']} — {claim} ([source]({md_target(evidence['source'])}))"


def license_markdown(reference):
    note = md_text(escape(reference['license']))
    return f"[{note}]({md_target(reference['license_source'])})" if 'license_source' in reference else note


def references_markdown():
    """Deterministic document generated from the catalog (docs/REFERENCES.md)."""
    data = reference_catalog()
    lines = ['# Curated references', '',
             '<!-- Generated by `forge-workbench references --markdown`; edit capabilities/references/catalog.json instead. -->', '',
             'Public references curated from reviewed sources. They are evaluation candidates, not endorsements;',
             'nothing is installed, cloned or executed by Forge Workbench. Descriptions are self-reported by authors.',
             'Reviewed shows the last recorded review date and any recorded license. Linked licenses point to their source.',
             '`-` means no review date is recorded.', '',
             '## Risk labels', '']
    lines += [f'- `{label}`: {text}' for label, text in data['risk_labels'].items()]
    for category, entry in data['categories'].items():
        rows = [r for r in data['references'].values() if r['category'] == category]
        if not rows:
            continue
        lines += ['', f'## {entry["label"]}', '', f'Areas: {", ".join(f"`{a}`" for a in entry["areas"])}', '',
                  '| Reference | Kind | Areas | Risk | Reviewed |', '|---|---|---|---|---|']
        for ref in sorted(rows, key=lambda r: (r.get('group') or '', r['title'].lower())):
            title = md_text(ref['title']).replace('|', '\\|')
            group = f'{_one_line(ref["group"]).replace("|", chr(92) + "|")}: ' if ref.get('group') else ''
            review = ref.get('reviewed', '-')
            if ref.get('license'):
                review += ' (' + license_markdown(ref).replace('|', r'\|') + ')'
            target = md_target(ref['url']).replace('|', '%7C')
            lines.append(f'| {group}[{title}]({target}) | {ref["kind"]} | {", ".join(ref["areas"])} | '
                         f'{", ".join(ref.get("risk", [])) or "-"} | {review} |')
    documented = [ref for ref in data['references'].values() if 'compatibility' in ref]
    if documented:
        lines.extend(['', '## Upstream compatibility evidence', '',
                      'These requirements come from upstream documentation. Local runtime verification is tracked separately.', ''])
        for ref in sorted(documented, key=lambda row: row['title'].casefold()):
            lines.append(f"- {md_text(escape(ref['title']))} — {compatibility_markdown(ref['compatibility'])}")
    return '\n'.join(lines) + '\n'


def write_document(path=DEFAULT_DOCUMENT):
    """Write the generated document with LF line endings; returns the path written."""
    path = Path(path)
    path.write_text(references_markdown(), encoding='utf-8', newline='\n')
    return path


def document_is_current(path=DEFAULT_DOCUMENT):
    """True only when the file exists and matches the generated output byte-for-byte."""
    try:
        current = Path(path).read_bytes()
    except FileNotFoundError:
        return False
    return current == references_markdown().encode('utf-8')


GITHUB_RESERVED = {'topics', 'collections', 'orgs', 'users', 'marketplace', 'sponsors', 'features',
                   'settings', 'explore', 'trending', 'apps', 'enterprise'}


def _github_slug(url):
    match = re.match(r'https://github\.com/([^/#?]+)/([^/#?]+)/?$', url.rstrip('/'))
    if not match or match.group(1).lower() in GITHUB_RESERVED:
        return None
    name = match.group(2)
    if name.lower().endswith('.git'):
        name = name[:-4]
    return f'{match.group(1)}/{name}' if name else None


def _gh_repo(slug):
    result = subprocess.run(['gh', 'api', f'repos/{slug}'], capture_output=True, text=True,
                            encoding='utf-8', timeout=30, check=False)
    if result.returncode != 0:
        return {'_error': (result.stderr or result.stdout).strip()[:200]}
    return json.loads(result.stdout)


def _gh_repos_graphql(slugs, *, batch_size=50):
    """Fetch public GitHub repository metadata in batches via ``gh api graphql``."""
    results = {}
    unique = list(dict.fromkeys(slugs))
    for start in range(0, len(unique), max(1, batch_size)):
        chunk = unique[start:start + max(1, batch_size)]
        fields = []
        alias_map = {}
        for idx, slug in enumerate(chunk):
            if '/' not in slug:
                continue
            owner, name = slug.split('/', 1)
            alias = f'r{idx}'
            alias_map[alias] = slug
            fields.append(
                f'{alias}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) '
                '{ url isArchived isFork pushedAt licenseInfo { spdxId } }'
            )
        if not fields:
            continue
        query = 'query { ' + ' '.join(fields) + ' }'
        try:
            proc = subprocess.run(['gh', 'api', 'graphql', '-f', f'query={query}'],
                                  capture_output=True, text=True, encoding='utf-8', timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if not proc.stdout.strip():
            continue
        try:
            payload = json.loads(proc.stdout)
        except ValueError:
            continue
        data = payload.get('data') or {}
        if not isinstance(data, dict):
            continue
        for alias, slug in alias_map.items():
            node = data.get(alias)
            if isinstance(node, dict) and node.get('url'):
                lic = (node.get('licenseInfo') or {}).get('spdxId')
                results[slug] = {
                    'html_url': node.get('url'),
                    'archived': bool(node.get('isArchived')),
                    'fork': bool(node.get('isFork')),
                    'pushed_at': node.get('pushedAt') or '',
                    'license': {'spdx_id': lic} if lic else None,
                }
    return results


def check_references(*, stale_days=365, fetch=None, batch_fetch=None, today=None, batch_size=50):
    """Explicit, read-only freshness check of GitHub references (batched GraphQL via gh with REST fallback)."""
    today = today or datetime.now(timezone.utc)
    if today.tzinfo is None:
        today = today.replace(tzinfo=timezone.utc)
    refs = reference_catalog()['references']
    slugs_by_key = {key: _github_slug(ref['url']) for key, ref in refs.items()}
    batched = {}
    if fetch is None:
        all_slugs = [slug for slug in slugs_by_key.values() if slug]
        if all_slugs:
            try:
                batched = (batch_fetch or _gh_repos_graphql)(all_slugs, batch_size=batch_size) or {}
            except (OSError, subprocess.TimeoutExpired, ValueError):
                batched = {}
    single_fetch = fetch or _gh_repo
    report = []
    for key, ref in refs.items():
        slug = slugs_by_key[key]
        if not slug:
            report.append({'id': key, 'url': ref['url'], 'status': 'not-checked',
                           'reason': 'not a GitHub repository URL'})
            continue
        if slug in batched:
            repo = batched[slug]
        else:
            try:
                repo = single_fetch(slug)
            except (OSError, subprocess.TimeoutExpired, ValueError) as error:
                repo = {'_error': str(error)[:200]}
        if '_error' in repo:
            missing = bool(re.search(r'HTTP 404\b|\bNot Found\b', repo['_error']))
            report.append({'id': key, 'url': ref['url'], 'status': 'missing' if missing else 'error',
                           'reason': repo['_error']})
            continue
        pushed = repo.get('pushed_at') or ''
        age = None
        if pushed:
            try:
                parsed = datetime.fromisoformat(pushed.replace('Z', '+00:00'))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                age = (today - parsed).days
            except ValueError:
                age = None
        status = 'archived' if repo.get('archived') else 'stale' if age is not None and age > stale_days else 'ok'
        moved = canonical_url(repo.get('html_url', ref['url'])) != canonical_url(ref['url'])
        report.append({'id': key, 'url': ref['url'], 'status': status, 'pushed_at': pushed,
                       'days_since_push': age, 'license': (repo.get('license') or {}).get('spdx_id') or 'none',
                       'fork': bool(repo.get('fork')), 'renamed_to': repo.get('html_url') if moved else None})
    return report


README_PATH = ROOT / 'README.md'
_README_COUNTS = {
    'references': [r'(\*\*)(\d+)(\*\* curated public references)', r'(Filter )(\d+)( curated public references)'],
    'skills': [r'(Validates \*\*)(\d+)(\*\* canonical skills)', r'(profiles, )(\d+)( skills,)'],
}


def readme_counts():
    """Counts the README states, computed from the catalogs it describes."""
    from .workbench import registry
    return {'references': len(reference_catalog()['references']), 'skills': len(registry()['skills'])}


def readme_with_counts(text, counts=None):
    counts = counts or readme_counts()
    for name, patterns in _README_COUNTS.items():
        for pattern in patterns:
            text = re.sub(pattern, lambda m, n=name: f'{m.group(1)}{counts[n]}{m.group(3)}', text)
    return text


def readme_is_current(path=README_PATH):
    text = Path(path).read_bytes().decode('utf-8')
    return text == readme_with_counts(text)


def write_readme_counts(path=README_PATH, *, normalize_lf=False):
    """Rewrite only the count tokens in README; returns True when the file changed."""
    path = Path(path)
    raw = path.read_bytes().decode('utf-8')
    base = raw.replace('\r\n', '\n') if normalize_lf else raw
    updated = readme_with_counts(base)
    if updated == raw:
        return False
    path.write_bytes(updated.encode('utf-8'))
    return True


def reference_key(url):
    """Stable catalog key: ``owner-repo`` for GitHub, host-and-path slug otherwise."""
    base = re.sub(r'^https?://', '', repo_key(url))
    base = re.sub(r'^github\.com/', '', base)
    return re.sub(r'[^a-z0-9]+', '-', base.lower()).strip('-')[:80]


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _write_catalog(path, data):
    validate_references(data)
    _write_json_atomic(path, data)


def review_reference(key, *, claim, source, license_note=None, license_source=None, catalog_path=None, today=None):
    """Set upstream compatibility evidence on an existing public reference."""
    path = Path(catalog_path or CATALOG_PATH)
    data = json_read(path)
    if key not in data['references']:
        raise ValueError(f'Unknown reference ID: {key}')
    date = today or _today()
    ref = data['references'][key]
    ref['reviewed'] = date
    ref['compatibility'] = {'claim': claim, 'source': source, 'checked': date}
    if license_note is not None:
        if license_note != ref.get('license'):
            ref.pop('license_source', None)
        ref['license'] = license_note
    if license_source is not None:
        ref['license_source'] = license_source
    _write_catalog(path, data)
    return key


def accept_reference(entry, *, catalog_path=None, today=None):
    """Add one reviewed reference to the canonical catalog; returns its key.

    ``entry`` needs url, category and areas; title defaults to the GitHub slug or URL,
    kind to ``repository`` for GitHub and ``site`` otherwise. Raises ValueError on
    duplicates or invalid fields; the file is only written after validation passes.
    """
    path = Path(catalog_path or CATALOG_PATH)
    data = json_read(path)
    url = str(entry.get('url') or '').strip()
    if not url:
        raise ValueError('accept needs a url')
    reason = url_privacy_issue(url)
    if reason:
        # Never silently publish a redacted variant: credentials in the input mean the source needs review.
        raise ValueError(f'Refusing to add {redact_url(url)[:80]}: {reason}')
    wanted = repo_key(url)
    for key, ref in data['references'].items():
        if repo_key(ref['url']) == wanted:
            raise ValueError(f'Already in catalog as {key}')
    slug = _github_slug(url)
    ref = {'title': _one_line(entry.get('title')) or slug or url,
           'url': url,
           'category': entry.get('category'),
           'kind': entry.get('kind') or ('repository' if slug else 'site'),
           'areas': list(entry.get('areas') or []),
           'risk': list(entry.get('risk') or []),
           'reviewed': entry.get('reviewed') or today or _today()}
    for optional in ('group', 'license', 'description'):
        if entry.get(optional):
            value = _one_line(entry[optional])
            ref[optional] = value[:DESCRIPTION_LIMIT] if optional == 'description' else value
    if 'compatibility' in entry:
        ref['compatibility'] = entry['compatibility']
    if 'license_source' in entry:
        ref['license_source'] = entry['license_source']
    key = entry.get('key') or reference_key(url)
    if key in data['references']:
        raise ValueError(f'Catalog key {key} already exists; pass an explicit key')
    data['references'][key] = ref
    _write_catalog(path, data)
    return key


def load_decisions(path):
    """Read a curation decisions file (JSON or YAML).

    Either a mapping ``{accept: [...], reject: [...]}`` or a list whose items carry
    ``decision: accept|reject`` (accept is the default).
    """
    path = Path(path)
    if path.suffix.lower() in {'.yaml', '.yml'}:
        import yaml
        data = yaml.safe_load(path.read_text(encoding='utf-8-sig'))
    else:
        data = json_read(path)
    if isinstance(data, list):
        if not all(isinstance(d, dict) for d in data):
            raise ValueError(f'{path}: every decision must be a mapping')
        data = {'accept': [d for d in data if d.get('decision', 'accept') == 'accept'],
                'reject': [d for d in data if d.get('decision') == 'reject']}
    if not isinstance(data, dict):
        raise ValueError(f'{path}: expected a list or a mapping with accept/reject')
    result = {'accept': list(data.get('accept') or []), 'reject': list(data.get('reject') or [])}
    for action, entries in result.items():
        for index, entry in enumerate(entries, 1):
            if not isinstance(entry, dict) or not isinstance(entry.get('url'), str) or not entry['url'].strip():
                raise ValueError(f'{path}: {action} entry {index} needs a non-empty url')
    return result


def rejections_path(home):
    return Path(home) / 'curation-rejections.json'


def read_rejections(home):
    path = rejections_path(home)
    if not path.exists():
        return {}
    data = json_read(path)
    rejected = data.get('rejected', {}) if isinstance(data, dict) else {}
    return rejected if isinstance(rejected, dict) else {}


def rejection_key(url):
    """Private rejection key: the comparable key of the redacted URL (never raw credentials)."""
    return repo_key(redact_url(url))


def reject_reference(home, url, reason='', today=None):
    """Record a private rejection so curate stops listing the URL; returns its key."""
    url = str(url or '').strip()
    if not url:
        raise ValueError('reject needs a url')
    problem = sensitive_url_reason(url)
    if problem:
        raise ValueError(f'Refusing to record {redact_url(url)[:80]}: {problem}')
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    key = rejection_key(url)
    with catalog_write_lock(home):
        rejected = read_rejections(home)
        rejected[key] = {'reason': _one_line(reason), 'at': today or _today()}
        _write_json_atomic(rejections_path(home), {'version': 1, 'rejected': dict(sorted(rejected.items()))})
    return key


def known_urls():
    """Every URL referenced by canonical capabilities and public docs."""
    text = []
    for path in [*CAPABILITIES.rglob('*.json'), *CAPABILITIES.rglob('*.md'),
                 *(ROOT / 'docs').glob('*.md'), ROOT / 'README.md']:
        if path.is_file():
            text.append(path.read_text(encoding='utf-8', errors='replace'))
    found = re.findall(r'https?://[^\s)\]"\'<>|]+', '\n'.join(text))
    return {repo_key(url.rstrip('.,;')) for url in found}


def suggest_areas(item, area_entries=None):
    from .areas import catalog as area_catalog, _word_occurs
    area_entries = area_entries or area_catalog()
    topics_text = ' '.join(item.get('topics', []) or []).lower()
    body_text = ' '.join([str(item.get('title', '')), str(item.get('description', '')),
                          str(item.get('url', ''))]).lower()
    full_text = f'{topics_text} {body_text}'.strip()
    scored = []
    for key, entry in area_entries.items():
        signals = entry.get('signals', {})
        keywords = signals.get('keywords', [])
        topic_hits = [term for term in keywords if topics_text and _word_occurs(term, topics_text)]
        body_hits = [term for term in keywords if term not in topic_hits and _word_occurs(term, body_text)]
        neg_hits = [term for term in signals.get('negative_keywords', []) if _word_occurs(term, full_text)]
        hits = topic_hits + body_hits
        score = 3 * len(topic_hits) + len(body_hits) - 3 * len(neg_hits)
        if hits and score > 0:
            scored.append((score, len(topic_hits), key, hits))
    scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    return [{'area': key, 'terms': hits[:4]} for _, _, key, hits in scored[:3]]


def curate(incoming, *, baseline=(), known=None, rejected=()):
    """Return reference candidates new to the repository (and baseline), minus private rejections."""
    from .core import sanitize_resources
    known = known if known is not None else known_urls()
    incoming, _ = sanitize_resources(incoming)
    skip = ({repo_key(url) for url in known} | {rejection_key(item.get('url')) for item in baseline}
            | {rejection_key(url) for url in rejected})
    candidates, seen = [], set()
    for item in incoming:
        url = repo_key(item.get('url'))
        if not canonical_url(item.get('url')).startswith('http') or url in skip or url in seen:
            continue
        seen.add(url)
        cand = {'url': item.get('url'), 'title': item.get('title', ''),
                'description': (item.get('description') or '')[:200],
                'source': item.get('source', 'unknown'),
                'suggested_areas': suggest_areas(item)}
        if item.get('topics'):
            cand['topics'] = list(item['topics'])[:15]
        if type(item.get('stars')) is int and item['stars'] >= 0:
            cand['stars'] = item['stars']
        if item.get('license'):
            cand['license'] = str(item['license'])
        if item.get('archived'):
            cand['archived'] = True
        candidates.append(cand)
    return candidates


_AREA_DEFAULT_CATEGORY = {
    'ai-automation': 'agent-tooling',
    'security': 'review-security',
    'qa-testing': 'qa',
    'reverse-engineering': 'reverse-engineering',
    'decompilation': 're-tools',
    'recompilation': 'gaming',
    'game-modding': 'gaming',
    'game-port': 'pc-gaming',
    'content-creation': 'content-media',
    'marketing': 'content-media',
    'quant-finance': 'quant-finance',
    'desktop': 'desktop-tools',
    'mobile-app': 'desktop-tools',
    'ux-design': 'rebuild-stack',
}


def _infer_kind(item):
    url = str(item.get('url') or '')
    blob = ' '.join([str(item.get('title', '')), str(item.get('description', '')),
                     ' '.join(item.get('topics', []) or []), url]).lower()
    if any(tok in blob for tok in ('awesome', 'curated list', 'collective list', 'list of ')):
        return 'list'
    if any(tok in blob for tok in ('curriculum', 'course', 'bootcamp')):
        return 'course'
    if any(tok in blob for tok in ('roadmap', 'primer', 'study plan', 'study-plan', 'cheatsheet', 'guide')):
        return 'guide'
    if _github_slug(url):
        return 'repository'
    return 'site'


def draft_decisions(candidates):
    """Build a reviewable ``curate --decisions`` payload from curated candidates."""
    cat_data = reference_catalog()
    valid_categories = cat_data.get('categories', {})
    valid_risks = set(cat_data.get('risk_labels', {}))
    accept = []
    for item in candidates:
        url = str(item.get('url') or '').strip()
        if not url or sensitive_url_reason(url):
            continue
        enrich = item.get('enrichment') if isinstance(item.get('enrichment'), dict) else {}
        areas = list(enrich.get('areas') or [s['area'] for s in item.get('suggested_areas', [])])[:3]
        category = enrich.get('category') if enrich.get('category') in valid_categories else None
        if not category:
            for area in areas:
                candidate_cat = _AREA_DEFAULT_CATEGORY.get(area)
                if candidate_cat in valid_categories:
                    category = candidate_cat
                    break
        kind = enrich.get('kind') if enrich.get('kind') in KINDS else _infer_kind(item)
        if not category:
            category = 'guides' if kind in ('guide', 'course') else 'other'
        if not areas:
            areas = list(valid_categories[category]['areas'])[:2]
        risk = [r for r in (enrich.get('risk') or []) if r in valid_risks]
        lic = str(item.get('license') or '').upper()
        if any(copyleft in lic for copyleft in ('GPL', 'AGPL', 'LGPL', 'SSPL')) and 'licensing-check' not in risk:
            risk.append('licensing-check')
        desc = ' '.join(str(enrich.get('summary') or item.get('description') or '').split())[:DESCRIPTION_LIMIT]
        entry = {
            'url': url,
            'title': item.get('title') or _github_slug(url) or url,
            'category': category,
            'kind': kind,
            'areas': areas,
            'risk': risk,
        }
        if desc:
            entry['description'] = desc
        accept.append(entry)
    return {'accept': accept, 'reject': []}


def curate_markdown(candidates):
    lines = ['# Reference curation candidates', '',
             'Review each candidate before adding it to `capabilities/references/catalog.json`.',
             'Suggested areas are keyword heuristics, not classifications. Do not commit personal folders or dates.', '',
             f'Candidates: {len(candidates)}', '']
    groups = {}
    for item in candidates:
        area = item['suggested_areas'][0]['area'] if item['suggested_areas'] else '(unclassified)'
        groups.setdefault(area, []).append(item)
    for area in sorted(groups, key=lambda a: (a == '(unclassified)', a)):
        lines += [f'## {area}', '']
        for item in groups[area]:
            title = md_text(item['title'] or item['url'])
            why = '; '.join(f'{s["area"]}: {", ".join(s["terms"])}' for s in item['suggested_areas'])
            desc = f' — {item["description"]}' if item['description'] else ''
            lines.append(f'- [{title}]({md_target(item["url"])}){desc}' + (f' _(signals: {why})_' if why else ''))
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'
