"""Local-first hybrid search (SQLite FTS5 BM25 + optional sqlite-vec / FastEmbed).

Works out-of-the-box with Python stdlib ``sqlite3`` FTS5. When the optional
``[semantic]`` dependencies (``sqlite-vec``, ``fastembed``) are installed,
semantic vector search is fused with FTS5 using Reciprocal Rank Fusion (RRF).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import struct
from pathlib import Path

from .core import canonical_url, prepare_private_home, read_catalog
from .references import CATALOG_PATH, effective_references, local_references_path

INDEX_SCHEMA_VERSION = '2'
ALL_SOURCES = ('catalog', 'references', 'skills', 'docs', 'handoffs')


def semantic_capabilities():
    """Report whether optional vector/embedding packages are installed."""
    has_vec = has_embed = False
    try:
        import sqlite_vec  # noqa: F401
        has_vec = True
    except ImportError:
        pass
    try:
        import fastembed  # noqa: F401
        has_embed = True
    except ImportError:
        pass
    return {'fts5': True, 'sqlite_vec': has_vec, 'fastembed': has_embed,
            'hybrid_ready': has_vec and has_embed}


def _stat_sig(path):
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return 'missing'
    return f'{st.st_mtime_ns}:{st.st_size}'


def _source_fingerprint(source, home, project=None):
    home = Path(home)
    if source == 'catalog':
        return _stat_sig(home / 'catalog.json')
    if source == 'references':
        return f'{_stat_sig(CATALOG_PATH)}|{_stat_sig(local_references_path(home))}'
    if source == 'skills':
        from .workbench import registry
        parts = []
        for name, directory in sorted(registry()['skills'].items()):
            parts.append(f'{name}:{_stat_sig(Path(directory) / "SKILL.md")}')
        return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:24]
    if source == 'docs':
        from .doc_index import list_doc_roots
        roots = list_doc_roots(home)
        parts = [_stat_sig(home / 'docs.json')]
        for root in roots:
            p = Path(root)
            parts.append(f'{p}:{_stat_sig(p)}')
            if p.is_dir():
                for child in sorted(p.rglob('*'))[:200]:
                    if child.is_file():
                        parts.append(f'{child.name}:{_stat_sig(child)}')
        return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:24]
    if source == 'handoffs':
        if project is None:
            return 'none'
        state_file = Path(project).expanduser().resolve() / '.ai-workbench' / 'state.json'
        return f'{state_file}:{_stat_sig(state_file)}'
    return 'unknown'


def _collect_documents(home=None, source='all', project=None):
    home = prepare_private_home() if home is None else home
    docs = []
    if source in ('all', 'catalog'):
        for item in read_catalog(home):
            docs.append({
                'key': f'cat:{item.get("id") or item.get("url", "")}',
                'source': 'catalog',
                'title': item.get('title') or item.get('url', ''),
                'url': item.get('url', ''),
                'tags': ' '.join(item.get('categories', []) + (item.get('topics') or [])),
                'body': item.get('description') or '',
            })
    if source in ('all', 'references'):
        for key, ref in effective_references(home=home).get('references', {}).items():
            docs.append({
                'key': f'ref:{key}',
                'source': 'references',
                'title': ref.get('title', ''),
                'url': ref.get('url', ''),
                'tags': ' '.join([ref.get('category', ''), ref.get('kind', '')] + ref.get('areas', [])),
                'body': ' '.join([ref.get('description', '')] + ref.get('risk', [])),
            })
    if source in ('all', 'skills'):
        from .workbench import registry
        for name, directory in sorted(registry()['skills'].items()):
            skill_md = Path(directory) / 'SKILL.md'
            text = skill_md.read_text(encoding='utf-8', errors='replace')[:2000]
            docs.append({
                'key': f'skill:{name}',
                'source': 'skills',
                'title': name,
                'url': skill_md.as_uri(),
                'tags': f'skill {directory.parent.name}',
                'body': text,
            })
    if source in ('all', 'handoffs') and project is not None:
        root = Path(project).expanduser().resolve() / '.ai-workbench'
        state_file = root / 'state.json'
        if state_file.is_file():
            try:
                state = json.loads(state_file.read_text(encoding='utf-8'))
                for kind in ('decisions', 'rejections', 'hypotheses', 'tasks'):
                    for rec in state.get(kind, []) or []:
                        if not isinstance(rec, dict) or not rec.get('id'):
                            continue
                        text = rec.get('text') or rec.get('title') or ''
                        extra = rec.get('rationale') or rec.get('evidence') or ''
                        docs.append({
                            'key': f'handoff:{kind}:{rec["id"]}',
                            'source': 'handoffs',
                            'title': f'{rec["id"]}: {text[:80]}',
                            'url': state_file.as_uri(),
                            'tags': f'handoff {kind[:-1]} {rec.get("status", "")}'.strip(),
                            'body': f'{text} {extra}'.strip(),
                        })
            except (OSError, ValueError):
                pass
    if source in ('all', 'docs'):
        from .doc_index import collect_registered_documents
        seen = {d['key'] for d in docs}
        for doc in collect_registered_documents(home):
            if doc['key'] not in seen:
                seen.add(doc['key'])
                docs.append(doc)
    return docs


def _fts_tokens(query):
    raw = re.findall(r'\w+', str(query or ''), flags=re.UNICODE)
    return [t for t in raw if t.strip('_')][:12]


def _fts_query(query, *, operator='AND'):
    tokens = _fts_tokens(query)
    if not tokens:
        return ''
    return f' {operator} '.join(f'"{t}"*' for t in tokens)


def _serialize(vec):
    floats = [float(x) for x in vec]
    return struct.pack(f'{len(floats)}f', *floats)


def _open_db(db_path, *, enable_vec=False):
    conn = sqlite3.connect(str(db_path))
    if enable_vec:
        import sqlite_vec
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    return conn


def _create_schema(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS docs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_key TEXT UNIQUE NOT NULL,
            source TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            tags TEXT NOT NULL,
            body TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
            title, tags, body, content='docs', content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );
        CREATE TRIGGER IF NOT EXISTS docs_ai AFTER INSERT ON docs BEGIN
            INSERT INTO docs_fts(rowid, title, tags, body)
            VALUES (new.id, new.title, new.tags, new.body);
        END;
        CREATE TRIGGER IF NOT EXISTS docs_ad AFTER DELETE ON docs BEGIN
            INSERT INTO docs_fts(docs_fts, rowid, title, tags, body)
            VALUES('delete', old.id, old.title, old.tags, old.body);
        END;
        CREATE TRIGGER IF NOT EXISTS docs_au AFTER UPDATE ON docs BEGIN
            INSERT INTO docs_fts(docs_fts, rowid, title, tags, body)
            VALUES('delete', old.id, old.title, old.tags, old.body);
            INSERT INTO docs_fts(rowid, title, tags, body)
            VALUES (new.id, new.title, new.tags, new.body);
        END;
    """)


def _schema_is_current(conn):
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if not has_meta:
        return False
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    return bool(row and row[0] == INDEX_SCHEMA_VERSION)


def _reset_tables(conn):
    conn.executescript("""
        DROP TRIGGER IF EXISTS docs_ai;
        DROP TRIGGER IF EXISTS docs_ad;
        DROP TRIGGER IF EXISTS docs_au;
        DROP TABLE IF EXISTS docs_vec;
        DROP TABLE IF EXISTS docs_fts;
        DROP TABLE IF EXISTS docs;
        DROP TABLE IF EXISTS meta;
    """)
    _create_schema(conn)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                 (INDEX_SCHEMA_VERSION,))


def _rebuild_vectors(conn):
    from fastembed import TextEmbedding
    conn.execute('DROP TABLE IF EXISTS docs_vec')
    rows = conn.execute('SELECT id, title, tags, body FROM docs ORDER BY id').fetchall()
    if not rows:
        return
    model = TextEmbedding()
    texts = [f'{r[1]} {r[2]} {r[3]}'.strip() for r in rows]
    embeddings = list(model.embed(texts))
    dim = len(embeddings[0])
    conn.execute(f'CREATE VIRTUAL TABLE docs_vec USING vec0(rowid INTEGER PRIMARY KEY, embedding float[{dim}])')
    for row, emb in zip(rows, embeddings, strict=True):
        conn.execute('INSERT INTO docs_vec(rowid, embedding) VALUES (?, ?)', (row[0], _serialize(emb)))


def build_index(home=None, *, source='all', project=None, use_vectors=None):
    """Build or update ``<home>/catalog.db`` from local catalog, references, skills and handoffs."""
    home = prepare_private_home() if home is None else Path(home)
    home.mkdir(parents=True, exist_ok=True)
    db_path = home / 'catalog.db'
    caps = semantic_capabilities()
    vectors = caps['hybrid_ready'] if use_vectors is None else (use_vectors and caps['hybrid_ready'])
    docs = _collect_documents(home, source=source, project=project)

    conn = _open_db(db_path, enable_vec=vectors)
    try:
        full_reset = source == 'all' or not _schema_is_current(conn)
        if full_reset:
            _reset_tables(conn)
        else:
            conn.execute('DELETE FROM docs WHERE source = ?', (source,))
        for doc in docs:
            conn.execute(
                'INSERT OR REPLACE INTO docs(doc_key, source, title, url, tags, body) VALUES (?, ?, ?, ?, ?, ?)',
                (doc['key'], doc['source'], doc['title'], doc['url'], doc['tags'], doc['body']),
            )
        updated_sources = ALL_SOURCES if source == 'all' else (source,)
        for src in updated_sources:
            conn.execute(
                'INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)',
                (f'fp:{src}', _source_fingerprint(src, home, project=project)),
            )
        if vectors:
            _rebuild_vectors(conn)
        conn.commit()
    finally:
        conn.close()
    return {'db': str(db_path), 'indexed': len(docs), 'mode': 'hybrid' if vectors else 'fts5'}


def _stale_sources(db_path, home, *, source='all', project=None):
    if not db_path.is_file():
        return ['all']
    conn = _open_db(db_path, enable_vec=False)
    try:
        if not _schema_is_current(conn):
            return ['all']
        meta = dict(conn.execute('SELECT key, value FROM meta').fetchall())
    except sqlite3.DatabaseError:
        return ['all']
    finally:
        conn.close()
    targets = ALL_SOURCES if source == 'all' else (source,)
    stale = []
    for src in targets:
        if src == 'handoffs' and project is None:
            continue
        expected = _source_fingerprint(src, home, project=project)
        if meta.get(f'fp:{src}') != expected:
            stale.append(src)
    return stale


def refresh_existing_index(home=None, *, sources=None, project=None):
    """Incrementally refresh an existing ``<home>/catalog.db`` if present; no-op otherwise."""
    home = prepare_private_home() if home is None else Path(home)
    db_path = home / 'catalog.db'
    if not db_path.is_file():
        return None
    targets = tuple(sources) if sources else ('catalog', 'references')
    total = 0
    for src in targets:
        info = build_index(home, source=src, project=project)
        total += info['indexed']
    return {'db': str(db_path), 'indexed': total, 'sources': list(targets)}


def _deduplicate_rows(rows, *, limit):
    merged = []
    by_url = {}
    for row in rows:
        doc_key, src, title, url, tags_str, score = row
        tags = tags_str.split()
        norm = canonical_url(url) if str(url or '').startswith(('http://', 'https://')) else ''
        if norm and norm in by_url:
            existing = by_url[norm]
            if src not in existing['sources']:
                existing['sources'].append(src)
            seen_tags = set(existing['tags'])
            for tag in tags:
                if tag not in seen_tags:
                    seen_tags.add(tag)
                    existing['tags'].append(tag)
            continue
        entry = {
            'id': doc_key,
            'source': src,
            'sources': [src],
            'title': title,
            'url': url,
            'tags': list(dict.fromkeys(tags)),
            'score': round(float(score), 4),
        }
        if norm:
            by_url[norm] = entry
        merged.append(entry)
        if len(merged) >= limit:
            break
    return merged


def search_index(query, *, home=None, source='all', project=None, limit=10, reindex=False):
    """Search local catalog, references, skills and handoffs using hybrid RRF or FTS5 BM25 fallback."""
    home = prepare_private_home() if home is None else Path(home)
    db_path = home / 'catalog.db'
    build_info = None
    if reindex:
        if not db_path.is_file():
            build_info = build_index(home, source='all', project=project)
        else:
            build_info = build_index(home, source=source, project=project)
    else:
        stale = _stale_sources(db_path, home, source=source, project=project)
        if stale == ['all']:
            build_info = build_index(home, source='all', project=project)
        elif stale:
            for src in stale:
                build_info = build_index(home, source=src, project=project)

    tokens = _fts_tokens(query)
    fts_and = _fts_query(query, operator='AND')
    fts_or = _fts_query(query, operator='OR')
    if not fts_and:
        return {'query': query, 'mode': 'empty', 'reindexed': build_info is not None, 'results': []}

    caps = semantic_capabilities()
    conn = _open_db(db_path, enable_vec=caps['hybrid_ready'])
    fetch_limit = max(limit * 4, 20)
    try:
        has_vec_table = bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs_vec'"
        ).fetchone())
        use_hybrid = caps['hybrid_ready'] and has_vec_table
        source_filter = '' if source == 'all' else 'AND d.source = ?'
        params_tail = (source,) if source != 'all' else ()

        if use_hybrid:
            from fastembed import TextEmbedding
            q_vec = next(iter(TextEmbedding().embed([query])))
            sql = f"""
                WITH fts_res AS (
                    SELECT rowid, ROW_NUMBER() OVER (ORDER BY rank) AS r
                    FROM docs_fts WHERE docs_fts MATCH ? LIMIT ?
                ),
                vec_res AS (
                    SELECT rowid, ROW_NUMBER() OVER (ORDER BY distance) AS r
                    FROM docs_vec WHERE embedding MATCH ? AND k = ?
                ),
                fused AS (
                    SELECT COALESCE(f.rowid, v.rowid) AS rowid,
                           COALESCE(1.0 / (60 + f.r), 0.0) + COALESCE(1.0 / (60 + v.r), 0.0) AS score
                    FROM fts_res f FULL OUTER JOIN vec_res v ON f.rowid = v.rowid
                )
                SELECT d.doc_key, d.source, d.title, d.url, d.tags, fused.score
                FROM fused JOIN docs d ON d.id = fused.rowid
                WHERE 1=1 {source_filter}
                ORDER BY fused.score DESC LIMIT ?
            """
            rows = conn.execute(sql, (fts_or, fetch_limit, _serialize(q_vec), fetch_limit, *params_tail, fetch_limit)).fetchall()
            mode = 'hybrid'
        else:
            sql = f"""
                SELECT d.doc_key, d.source, d.title, d.url, d.tags, -bm25(docs_fts) AS score
                FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
                WHERE docs_fts MATCH ? {source_filter}
                ORDER BY bm25(docs_fts) LIMIT ?
            """
            rows = conn.execute(sql, (fts_and, *params_tail, fetch_limit)).fetchall()
            if len(tokens) > 1 and len(rows) < fetch_limit:
                seen_keys = {r[0] for r in rows}
                fallback = conn.execute(sql, (fts_or, *params_tail, fetch_limit)).fetchall()
                for row in fallback:
                    if row[0] not in seen_keys:
                        seen_keys.add(row[0])
                        rows.append(row)
            mode = 'fts5'
    finally:
        conn.close()

    if source == 'all':
        results = _deduplicate_rows(rows, limit=limit)
    else:
        results = [
            {'id': r[0], 'source': r[1], 'title': r[2], 'url': r[3], 'tags': r[4].split(), 'score': round(float(r[5]), 4)}
            for r in rows[:limit]
        ]

    return {
        'query': query,
        'mode': mode,
        'reindexed': build_info is not None,
        'results': results,
    }
