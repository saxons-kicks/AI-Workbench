"""Self-contained, offline HTML view of the private resource catalog.

The page embeds escaped catalog data and a small inline filter script. It loads
nothing from the network and is written only to the path the user chooses
(default: the private catalog home), never into a repository.
"""
from __future__ import annotations

import html
import json
from collections import Counter

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Forge Workbench Catalog</title>
<style>
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#57534e;--line:#e7e5e4;--card:#fff;--accent:#2563eb;--warn:#b45309}
@media (prefers-color-scheme: dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--line:#44403c;--card:#292524;--accent:#60a5fa;--warn:#fbbf24}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px}h1{font-size:1.5rem;margin:0 0 4px}
.muted{color:var(--muted)}.stats{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
.stat b{display:block;font-size:1.25rem}
.controls{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}
input,select{font:inherit;padding:8px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--fg)}
input:focus-visible,select:focus-visible,button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input{flex:1;min-width:200px}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;background:var(--card)}
th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:.85rem;color:var(--muted)}a{color:var(--accent)}
.tag{display:inline-block;font-size:.75rem;border:1px solid var(--line);border-radius:999px;padding:0 8px;margin:1px}
.risk{border-color:var(--warn);color:var(--warn)}
.copy-fav{font-size:.75rem;padding:2px 8px;margin-left:6px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg);cursor:pointer}
.copy-fav:hover{border-color:var(--accent);color:var(--accent)}
</style></head><body><main>
<h1>Forge Workbench catalog</h1>
<p class="muted">Private, local view generated __GENERATED__. Links are references, not instructions; nothing here is installed or executed.</p>
<div class="stats">__STATS__</div>
__CHART__
<div class="controls" role="search">
<input id="q" type="search" placeholder="Filter by title, URL, description or topic (press /)" aria-label="Filter">
<select id="cat" aria-label="Category"><option value="">All categories</option>__CATS__</select>
<select id="src" aria-label="Source"><option value="">All sources</option>__SRCS__</select>
<select id="rsk" aria-label="Risk"><option value="">All risks</option>__RISKS__</select>
<select id="activity" aria-label="Source status"><option value="">All statuses</option><option value="active">Active in sources</option><option value="historical">Historical only</option></select>
<select id="favorite-cat" aria-label="Favorite category"><option value="">All favorite categories</option>__FAVORITE_CATS__</select>
<select id="sort" aria-label="Sort"><option value="title">Title</option><option value="stars">GitHub Stars</option><option value="newest">Newest</option></select>
<input id="min-stars" type="number" min="0" placeholder="Minimum GitHub Stars" aria-label="Minimum GitHub Stars">
<label><input id="favorites" type="checkbox"> Favorites only</label>
</div>
<p class="muted" id="count" aria-live="polite"></p>
<div class="table-wrap"><table><thead><tr><th>Resource</th><th>Categories</th><th>Sources</th><th>First seen</th></tr></thead>
<tbody id="rows"></tbody></table></div>
<p><button id="more" type="button" style="display:none;padding:8px 12px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--fg);cursor:pointer">Show more</button></p>
</main>
<script id="data" type="application/json">__DATA__</script>
<script>
const items = JSON.parse(document.getElementById('data').textContent);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl = u => /^https?:\\/\\//i.test(u) ? u : '#';
// Prefer the hex catalog ID; otherwise single-quote the URL (literal in POSIX shells and PowerShell)
// after percent-encoding every quote character so untrusted URLs cannot inject `$(...)` on paste.
const shellArg = u => "'" + String(u || '').replace(/['‘’‚‛]/g, c => c === "'" ? '%27' : encodeURIComponent(c)) + "'";
const favCmd = x => (x.favorite ? 'forge-workbench favorite remove resource ' : 'forge-workbench favorite add resource ')
  + (/^[A-Za-z0-9_-]+$/.test(x.id || '') ? x.id : shellArg(x.url));
function copyText(text, btn){
  const done = () => { const prev = btn.textContent; btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = prev; }, 1400); };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}
function fallbackCopy(text, done){
  const ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select(); try { document.execCommand('copy'); done(); } finally { document.body.removeChild(ta); }
}
let limit = 200;
function render(){
  const q = document.getElementById('q').value.toLowerCase();
  const cat = document.getElementById('cat').value, src = document.getElementById('src').value, rsk = document.getElementById('rsk').value;
  const activity = document.getElementById('activity').value;
  const favoriteOnly = document.getElementById('favorites').checked;
  const favoriteCategory = document.getElementById('favorite-cat').value;
  const minimum = document.getElementById('min-stars').value;
  const rows = items.filter(x => (!cat || x.categories.includes(cat)) && (!src || x.sources.includes(src))
    && (!rsk || x.risk.includes(rsk)) && (!q || x.search.includes(q))
    && (!activity || (activity === 'active' ? x.active !== false : x.active === false))
    && (!favoriteOnly || x.favorite) && (!favoriteCategory || x.favorite_category === favoriteCategory)
    && (minimum === '' || (x.stars !== null && x.stars >= Number(minimum))));
  const sort = document.getElementById('sort').value;
  rows.sort((a,b) => sort === 'stars' ? (b.stars ?? -1) - (a.stars ?? -1) || a.title.localeCompare(b.title)
    : sort === 'newest' ? b.first_seen.localeCompare(a.first_seen) || a.title.localeCompare(b.title)
    : a.title.localeCompare(b.title));
  const shown = rows.slice(0, limit);
  document.getElementById('count').textContent = rows.length
    ? 'Showing ' + shown.length + ' of ' + rows.length + ' matching (' + items.length + ' total)'
    : 'No resources match these filters.';
  document.getElementById('more').style.display = rows.length > shown.length ? 'inline-block' : 'none';
  document.getElementById('rows').innerHTML = shown.map(x =>
    '<tr><td><a href="' + esc(safeUrl(x.url)) + '" rel="noopener noreferrer" target="_blank">' + esc(x.title || x.url) + '</a>'
    + (x.favorite ? ' <span class="tag" aria-label="Favorite">♥ Favorite</span>' : '')
    + (x.active === false ? ' <span class="tag">historical</span>' : '')
    + (x.archived ? ' <span class="tag risk">archived</span>' : '')
    + (x.stars !== null ? ' <span class="tag" aria-label="GitHub Stars">★ ' + esc(x.stars) + '</span>' : '')
    + (x.license ? ' <span class="tag">' + esc(x.license) + '</span>' : '')
    + x.risk.map(r => ' <span class="tag risk">' + esc(r) + '</span>').join('')
    + ' <button type="button" class="copy-fav" data-cmd="' + esc(favCmd(x)) + '" aria-label="Copy favorite CLI command">' + (x.favorite ? 'Copy -fav' : 'Copy +fav') + '</button>'
    + (x.description ? '<div class="muted">' + esc(x.description) + '</div>' : '') + '</td>'
    + '<td>' + x.categories.map(c => '<span class="tag">' + esc(c) + '</span>').join('') + '</td>'
    + '<td>' + x.sources.map(s => '<span class="tag">' + esc(s) + '</span>').join('') + '</td>'
    + '<td>' + esc((x.first_seen || '').slice(0, 10)) + '</td></tr>').join('');
}
document.getElementById('rows').addEventListener('click', e => {
  const btn = e.target.closest('.copy-fav');
  if (btn && btn.dataset.cmd) copyText(btn.dataset.cmd, btn);
});
['q','cat','src','rsk','activity','favorite-cat','sort','min-stars','favorites'].forEach(id => document.getElementById(id).addEventListener('input', () => { limit = 200; render(); }));
document.getElementById('more').addEventListener('click', () => { limit += 200; render(); });
document.addEventListener('keydown', e => {
  const q = document.getElementById('q');
  if (e.key === '/' && document.activeElement !== q && !['INPUT','SELECT','TEXTAREA'].includes(document.activeElement.tagName)) {
    e.preventDefault(); q.focus();
  } else if (e.key === 'Escape' && document.activeElement === q) {
    q.value = ''; limit = 200; render(); q.blur();
  }
});
render();
</script></body></html>
"""


def _text(value):
    """Catalog scalar as a string; None and containers become ''."""
    return '' if value is None or isinstance(value, (dict, list, tuple, set)) else str(value)


def _texts(value):
    """Catalog list field as strings; a bare string counts as one entry."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(entry) for entry in value if entry is not None and not isinstance(entry, (dict, list))]


def catalog_html(items, *, generated, risks=None, favorites=None):
    risks = risks or {}
    favorite_urls = {entry['key']: entry for entry in (favorites or []) if entry.get('kind') == 'resource'}
    rows = []
    for item in items:
        title, url, description = _text(item.get('title')), _text(item.get('url')), _text(item.get('description'))
        canonical = _text(item.get('canonical_url')) or url
        sources = _texts(item.get('sources'))
        first_seen = _text(item.get('first_seen'))
        rows.append({'id': _text(item.get('id')), 'title': title, 'url': url,
                     'description': description[:300],
                     'categories': _texts(item.get('categories')), 'sources': sources,
                     'active': item.get('active', True),
                     'active_sources': _texts(item.get('active_sources')) if 'active_sources' in item else sources,
                     'first_seen': first_seen,
                     'last_seen': _text(item.get('last_seen')) or first_seen,
                     'archived': bool(item.get('archived')),
                     'stars': item.get('stars') if type(item.get('stars')) is int and item['stars'] >= 0 else None,
                     'favorite': canonical in favorite_urls,
                     'favorite_category': favorite_urls.get(canonical, {}).get('category', ''),
                     'license': _text(item.get('license')),
                     'risk': _texts(risks.get(_text(item.get('canonical_url')), [])),
                     'search': ' '.join([title, url, description, ' '.join(_texts(item.get('topics')))]).lower()})
    categories = Counter(c for row in rows for c in row['categories'])
    sources = Counter(s for row in rows for s in row['sources'])
    risk_counts = Counter(r for row in rows for r in row['risk'])
    favorite_categories = Counter(row['favorite_category'] for row in rows if row['favorite'])
    stats = [('Resources', len(rows)), ('Catalog favorites', sum(row['favorite'] for row in rows)),
             ('Needs review', sum(bool(i.get('review_needed')) for i in items)),
             ('Archived', sum(row['archived'] for row in rows)), ('Risk-labeled', sum(bool(row['risk']) for row in rows))]
    options = lambda counter: ''.join(f'<option value="{html.escape(k)}">{html.escape(k)} ({v})</option>'
                                      for k, v in counter.most_common())
    top_cats = categories.most_common(8)
    chart_svg = ''
    if top_cats:
        max_v = max(v for _, v in top_cats) or 1
        bars = []
        for idx, (cat_name, count) in enumerate(top_cats):
            y = 10 + idx * 24
            w = max(8, int((count / max_v) * 320))
            bars.append(
                f'<text x="0" y="{y + 13}" fill="currentColor" font-size="12">{html.escape(cat_name[:22])}</text>'
                f'<rect x="155" y="{y}" width="{w}" height="16" rx="4" fill="var(--accent)" opacity="0.85"/>'
                f'<text x="{162 + w}" y="{y + 13}" fill="var(--muted)" font-size="12">{count}</text>'
            )
        height = 16 + len(top_cats) * 24
        chart_svg = (f'<section aria-label="Category distribution" style="margin:12px 0">'
                     f'<svg viewBox="0 0 540 {height}" width="100%" style="max-width:540px;height:auto;display:block">'
                     f'{"".join(bars)}</svg></section>')
    # Escape every "<" so neither "</script>" nor "<!--<script" in untrusted data can
    # close or re-enter the JSON block's script parsing state.
    data = json.dumps(rows, ensure_ascii=False).replace('<', '\\u003c')
    return (PAGE.replace('__GENERATED__', html.escape(generated))
            .replace('__STATS__', ''.join(f'<div class="stat"><b>{v}</b>{html.escape(k)}</div>' for k, v in stats))
            .replace('__CHART__', chart_svg)
            .replace('__CATS__', options(categories)).replace('__SRCS__', options(sources))
            .replace('__RISKS__', options(risk_counts)).replace('__FAVORITE_CATS__', options(favorite_categories))
            .replace('__DATA__', data))
