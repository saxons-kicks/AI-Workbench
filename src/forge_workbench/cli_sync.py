"""CLI handlers for sync, report, favorite, attach, search and docs."""
from __future__ import annotations

import json
import sys
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from .core import (attach, browser_html_export, canonical_url, catalog_metadata, catalog_write_lock,
                   chromelike_bookmarks, github_stars, html_export_source, json_read, last_new_batch, merged_index,
                   new_since, now, read_catalog, record_sync, sanitize_resources, save_catalog)


def run_sync(args, home, *, detect_browsers, load_github, refresh_report):
    has_source = bool(args.browser_auto or args.browser_json or args.html or args.stars_json or args.github)
    if args.status:
        if has_source or args.show_new or args.dry_run:
            raise ValueError('--status runs on its own')
        records = catalog_metadata(home).get('sync_sources', {})
        for name, stats in sorted(records.items()):
            print(f"{name}: last successful import {stats['last_success']} ({stats['seen']} seen, {stats['new']} new)")
        if not records:
            print('No recorded source status. Run a sync to populate it.')
        return 0
    if not has_source:
        if args.show_new:
            since, batch = last_new_batch(read_catalog(home), catalog_metadata(home))
            if not batch:
                print('No new resources recorded in any earlier sync.')
                return 0
            for item in batch:
                print(f'+ {item.get("title") or item["url"]} <{item["url"]}>')
            print(f'{len(batch)} resources added in the most recent sync that added items ({since})')
            return 0
        print('Specify a source: forge-workbench sync --browser-auto --github (or --show-new to list the last batch)')
        return 2

    loaded = {}
    synced_item_sources = set()
    incomplete = False

    def load(name, reader, *reader_args, item_source=None):
        nonlocal incomplete
        try:
            items, dropped = sanitize_resources(reader(*reader_args))
        except (OSError, ValueError, RuntimeError) as error:
            incomplete = True
            print(f'{name}: failed: {error}', file=sys.stderr)
        else:
            previous, previous_dropped = loaded.get(name, ([], 0))
            previous.extend(items)
            loaded[name] = previous, previous_dropped + dropped
            if item_source:
                synced_item_sources.add(item_source)
            for item in items:
                if item.get('source'):
                    synced_item_sources.add(item['source'])

    if args.browser_auto:
        try:
            sources = detect_browsers()
        except OSError as error:
            incomplete = True
            sources = []
            print(f'browser-auto: failed: {error}', file=sys.stderr)
        else:
            print(f'Browser profiles found: {len(sources)}')
            if not sources:
                incomplete = True
                print('browser-auto: unavailable. Supply --browser-json or an HTML export with --html.', file=sys.stderr)
        for browser, profile, path in sources:
            src_name = f'browser:{browser}:{profile}'
            load(src_name, chromelike_bookmarks, path, browser, profile, item_source=src_name)
    for path in args.browser_json:
        load('browser-json', chromelike_bookmarks, path, 'manual', path.parent.name)
    for path in args.html:
        # Each export file is its own source, so syncing b.html never marks a.html items historical.
        load('html', browser_html_export, path, item_source=html_export_source(path))
    for path in args.stars_json:
        load('stars-json', lambda path: github_stars(json_read(path)), path)
    if args.github:
        print('github: loading starred repositories...', flush=True)
        load('github', load_github, item_source='github:starred')
    if not loaded:
        return 2

    with (nullcontext() if args.dry_run else catalog_write_lock(home)):
        old = read_catalog(home)
        meta = catalog_metadata(home)
        old_urls = {canonical_url(item['url']) for item in old}
        incoming, source_stats = [], dict(meta.get('sync_sources', {}))
        stamp = now()
        for name, (items, dropped) in loaded.items():
            incoming.extend(items)
            urls = {canonical_url(item['url']) for item in items} - {''}
            source_stats[name] = {'last_success': stamp, 'seen': len(urls), 'new': len(urls - old_urls)}
            print(f'{name}: {len(urls)} seen, {source_stats[name]["new"]} new')
            if dropped:
                print(f'{name}: skipped {dropped} account-specific or oversized URLs')
        merged = merged_index(old, incoming, seen_at=stamp,
                              synced_sources=synced_item_sources if synced_item_sources else None)
        fresh = [item for item in merged if item.get('canonical_url') not in old_urls]
        print(f'Imported {len(incoming)} resources, {len(merged)} unique ({len(fresh)} new)')
        if args.show_new:
            for item in fresh:
                print(f'+ {item.get("title") or item["url"]} <{item["url"]}>')
            if not fresh:
                print('No new resources in this sync; run forge-workbench sync --show-new without sources to list the previous batch.')
        if args.dry_run:
            print('Preview only.')
        else:
            history = record_sync(meta, stamp, len(fresh))
            path = save_catalog(merged, home, last_sync=stamp, sync_history=history, sync_sources=source_stats)
            print(f'Private catalog saved: {path}')
    if not args.dry_run:
        refresh_report(home)
        try:
            from .semantic import refresh_existing_index
            refresh_existing_index(home, sources=('catalog',))
        except (OSError, ValueError) as error:
            print(f'Search index refresh failed: {error}', file=sys.stderr)
    return 1 if incomplete else 0


def run_favorite(args, home, *, refresh_report):
    from .favorites import list_favorites, open_favorite, set_favorite

    if args.favorite_action == 'list':
        items = list_favorites(home, kind=args.kind, category=args.category, sort=args.sort)
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            for item in items:
                print(f'{item["kind"]}: {item["title"]} <{item["key"]}> [{item["category"]}]')
            print(f'{len(items)} favorites')
        return 0
    if args.favorite_action == 'open':
        print(f'Opened: {open_favorite(home, args.kind, args.key)}')
        return 0
    changed, item = set_favorite(home, args.kind, args.key,
                                 category=getattr(args, 'category', None),
                                 remove=args.favorite_action == 'remove')
    print(('Removed' if args.favorite_action == 'remove' else 'Saved') if changed else 'No change',
          f'{args.kind} favorite: {item["title"] if item else args.key}')
    if changed:
        refresh_report(home)
    return 0


def run_report(args, home, *, write_html_report):
    items = read_catalog(home)
    if args.html is not None:
        target = home / 'catalog.html' if args.html is True else Path(args.html)
        write_html_report(home, target)
        print(f'HTML report written: {target}')
        return 0
    if args.since:
        if args.since == 'last':
            since, fresh = last_new_batch(items, catalog_metadata(home))
        else:
            since = args.since
            fresh = new_since(items, since) if since else []
        if not since:
            print('No recorded sync yet; run forge-workbench sync first.')
            return 2
        for item in fresh:
            print(f'+ {item.get("title") or item["url"]} <{item["url"]}> ({", ".join(item.get("categories", []))})')
        print(f'{len(fresh)} resources first seen since {since}')
        if not fresh:
            print('Hint: 0 new resources; use forge-workbench sync --show-new to list the last batch that added items.')
        return 0
    source_counts = Counter(k for x in items for k in x.get('sources', []))
    categories = Counter(k for x in items for k in x.get('categories', []))
    print(f'Catalog: {len(items)} unique resources | review: {sum(bool(x.get("review_needed")) for x in items)}')
    print('Sources:', dict(source_counts.most_common()))
    print('Categories:', dict(categories.most_common()))
    return 0


def run_attach(args, home):
    if args.limit < 1:
        print('Limit must be >= 1')
        return 2
    result = attach(args.project, read_catalog(home), profiles=args.profile or None,
                    limit=args.limit, dry_run=args.dry_run)
    print(f'Profiles: {", ".join(result["plan"]["profiles"])}')
    print(f'Catalog references: {len(result["plan"]["resources"])}')
    print('Preview only' if args.dry_run else 'Attached to private .ai-workbench/ directory')
    if args.dry_run:
        print(result['markdown'])
    return 0


def run_search(args, home):
    from .semantic import search_index
    proj = args.project or (Path.cwd() if args.source == 'handoffs' else None)
    result = search_index(args.query, home=home, source=args.source, project=proj,
                          limit=args.limit, reindex=args.reindex)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f'Search ({result["mode"]}): {len(result["results"])} result(s)')
        for row in result['results']:
            tags = f' [{", ".join(row["tags"][:4])}]' if row['tags'] else ''
            print(f'- {row["title"]} <{row["url"]}>{tags}')
    return 0


def run_docs(args, home):
    from .doc_index import add_doc_roots, extract_documents, list_doc_roots, remove_doc_roots
    if args.docs_action == 'list':
        result = {'roots': list_doc_roots(home)}
    elif args.docs_action == 'remove':
        result = remove_doc_roots(args.paths, home=home)
    else:
        result = add_doc_roots(args.paths, home=home)
        skipped = []
        docs = extract_documents(list(result.get('added', [])) + list(result.get('existing', [])), skipped=skipped)
        result = {**result, 'extractable': len(docs), 'skipped': skipped,
                  'next': 'forge-workbench search --reindex <query>'}
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0
