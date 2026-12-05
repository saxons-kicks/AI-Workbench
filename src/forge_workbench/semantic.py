"""Local-first hybrid search (SQLite FTS5 BM25 + optional sqlite-vec / FastEmbed).

Works out-of-the-box with Python stdlib ``sqlite3`` FTS5. When the optional
``[semantic]`` dependencies (``sqlite-vec``, ``fastembed``) are installed,
semantic vector search is fused with FTS5 using Reciprocal Rank Fusion (RRF).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import struct
import threading
import time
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
        # Same walker and extension filter as the indexer, so .git/node_modules are skipped
        # and every indexable file's (relative path, mtime_ns, size) contributes.
        from .doc_index import iter_indexable_files, list_doc_roots
        digest = hashlib.sha256(_stat_sig(home / 'docs.json').encode('utf-8'))
        for root in list_doc_roots(home):
            p = Path(root)
            digest.update(f'|root:{p}'.encode('utf-8', 'surrogatepass'))
            for child in iter_indexable_files(p):
                try:
                    st = child.stat()
                except OSError:
                    continue
                rel = child.name if child == p else child.relative_to(p).as_posix()
                digest.update(f'|{rel}:{st.st_mtime_ns}:{st.st_size}'.encode('utf-8', 'surrogatepass'))
        return digest.hexdigest()[:24]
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
    """Open the index in autocommit mode (transactions are explicit), WAL, 10s busy timeout."""
    conn = sqlite3.connect(str(db_path), timeout=10, isolation_level=None)
    try:
        conn.execute('PRAGMA busy_timeout = 10000')
        if str(conn.execute('PRAGMA journal_mode').fetchone()[0]).lower() != 'wal':
            try:
                conn.execute('PRAGMA journal_mode = WAL')
            except sqlite3.OperationalError:
                pass  # another connection holds a lock; WAL is set on a later open
        if enable_vec:
            import sqlite_vec
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
    except BaseException:
        conn.close()
        raise
    return conn


def _is_corruption(exc):
    """True for SQLITE_CORRUPT / SQLITE_NOTADB, never for busy/locked errors."""
    code = getattr(exc, 'sqlite_errorcode', None)
    if code is not None:
        return (code & 0xFF) in (11, 26)
    msg = str(exc).lower()
    return 'not a database' in msg or 'malformed' in msg or 'file is encrypted' in msg


def _replace_with_retry(src, dst, *, attempts=20, delay=0.1):
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


def _quarantine_db(db_path):
    """Move a corrupt index (and its sidecar files) aside as ``catalog.db.corrupt-<timestamp>``."""
    db_path = Path(db_path)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    target = db_path.with_name(f'{db_path.name}.corrupt-{stamp}')
    counter = 1
    while target.exists():
        target = db_path.with_name(f'{db_path.name}.corrupt-{stamp}-{counter}')
        counter += 1
    _replace_with_retry(db_path, target)
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = Path(str(db_path) + suffix)
        if sidecar.exists():
            try:
                _replace_with_retry(sidecar, Path(str(target) + suffix))
            except OSError:
                sidecar.unlink(missing_ok=True)
    return str(target)


_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS docs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        doc_key TEXT UNIQUE NOT NULL,
        source TEXT NOT NULL,
        title TEXT NOT NULL,
        url TEXT NOT NULL,
        tags TEXT NOT NULL,
        body TEXT NOT NULL
    )""",
    """CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
        title, tags, body, content='docs', content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )""",
    """CREATE TRIGGER IF NOT EXISTS docs_ai AFTER INSERT ON docs BEGIN
        INSERT INTO docs_fts(rowid, title, tags, body)
        VALUES (new.id, new.title, new.tags, new.body);
    END""",
    """CREATE TRIGGER IF NOT EXISTS docs_ad AFTER DELETE ON docs BEGIN
        INSERT INTO docs_fts(docs_fts, rowid, title, tags, body)
        VALUES('delete', old.id, old.title, old.tags, old.body);
    END""",
    """CREATE TRIGGER IF NOT EXISTS docs_au AFTER UPDATE ON docs BEGIN
        INSERT INTO docs_fts(docs_fts, rowid, title, tags, body)
        VALUES('delete', old.id, old.title, old.tags, old.body);
        INSERT INTO docs_fts(rowid, title, tags, body)
        VALUES (new.id, new.title, new.tags, new.body);
    END""",
)


def _create_schema(conn):
    # Statement-by-statement (never executescript, which would COMMIT the open transaction).
    for statement in _SCHEMA_STATEMENTS:
        conn.execute(statement)


def _schema_is_current(conn):
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if not has_meta:
        return False
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    return bool(row and row[0] == INDEX_SCHEMA_VERSION)


def _reset_tables(conn):
    """Drop and recreate the schema. Must run inside the caller's open transaction."""
    for statement in ('DROP TRIGGER IF EXISTS docs_ai', 'DROP TRIGGER IF EXISTS docs_ad',
                      'DROP TRIGGER IF EXISTS docs_au', 'DROP TABLE IF EXISTS docs_vec',
                      'DROP TABLE IF EXISTS docs_fts', 'DROP TABLE IF EXISTS docs',
                      'DROP TABLE IF EXISTS meta'):
        conn.execute(statement)
    _create_schema(conn)
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                 (INDEX_SCHEMA_VERSION,))


_EMBED_MODEL = None
_EMBED_LOCK = threading.Lock()


def _embedding_model():
    """Process-wide cached FastEmbed model (loading it is expensive)."""
    global _EMBED_MODEL
    with _EMBED_LOCK:
        if _EMBED_MODEL is None:
            from fastembed import TextEmbedding
            _EMBED_MODEL = TextEmbedding()
        return _EMBED_MODEL


def _rebuild_vectors(conn):
    conn.execute('DROP TABLE IF EXISTS docs_vec')
    rows = conn.execute('SELECT id, title, tags, body FROM docs ORDER BY id').fetchall()
    if not rows:
        return
    model = _embedding_model()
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
    recovered = None
    try:
        _write_index(db_path, home, docs, source=source, project=project, vectors=vectors)
    except sqlite3.DatabaseError as exc:
        if not _is_corruption(exc):
            raise
        recovered = _quarantine_db(db_path)
        if source != 'all':
            source = 'all'
            docs = _collect_documents(home, source='all', project=project)
        _write_index(db_path, home, docs, source='all', project=project, vectors=vectors)
    info = {'db': str(db_path), 'indexed': len(docs), 'mode': 'hybrid' if vectors else 'fts5'}
    if recovered:
        info['recovered_from'] = recovered
    return info


def _write_index(db_path, home, docs, *, source, project, vectors):
    """Reset/refresh the index in ONE explicit transaction so concurrent readers never see
    a half-built schema (WAL readers keep their snapshot until COMMIT)."""
    conn = _open_db(db_path, enable_vec=vectors)
    try:
        conn.execute('BEGIN IMMEDIATE')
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
            conn.execute('COMMIT')
        except BaseException:
            if conn.in_transaction:
                try:
                    conn.execute('ROLLBACK')
                except sqlite3.Error:
                    pass
            raise
    finally:
        conn.close()


def _stale_sources(db_path, home, *, source='all', project=None):
    if not db_path.is_file():
        return ['all']
    try:
        conn = _open_db(db_path, enable_vec=False)
    except sqlite3.DatabaseError:
        return ['all']  # unreadable/corrupt: build_index quarantines and rebuilds it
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


def _knn_k(source, fetch_limit):
    # The vector KNN cannot filter by source itself; over-fetch, then filter in SQL.
    return fetch_limit if source == 'all' else fetch_limit * 5


def _hybrid_rows(conn, fts_query, q_blob, *, source, fetch_limit):
    """RRF fusion of FTS5 and vector ranks.

    Uses UNION ALL + GROUP BY instead of FULL OUTER JOIN (SQLite >= 3.39 only), and applies
    the source filter inside both candidate sets before ranking and fusion.
    """
    src_filter = '' if source == 'all' else 'AND d.source = ?'
    src_params = () if source == 'all' else (source,)
    sql = f"""
        WITH fts_res AS (
            SELECT rowid, ROW_NUMBER() OVER (ORDER BY score) AS r FROM (
                SELECT docs_fts.rowid AS rowid, bm25(docs_fts) AS score
                FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid
                WHERE docs_fts MATCH ? {src_filter}
                ORDER BY score LIMIT ?
            )
        ),
        vec_res AS (
            SELECT rowid, ROW_NUMBER() OVER (ORDER BY distance) AS r FROM (
                SELECT knn.rowid AS rowid, knn.distance AS distance
                FROM (SELECT rowid, distance FROM docs_vec WHERE embedding MATCH ? AND k = ?) AS knn
                JOIN docs d ON d.id = knn.rowid
                WHERE 1=1 {src_filter}
                ORDER BY knn.distance LIMIT ?
            )
        ),
        fused AS (
            SELECT rowid, SUM(1.0 / (60 + r)) AS score FROM (
                SELECT rowid, r FROM fts_res
                UNION ALL
                SELECT rowid, r FROM vec_res
            ) GROUP BY rowid
        )
        SELECT d.doc_key, d.source, d.title, d.url, d.tags, fused.score
        FROM fused JOIN docs d ON d.id = fused.rowid
        ORDER BY fused.score DESC, d.id LIMIT ?
    """
    params = (fts_query, *src_params, fetch_limit,
              q_blob, _knn_k(source, fetch_limit), *src_params, fetch_limit,
              fetch_limit)
    return conn.execute(sql, params).fetchall()


def _query_rows(db_path, query, *, source, limit):
    tokens = _fts_tokens(query)
    fts_and = _fts_query(query, operator='AND')
    fts_or = _fts_query(query, operator='OR')
    caps = semantic_capabilities()
    conn = _open_db(db_path, enable_vec=caps['hybrid_ready'])
    fetch_limit = max(limit * 4, 20)
    try:
        has_vec_table = bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='docs_vec'"
        ).fetchone())
        if caps['hybrid_ready'] and has_vec_table:
            q_vec = next(iter(_embedding_model().embed([query])))
            return _hybrid_rows(conn, fts_or, _serialize(q_vec), source=source, fetch_limit=fetch_limit), 'hybrid'
        source_filter = '' if source == 'all' else 'AND d.source = ?'
        params_tail = (source,) if source != 'all' else ()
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
        return rows, 'fts5'
    finally:
        conn.close()


def _ensure_index(db_path, home, *, source, project, reindex):
    if reindex:
        return build_index(home, source='all' if not db_path.is_file() else source, project=project)
    build_info = None
    stale = _stale_sources(db_path, home, source=source, project=project)
    if stale == ['all']:
        build_info = build_index(home, source='all', project=project)
    elif stale:
        for src in stale:
            build_info = build_index(home, source=src, project=project)
    return build_info


def search_index(query, *, home=None, source='all', project=None, limit=10, reindex=False):
    """Search local catalog, references, skills and handoffs using hybrid RRF or FTS5 BM25 fallback."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError(f'limit must be an integer >= 1 (got {limit!r})')
    home = prepare_private_home() if home is None else Path(home)
    db_path = home / 'catalog.db'
    try:
        build_info = _ensure_index(db_path, home, source=source, project=project, reindex=reindex)
        if not _fts_query(query):
            return {'query': query, 'mode': 'empty', 'reindexed': build_info is not None, 'results': []}
        try:
            rows, mode = _query_rows(db_path, query, source=source, limit=limit)
        except sqlite3.DatabaseError as exc:
            if not _is_corruption(exc):
                raise
            build_info = build_index(home, source='all', project=project)
            rows, mode = _query_rows(db_path, query, source=source, limit=limit)
    except sqlite3.Error as exc:
        raise RuntimeError(f'Search index error ({db_path}): {exc}. '
                           'Retry, or rebuild with `forge-workbench search --reindex`.') from exc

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