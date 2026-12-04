"""Private favorites, separate from imported bookmarks and GitHub popularity."""
import json
import os
import tempfile
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from .core import (canonical_url, catalog_write_lock, json_read, now, read_catalog,
                   redact_url, sensitive_url_reason)
from .workbench import CAPABILITIES, registry


KINDS = {'project', 'resource', 'skill', 'profile', 'agent', 'area', 'mcp', 'plugin'}


def _capabilities(kind):
    if kind == 'area':
        from .areas import catalog
        return catalog()
    if kind == 'plugin':
        return json_read(CAPABILITIES / 'plugins' / 'catalog.json')
    return registry()[{'skill': 'skills', 'profile': 'profiles',
                       'agent': 'agents', 'mcp': 'mcps'}[kind]]


def read_favorites(home):
    path = Path(home) / 'favorites.json'
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('items'), list):
        raise ValueError(f'Invalid favorites file: {path}')
    items = data['items']
    if any(not isinstance(item, dict) or item.get('kind') not in KINDS
           or not all(isinstance(item.get(field), str) and item[field]
                      for field in ('key', 'title', 'category', 'added_at')) for item in items):
        raise ValueError(f'Invalid favorites item: {path}')
    if len({(item['kind'], item['key']) for item in items}) != len(items):
        raise ValueError(f'Duplicate favorites: {path}')
    return items


def _resolve(kind, key, home, *, remove=False):
    if kind not in KINDS or not isinstance(key, str) or not key.strip():
        raise ValueError('Favorite kind must be a supported item type; key must be nonempty')
    key = key.strip()
    if kind == 'project':
        path = Path(key).expanduser().resolve(strict=not remove)
        if not remove and not path.is_dir():
            raise ValueError('Favorite project must be an existing directory')
        return os.path.normcase(str(path)), path.name
    if kind not in {'project', 'resource'}:
        if not remove and key not in _capabilities(kind):
            raise ValueError(f'Unknown {kind}: {key}')
        return key, key
    catalog = read_catalog(home)
    match = next((item for item in catalog if item.get('id') == key), None)
    if match:
        key = match['url']
    if sensitive_url_reason(key):
        raise ValueError('Resource URL cannot contain private account data')
    key = redact_url(key)
    if urlsplit(key).username or urlsplit(key).password:
        raise ValueError('Resource URL cannot contain credentials')
    key = canonical_url(key)
    parts = urlsplit(key)
    if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username or parts.password:
        raise ValueError('Resource key must be a catalog ID or HTTP(S) URL')
    match = next((item for item in catalog if canonical_url(item.get('url')) == key), None)
    return key, (match.get('title') or key) if match else key


def _write(home, items):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix='.favorites-', suffix='.tmp', dir=home)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump({'version': 1, 'items': items}, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, home / 'favorites.json')
    finally:
        Path(temporary).unlink(missing_ok=True)


def set_favorite(home, kind, key, *, category=None, remove=False):
    canonical, title = _resolve(kind, key, home, remove=remove)
    if category is not None and (not category.strip() or len(category) > 80):
        raise ValueError('Category must contain 1 to 80 characters')
    with catalog_write_lock(home):
        items = read_favorites(home)
        current = next((item for item in items if item['kind'] == kind and item['key'] == canonical), None)
        if remove:
            if current is None:
                return False, None
            items.remove(current)
            _write(home, items)
            return True, current
        if current is not None:
            if category is None or current['category'] == category.strip():
                return False, current
            current['category'] = category.strip()
            _write(home, items)
            return True, current
        item = {'kind': kind, 'key': canonical, 'title': title,
                'category': category.strip() if category else kind + 's', 'added_at': now()}
        items.append(item)
        _write(home, items)
        return True, item


def list_favorites(home, *, kind=None, category=None, sort='title'):
    if kind is not None and kind not in KINDS:
        raise ValueError(f'Unknown favorite kind: {kind}')
    if sort not in {'title', 'added'}:
        raise ValueError(f'Unknown favorites sort: {sort}')
    items = [item for item in read_favorites(home)
             if (kind is None or item['kind'] == kind)
             and (category is None or item['category'].casefold() == category.casefold())]
    if sort == 'added':
        return sorted(items, key=lambda item: (item['added_at'], item['kind'], item['key']), reverse=True)
    return sorted(items, key=lambda item: (item['title'].casefold(), item['kind'], item['key']))


def open_favorite(home, kind, key, *, launch=None):
    canonical, _ = _resolve(kind, key, home, remove=True)
    if not any(item['kind'] == kind and item['key'] == canonical for item in read_favorites(home)):
        raise ValueError(f'Favorite not found: {kind} {key}')
    if kind == 'resource':
        target = canonical
    elif kind == 'project':
        target = Path(canonical)
    else:
        entries = _capabilities(kind)
        if canonical not in entries:
            raise ValueError(f'Favorite {kind} no longer exists: {canonical}')
        if kind == 'skill':
            target = entries[canonical] / 'SKILL.md'
        elif kind == 'agent':
            target = entries[canonical]
        elif kind == 'profile':
            target = CAPABILITIES / 'profiles' / f'{canonical}.json'
        elif kind == 'mcp':
            url = entries[canonical].get('url')
            target = url if isinstance(url, str) and urlsplit(url).scheme in {'http', 'https'} else CAPABILITIES / 'mcp' / 'catalog.json'
        else:
            target = CAPABILITIES / f'{kind}s' / 'catalog.json'
    if isinstance(target, Path):
        if not target.exists():
            raise ValueError(f'Favorite target is missing: {target}')
        target = target.resolve().as_uri()
    if not (launch or webbrowser.open)(target):
        raise RuntimeError(f'No application opened: {target}')
    return target
