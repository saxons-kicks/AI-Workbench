"""CLI for importing knowledge, preparing new repos, and continuing existing work."""
import argparse
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from .core import (DEFAULT_HOME, LEGACY_DEFAULT_HOME, NEW_DEFAULT_HOME, attach, browser_html_export,
                   canonical_url, catalog_metadata, catalog_write_lock,
                   chromelike_bookmarks, detect_browser_files, github_from_gh, github_stars,
                   json_read, last_new_batch, merged_index, new_since, record_sync, now, project_profile, read_catalog,
                   sanitize_resources, save_catalog)
from .workbench import (AGENTS, bootstrap, inspect_project, registry, resume,
                        global_integration, remove_managed)
from .areas import catalog as area_catalog, recommend, markdown_plan, validate_catalog
from .game_porting import assess_game_port, game_port_markdown, save_game_plan, validate_game_catalog, game_catalog
from .favorites import KINDS


def get_parser():
    p = argparse.ArgumentParser(prog='forge-workbench', description='Forge Workbench: project bootstrap and continuity')
    p.add_argument('--home', type=Path, default=None,
                   help='private local catalog directory; default ~/.forge-workbench')
    sub = p.add_subparsers(dest='command', required=True)
    s = sub.add_parser('sync', help='optional read-only bookmark/GitHub stars catalog import')
    s.add_argument('--browser-auto', action='store_true')
    s.add_argument('--browser-json', type=Path, action='append', default=[])
    s.add_argument('--html', type=Path, action='append', default=[])
    s.add_argument('--stars-json', type=Path, action='append', default=[])
    s.add_argument('--github', action='store_true')
    s.add_argument('--dry-run', action='store_true')
    s.add_argument('--show-new', action='store_true', help='list resources not seen in earlier syncs')
    s.add_argument('--status', action='store_true', help='show the last successful import for each source')
    cu = sub.add_parser('curate', help='read-only: list new reference candidates not yet in the repository')
    cu.add_argument('--github', action='store_true', help='read starred repositories through gh')
    cu.add_argument('--stars-json', type=Path, action='append', default=[])
    cu.add_argument('--html', type=Path, action='append', default=[], help='bookmark export to scan')
    cu.add_argument('--browser-json', type=Path, action='append', default=[])
    cu.add_argument('--last-new', action='store_true',
                    help='review the latest batch that added resources to the private catalog')
    cu.add_argument('--baseline-html', type=Path, action='append', default=[],
                    help='older bookmark export; links already in it are skipped')
    cu.add_argument('--json', action='store_true')
    cu.add_argument('--enrich', action='store_true', help='opt-in local Ollama enrichment (summary, areas, risk)')
    cu.add_argument('--model', help='local Ollama model name for --enrich')
    cu.add_argument('--output', type=Path, help='write the Markdown/JSON report to this file')
    cu.add_argument('--include-rejected', action='store_true', help='also list privately rejected URLs')
    cu.add_argument('--accept', metavar='URL', help='add a reviewed URL to capabilities/references/catalog.json')
    cu.add_argument('--review', metavar='ID', help='record upstream compatibility for an existing public reference')
    cu.add_argument('--compatibility', metavar='CLAIM', help='documented requirement for --review')
    cu.add_argument('--compatibility-source', metavar='URL', help='public upstream source for --review')
    cu.add_argument('--license', metavar='LICENSE', help='optional license note for --review')
    cu.add_argument('--license-source', metavar='URL', help='official license source for --review')
    cu.add_argument('--reject', metavar='URL', help='record a private rejection so curate stops listing URL')
    cu.add_argument('--decisions', type=Path, metavar='FILE',
                    help='apply a JSON/YAML file of accept/reject decisions')
    cu.add_argument('--category', help='--accept: catalog category')
    cu.add_argument('--areas', nargs='+', default=[], help='--accept: one or more areas')
    cu.add_argument('--risk', nargs='*', default=[], help='--accept: risk labels')
    cu.add_argument('--kind', help='--accept: repository, site, tool, list, guide, ...')
    cu.add_argument('--title', help='--accept: title (default: GitHub owner/repo or URL)')
    cu.add_argument('--group', help='--accept: optional group label')
    cu.add_argument('--description', help='--accept: short public description')
    cu.add_argument('--reason', default='', help='--reject: private note on why')
    rf = sub.add_parser('references', help='list curated public references with risk labels')
    rf.add_argument('--area', action='append', default=[])
    rf.add_argument('--risk', help='only references carrying this risk label')
    rf.add_argument('--json', action='store_true')
    rf.add_argument('--unreviewed', action='store_true', help='only references without a recorded review date')
    rf.add_argument('--missing-evidence', action='store_true', help='only references missing compatibility or a license source')
    rf.add_argument('--markdown', action='store_true', help='print the generated docs/REFERENCES.md')
    rf.add_argument('--write', nargs='?', type=Path, const=True, default=None, metavar='PATH',
                    help='regenerate docs/REFERENCES.md (or PATH) with LF line endings')
    rf.add_argument('--check', nargs='?', type=Path, const=True, default=None, metavar='PATH',
                    help='exit 1 unless docs/REFERENCES.md (or PATH) matches the generated output')
    ca = sub.add_parser('catalog', help='curated reference catalog maintenance')
    ca_sub = ca.add_subparsers(dest='catalog_action', required=True)
    cc = ca_sub.add_parser('check', help='opt-in network: check GitHub references for archived/stale/missing repos via gh')
    cc.add_argument('--stale-days', type=int, default=365)
    cc.add_argument('--json', action='store_true')
    sk = sub.add_parser('skills', help='skill quality lint and provenance-tracked local imports')
    sk_sub = sk.add_subparsers(dest='skills_action', required=True)
    sl = sk_sub.add_parser('lint', help='report vague, oversized and boilerplate skills (warnings)')
    sl.add_argument('--json', action='store_true')
    sl.add_argument('--strict', action='store_true', help='exit 1 when findings exist')
    sev = sk_sub.add_parser('eval', help='opt-in: generate a promptfoo config from skills evals.yaml (Ollama default)')
    sev.add_argument('--write', type=Path, metavar='PATH', help='write the promptfoo YAML config to PATH')
    sev.add_argument('--provider', help='promptfoo provider (default ollama:chat:llama3.1 or $AIWH_EVAL_PROVIDER)')
    sev.add_argument('--skill', action='append', dest='skill_names', metavar='NAME', help='limit to a skill (repeatable)')
    sev.add_argument('--coverage', action='store_true', help='list skills with and without evals.yaml')
    si = sk_sub.add_parser('import', help='copy validated local skills into a project (untrusted text, never executed)')
    si.add_argument('source', type=Path)
    si.add_argument('--project', type=Path, default=Path.cwd())
    si.add_argument('--agent', choices=[*AGENTS, 'all'], default='claude')
    si.add_argument('--allow-scripts', action='store_true', help='also copy script files after manual review')
    si.add_argument('--dry-run', action='store_true')
    mc = sub.add_parser('mcp', help='MCP configuration previews')
    mc_sub = mc.add_subparsers(dest='mcp_action', required=True)
    mp = mc_sub.add_parser('plan', help='preview agent MCP config; --apply writes only a project .mcp.json for Claude')
    mp.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    mp.add_argument('--agent', choices=['claude', 'codex', 'hermes', 'generic'], default='claude')
    mp.add_argument('--mcp', action='append', default=[])
    mp.add_argument('--area', action='append', default=[])
    mp.add_argument('--windows', dest='windows', action='store_true', default=None, help='wrap npx with cmd /c')
    mp.add_argument('--no-windows', dest='windows', action='store_false')
    mp.add_argument('--apply', action='store_true')
    mp.add_argument('--json', action='store_true')
    ho = sub.add_parser('handoff', help='export the continuity handoff')
    ho_sub = ho.add_subparsers(dest='handoff_action', required=True)
    he = ho_sub.add_parser('export', help='export to json, toon, markdown, claude-memory or wiki (read-only for the project)')
    he.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    he.add_argument('--format', choices=['json', 'toon', 'markdown', 'claude-memory', 'wiki', 'slides'], default='markdown')
    he.add_argument('--output', type=Path, help='directory to write files; omitted prints to stdout')
    hp = ho_sub.add_parser('plan', help='self-contained execution plan for the next eligible task (read-only)')
    hp.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hp.add_argument('--task', help='plan this task ID instead of the next eligible one')
    hp.add_argument('--max-tokens', type=int, default=None, help='compact Markdown output to an approximate token budget')
    hp.add_argument('--json', action='store_true')
    hp.add_argument('--output', type=Path, help='file to write the plan; omitted prints to stdout')
    hc = ho_sub.add_parser('check', help='exit 0 when current, 1 when HEAD moved since the last handoff or plan was written, 2 when unknown')
    hc.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hc.add_argument('--plan', type=Path, help='plan file whose source revision is the baseline')
    hc.add_argument('--json', action='store_true')
    hl = ho_sub.add_parser('lint', help='report orphaned tasks, unverified decisions and other stale state (read-only)')
    hl.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hl.add_argument('--json', action='store_true')
    hl.add_argument('--strict', action='store_true', help='exit 1 when findings exist')
    hk = ho_sub.add_parser('claim', help='record that one agent owns a task; a task has one owner at a time')
    hk.add_argument('task')
    hk.add_argument('--by', required=True, help='agent or person taking the task')
    hk.add_argument('--project', type=Path, default=Path.cwd())
    hk.add_argument('--release', action='store_true', help='release a claim held by --by')
    hk.add_argument('--dry-run', action='store_true')
    hd = ho_sub.add_parser('decide', help='add, update or retract an approved decision in private state')
    hd.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hd.add_argument('--id', required=True, help='decision identifier')
    hd.add_argument('--text', help='decision summary')
    hd.add_argument('--rationale', help='why this decision was approved')
    hd.add_argument('--source', help='file, commit or discussion reference')
    hd.add_argument('--confidence', choices=['high', 'medium', 'low'])
    hd.add_argument('--last-verified', help='YYYY-MM-DD verification date')
    hd.add_argument('--retract', dest='retract_reason', help='retract an existing decision with a reason')
    hd.add_argument('--dry-run', action='store_true')
    hr = ho_sub.add_parser('reject', help='record a rejected finding so it is not re-raised')
    hr.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hr.add_argument('--id', required=True)
    hr.add_argument('--text', required=True)
    hr.add_argument('--rationale', required=True)
    hr.add_argument('--dry-run', action='store_true')
    hf = ho_sub.add_parser('feedback', help='record resource selection and optional usefulness feedback')
    hf.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hf.add_argument('--id', required=True, help='resource ID from recommend --json')
    hf.add_argument('--selection', choices=['selected', 'rejected'], required=True)
    hf.add_argument('--rationale', required=True)
    hf.add_argument('--usefulness', choices=['useful', 'not_useful'])
    hf.add_argument('--goal', help='task description for which the resource was useful')
    hf.add_argument('--dry-run', action='store_true')
    ht = ho_sub.add_parser('task', help='update task status, blockers or dependencies in private state')
    ht.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    ht.add_argument('--id', required=True)
    ht.add_argument('--status', choices=['pending', 'in_progress', 'blocked', 'completed', 'cancelled'])
    ht.add_argument('--blocker', action='append', default=[])
    ht.add_argument('--clear-blocker', action='append', default=[])
    ht.add_argument('--depends-on', action='append', default=[])
    ht.add_argument('--clear-depends-on', action='append', default=[])
    ht.add_argument('--dry-run', action='store_true')
    hh = ho_sub.add_parser('hypothesis', help='record or update an investigation hypothesis in private state')
    hh.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    hh.add_argument('--id', required=True)
    hh.add_argument('--text', help='hypothesis statement')
    hh.add_argument('--status', choices=['open', 'confirmed', 'refuted'], default='open')
    hh.add_argument('--evidence', help='file/line or observed evidence')
    hh.add_argument('--dry-run', action='store_true')
    ins = sub.add_parser('inspect', help='identify an analysis target and route it to a method, tools and skills')
    ins.add_argument('target', type=Path)
    ins.add_argument('--json', action='store_true')
    sp = sub.add_parser('spec', help='behavior-only specification checks')
    sp_sub = sp.add_subparsers(dest='spec_action', required=True)
    spc = sp_sub.add_parser('check', help='fail when a spec leaks addresses, decompiler names or assembly')
    spc.add_argument('path', type=Path)
    spc.add_argument('--json', action='store_true')
    cr = sub.add_parser('cleanroom', help='clean-room rebuild workspace')
    cr_sub = cr.add_subparsers(dest='cleanroom_action', required=True)
    cri = cr_sub.add_parser('init', help='create lab/ and clean/ rooms, native subagents, templates and devcontainer')
    cri.add_argument('path', type=Path)
    cri.add_argument('--rea-tools', type=Path, help='file with REA tool names (e.g. rea doctor --json output)')
    cri.add_argument('--mode', choices=['clean-room', 'incremental-rewrite'], default='clean-room')
    cri.add_argument('--dry-run', action='store_true')
    a = sub.add_parser('attach', help='attach private recommendations to an existing project')
    a.add_argument('--project', type=Path, default=Path.cwd())
    a.add_argument('--profile', action='append', default=[])
    a.add_argument('--limit', type=int, default=25)
    a.add_argument('--dry-run', action='store_true')
    b = sub.add_parser('init', help='bootstrap capabilities into a new or existing project')
    b.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    b.add_argument('--create', action='store_true', help='create project folder if absent')
    b.add_argument('--agent', choices=[*AGENTS, 'all'], default='codex')
    b.add_argument('--profile', action='append', default=[], help='explicit profile override; repeatable')
    b.add_argument('--area', action='append', default=[], help='composable area, e.g. frontend + sales')
    b.add_argument('--goal', default='', help='plain-language project mission for area suggestions')
    b.add_argument('--auto-areas', action='store_true', help='opt in to top matching project areas')
    b.add_argument('--exclude-skill', action='append', default=[], metavar='SKILL',
                   help='leave out a skill selected by a profile or area; repeatable')
    b.add_argument('--preset', choices=['minimal', 'standard', 'cleanroom'], default='standard',
                   help='onboarding preset (minimal=core only, cleanroom=includes reverse-engineering)')
    b.add_argument('--dry-run', action='store_true')
    managed = sub.add_parser('managed', help='manage files recorded by forge-workbench init')
    managed_sub = managed.add_subparsers(dest='managed_action', required=True)
    managed_remove = managed_sub.add_parser('remove', help='remove only manifest-verified managed files')
    managed_remove.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    managed_remove.add_argument('--dry-run', action='store_true')
    re = sub.add_parser('resume', help='generate an evidence-based next-session report')
    re.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    re.add_argument('--agent', choices=[*AGENTS, 'all'], default='codex')
    re.add_argument('--max-tokens', type=int, default=None, help='compact Markdown output to an approximate token budget')
    re.add_argument('--dry-run', action='store_true')
    mp_cmd = sub.add_parser('map', help='build a deterministic AST and manifest project map (read-only by default)')
    mp_cmd.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    mp_cmd.add_argument('--save', action='store_true', help='write .ai-workbench/PROJECT_MAP.json and PROJECT_MAP.md')
    mp_cmd.add_argument('--json', action='store_true')
    mp_cmd.add_argument('--graph', nargs='?', type=Path, const=True, default=None, metavar='PATH',
                        help='also write graphify-compatible node-link JSON (default .ai-workbench/graph.json)')
    au = sub.add_parser('audit', help='read-only project status in JSON')
    au.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    au.add_argument('--security', action='store_true', help='run non-executing workspace security gate')
    au.add_argument('--strict', action='store_true', help='exit 1 when security findings exist')
    va = sub.add_parser('validate', help='preview or run an explicitly approved validation command')
    va.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    va.add_argument('--command', dest='run_command', help='explicit validation command (defaults to documented test command)')
    va.add_argument('--timeout', type=int, default=120, help='timeout in seconds (default: 120)')
    va.add_argument('--approve', action='store_true', help='execute the previewed validation plan')
    va.add_argument('--json', action='store_true')
    gi = sub.add_parser('global-integration', help='optional global agent instruction hook (opt-in)')
    gi.add_argument('--agent', choices=['codex','claude','antigravity'], required=True)
    gi.add_argument('--apply', action='store_true', help='write to your user profile (default previews)')
    gi.add_argument('--disable', action='store_true', help='remove only Forge Workbench managed block')
    sub.add_parser('profiles', help='list supported profiles')
    sub.add_parser('areas', help='list cross-domain, composable capability areas')
    rec = sub.add_parser('recommend', help='explainable project plan and private catalog matches for a task')
    rec.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    rec.add_argument('--goal', default='', help='describe the task to rank saved resources for it')
    rec.add_argument('--area', action='append', default=[], help='explicitly select one or more areas')
    rec.add_argument('--no-feedback', action='store_true', help='rank by task relevance only')
    rec.add_argument('--json', action='store_true', help='machine-readable plan')
    gp = sub.add_parser('game-port', help='read-only console/binary and porting workflow triage')
    gp.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    gp.add_argument('--binary', type=Path, help='inspect first 4 KiB of a game executable/ROM/disc')
    gp.add_argument('--platform', choices=sorted(game_catalog()['platforms']), help='explicit platform declaration')
    gp.add_argument('--track', choices=['auto','matching-decomp','static-recomp','compatibility-runtime','triage'], default='auto')
    gp.add_argument('--goal', default='', help='desired result: matching source, native port or runtime fixes')
    gp.add_argument('--json', action='store_true', help='machine-readable recommendation')
    gp.add_argument('--save', action='store_true', help='write a private Workbench-owned agent handoff')
    sub.add_parser('capabilities', help='list available agents, skills and MCP catalog')
    rp = sub.add_parser('report', help='summarize private resource catalog')
    rp.add_argument('--since', help='list resources first seen at/after YYYY-MM-DD, or "last" for the last sync')
    rp.add_argument('--html', nargs='?', type=Path, const=True, default=None,
                    help='write an offline HTML view (default: <home>/catalog.html)')
    fav = sub.add_parser('favorite', help='manage private personal favorites')
    fav_sub = fav.add_subparsers(dest='favorite_action', required=True)
    fav_add = fav_sub.add_parser('add', help='favorite a project, resource, or capability')
    fav_add.add_argument('kind', choices=sorted(KINDS))
    fav_add.add_argument('key', help='project path, resource URL/catalog ID, or capability ID')
    fav_add.add_argument('--category', help='personal category (default: kind)')
    fav_remove = fav_sub.add_parser('remove', help='remove a personal favorite')
    fav_remove.add_argument('kind', choices=sorted(KINDS))
    fav_remove.add_argument('key')
    fav_open = fav_sub.add_parser('open', help='open a saved project, resource, or capability')
    fav_open.add_argument('kind', choices=sorted(KINDS))
    fav_open.add_argument('key')
    fav_list = fav_sub.add_parser('list', help='list all personal favorites')
    fav_list.add_argument('--kind', choices=sorted(KINDS))
    fav_list.add_argument('--category')
    fav_list.add_argument('--sort', choices=['title', 'added'], default='title')
    fav_list.add_argument('--json', action='store_true')
    se = sub.add_parser('search', help='local hybrid/FTS5 search across catalog, references, skills and handoffs')
    se.add_argument('query', help='search query')
    se.add_argument('--source', choices=['all', 'catalog', 'references', 'skills', 'handoffs', 'docs'], default='all')
    dc = sub.add_parser('docs', help='register local documents for forge-workbench search (explicit paths only)')
    dc_sub = dc.add_subparsers(dest='docs_action', required=True)
    dca = dc_sub.add_parser('add', help='register files/directories; indexed on the next search --reindex')
    dca.add_argument('paths', nargs='+', type=Path)
    dc_sub.add_parser('list', help='list registered document roots')
    dcr = dc_sub.add_parser('remove', help='unregister document roots')
    dcr.add_argument('paths', nargs='+', type=Path)
    se.add_argument('--project', type=Path, default=None, help='project path for indexing .ai-workbench handoffs')
    se.add_argument('--limit', type=int, default=10)
    se.add_argument('--reindex', action='store_true', help='rebuild the local SQLite search index')
    se.add_argument('--json', action='store_true')
    d = sub.add_parser('doctor', help='check runtime and registry')
    d.add_argument('--project', type=Path, default=Path.cwd())
    d.add_argument('--hardware', action='store_true', help='also probe CPU, RAM, GPU and local Ollama models')
    d.add_argument('--usage', action='store_true',
                   help='offline token usage from local Claude Code logs (counts only) vs. installed skill cost')
    d.add_argument('--usage-root', type=Path, help='transcript root (default ~/.claude/projects)')
    d.add_argument('--since', help='--usage: only entries on/after this ISO date')
    return p


def _utf8_stdout():
    """Windows consoles and pipes default to a legacy code page; reports contain UTF-8 text.

    stdout also uses LF newlines on every platform so emitted Markdown matches the committed docs.
    Streams without reconfigure() (for example io.StringIO) are left untouched.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if not reconfigure:
            continue
        options = {'errors': 'replace'}
        if (stream.encoding or '').replace('-', '').lower() != 'utf8':
            options['encoding'] = 'utf-8'
        if stream is sys.stdout:
            options['newline'] = '\n'
        try:
            reconfigure(**options)
        except (OSError, ValueError):
            pass


def main(argv=None):
    _utf8_stdout()
    args = get_parser().parse_args(argv)
    if args.command in {'sync', 'curate', 'recommend', 'favorite', 'report'}:
        try:
            return _main(args)
        except FileNotFoundError as error:
            print(f'forge-workbench {args.command}: file not found: {error.filename or error}', file=sys.stderr)
            return 2
        except (OSError, ValueError, RuntimeError) as error:
            print(f'forge-workbench {args.command}: {error}', file=sys.stderr)
            return 2
    return _main(args)


def _sync(args, home):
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
    incomplete = False

    def load(name, reader, *reader_args):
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

    if args.browser_auto:
        try:
            sources = detect_browser_files()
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
            load(f'browser:{browser}:{profile}', chromelike_bookmarks, path, browser, profile)
    for path in args.browser_json:
        load('browser-json', chromelike_bookmarks, path, 'manual', path.parent.name)
    for path in args.html:
        load('html', browser_html_export, path)
    for path in args.stars_json:
        load('stars-json', lambda path: github_stars(json_read(path)), path)
    if args.github:
        print('github: loading starred repositories...', flush=True)
        load('github', github_from_gh)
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
        merged = merged_index(old, incoming, seen_at=stamp)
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
        _refresh_existing_report(home)
    return 1 if incomplete else 0


def _write_html_report(home, target):
    from .favorites import read_favorites
    from .html_report import catalog_html
    from .references import risk_index

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = catalog_html(read_catalog(home), generated=now(), risks=risk_index(),
                           favorites=read_favorites(home))
    descriptor, temporary = tempfile.mkstemp(prefix='.catalog-html-', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _refresh_existing_report(home):
    target = Path(home) / 'catalog.html'
    if target.is_file():
        try:
            _write_html_report(home, target)
        except (OSError, ValueError) as error:
            print(f'Catalog HTML refresh failed: {error}', file=sys.stderr)


def _main(args):
    from .core import prepare_private_home

    if args.home is not None:
        home = args.home.expanduser()
    elif getattr(args, 'dry_run', False) and not NEW_DEFAULT_HOME.exists() and LEGACY_DEFAULT_HOME.exists():
        home = LEGACY_DEFAULT_HOME
    elif args.command in {'init', 'recommend', 'sync', 'curate', 'favorite', 'report', 'attach', 'search', 'docs'}:
        home = prepare_private_home()
    else:
        home = DEFAULT_HOME
    if args.command == 'init':
        report = bootstrap(args.path, agent=args.agent, profiles=args.profile or None,
                           areas=args.area or None, goal=args.goal, auto_areas=args.auto_areas,
                           create=args.create, dry_run=args.dry_run, home=home,
                           exclude_skills=args.exclude_skill, preset=args.preset)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'managed' and args.managed_action == 'remove':
        result = remove_managed(args.path, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'resume':
        result = resume(args.path, agent=args.agent, dry_run=args.dry_run, max_tokens=args.max_tokens)
        print(result['markdown'])
        print('Preview only.' if args.dry_run else 'Saved local .ai-workbench/CONTEXT.md')
        return 0
    if args.command == 'map':
        from .project_map import map_project, project_map_markdown, save_project_map
        mapping = map_project(args.path)
        saved = save_project_map(args.path, mapping) if args.save else None
        if args.graph is not None:
            from .project_map import save_graph
            graph_path = save_graph(args.path, mapping, None if args.graph is True else args.graph)
            if not args.json:
                print(f'Graph written: {graph_path}')
            elif saved:
                saved = {**saved, 'graph': graph_path}
            else:
                saved = {'graph': graph_path}
        if args.json:
            payload = {**mapping, 'saved': saved} if saved else mapping
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(project_map_markdown(mapping), end='')
            if saved:
                print(f'Saved: {saved["json"]} and {saved["markdown"]}')
        return 0
    if args.command == 'audit':
        if args.security:
            from .security_audit import security_audit
            result = security_audit(args.path)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 1 if args.strict and not result['ok'] else 0
        print(json.dumps(inspect_project(args.path), indent=2, ensure_ascii=False))
        return 0
    if args.command == 'validate':
        from .validate import run_validation
        try:
            result = run_validation(args.path, command=args.run_command,
                                    timeout=args.timeout, approve=args.approve)
        except ValueError as error:
            print(f'Validation error: {error}')
            return 2
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            if not result['executed']:
                print(f'Validation plan (not run; pass --approve to execute):')
                print(f'- Command: {result["command"]}')
                print(f'- Working directory: {result["cwd"]}')
                print(f'- Timeout: {result["timeout"]}s')
                print(f'- Revision: {result["head_commit"] or "unknown"}')
            else:
                print(f'Validation {result["status"]} (exit={result["exit_code"]}, {result["duration_seconds"]}s)')
                if result['output'].strip():
                    print(result['output'])
        return 0 if result['status'] in ('not_run', 'passed') else 1
    if args.command == 'global-integration':
        print(json.dumps(global_integration(args.agent, dry_run=not args.apply, disable=args.disable), indent=2))
        return 0
    if args.command == 'profiles':
        for name, entry in registry()['profiles'].items():
            print(f'{name:<20} {entry.get("description", "")}')
        return 0
    if args.command == 'areas':
        validate_catalog()
        for name, entry in area_catalog().items():
            print(f'{name:<24} {entry["label"]}')
        return 0
    if args.command == 'recommend':
        validate_catalog()
        items = read_catalog(home) if args.goal.strip() else None
        feedback = []
        if items and not args.no_feedback:
            from .handoff_plan import read_resource_feedback
            try:
                feedback = read_resource_feedback(args.path)
            except ValueError as error:
                print(f'forge-workbench recommend: skipping project feedback: {error}', file=sys.stderr)
        result = recommend(args.path, goal=args.goal, selected=args.area, catalog_items=items,
                           resource_feedback=feedback)
        print(json.dumps(result,indent=2,ensure_ascii=False) if args.json else markdown_plan(result))
        return 0
    if args.command == 'game-port':
        validate_game_catalog()
        result = assess_game_port(args.path, binary=args.binary, platform=args.platform,
                                  track=args.track, goal=args.goal)
        if args.save:
            result['saved_to'] = str(save_game_plan(args.path, result))
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else game_port_markdown(result))
        return 0
    if args.command == 'capabilities':
        reg = registry()
        print(f"Skills: {len(reg['skills'])} | Agent roles: {len(reg['agents'])} | Profiles: {len(reg['profiles'])}")
        print('Skills:', ', '.join(sorted(reg['skills'])))
        print('Agents:', ', '.join(sorted(reg['agents'])))
        return 0
    if args.command == 'sync':
        return _sync(args, home)
    if args.command == 'inspect':
        from .artifact import inspect_artifact, inspect_markdown
        result = inspect_artifact(args.target)
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else inspect_markdown(result), end='' if not args.json else '\n')
        return 0
    if args.command == 'spec' and args.spec_action == 'check':
        from .cleanroom import spec_check
        result = spec_check(args.path)
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            for leak in result['leaks']:
                print(f'{args.path}:{leak["line"]}: {leak["rule"]}: {leak["match"]}')
            for warning in result['warnings']:
                print('warning:', warning)
            print('OK: no analysis details found.' if result['ok'] else f'{len(result["leaks"])} leaks found.')
        return 0 if result['ok'] else 1
    if args.command == 'cleanroom' and args.cleanroom_action == 'init':
        from .cleanroom import cleanroom_init
        result = cleanroom_init(args.path, dry_run=args.dry_run, rea_tools=args.rea_tools, mode=args.mode)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'curate':
        from .references import (accept_reference, curate, curate_markdown, load_decisions, read_rejections,
                                 reject_reference, review_reference, write_document, write_readme_counts)
        if args.review:
            if args.accept or args.reject or args.decisions:
                raise ValueError('--review cannot be combined with --accept, --reject or --decisions')
            if not args.compatibility or not args.compatibility_source:
                raise ValueError('--review requires --compatibility and --compatibility-source')
            key = review_reference(args.review, claim=args.compatibility, source=args.compatibility_source,
                                   license_note=args.license, license_source=args.license_source)
            print(f'Reviewed: {key}')
            print(f'Written: {write_document()}')
            return 0
        if any(value is not None for value in (args.compatibility, args.compatibility_source,
                                               args.license, args.license_source)):
            raise ValueError('Compatibility and license review options require --review')
        if args.accept or args.reject or args.decisions:
            accepts, rejects = [], []
            if args.accept:
                accepts.append({'url': args.accept, 'category': args.category, 'areas': args.areas,
                                'risk': args.risk, 'kind': args.kind, 'title': args.title,
                                'group': args.group, 'description': args.description})
            if args.reject:
                rejects.append({'url': args.reject, 'reason': args.reason})
            if args.decisions:
                loaded = load_decisions(args.decisions)
                accepts += loaded['accept']
                rejects += loaded['reject']
            failures = 0
            for entry in accepts:
                try:
                    print(f'Accepted: {accept_reference(entry)}')
                except ValueError as error:
                    failures += 1
                    print(f'Not accepted {entry.get("url")}: {error}', file=sys.stderr)
            for entry in rejects:
                print(f'Rejected (private): {reject_reference(home, entry["url"], entry.get("reason", ""))}')
            if accepts and failures < len(accepts):
                print(f'Written: {write_document()}')
                if write_readme_counts():
                    print('README counts updated.')
            return 1 if failures else 0
        incoming = []
        for path in args.html:
            incoming += browser_html_export(path)
        for path in args.browser_json:
            incoming += chromelike_bookmarks(path, 'manual', path.parent.name)
        for path in args.stars_json:
            incoming += github_stars(json_read(path))
        if args.github:
            incoming += github_from_gh()
        if args.last_new:
            _, batch = last_new_batch(read_catalog(home), catalog_metadata(home))
            incoming += batch
        if not (args.github or args.html or args.browser_json or args.stars_json or args.last_new):
            print('Specify a source: forge-workbench curate --last-new (or supply --github or --html bookmarks.html)')
            return 2
        if not incoming:
            print('The specified sources yielded 0 items.')
            return 0
        baseline = [x for path in args.baseline_html for x in browser_html_export(path)]
        rejected = () if args.include_rejected else read_rejections(home)
        candidates = curate(incoming, baseline=baseline, rejected=rejected)
        if args.enrich and candidates:
            from .enrich import enrich_candidates
            candidates = enrich_candidates(candidates, model=args.model)
        text = (json.dumps(candidates, indent=2, ensure_ascii=False) + '\n') if args.json else curate_markdown(candidates)
        if args.output:
            args.output.write_text(text, encoding='utf-8')
            print(f'{len(candidates)} candidates written to {args.output}')
        else:
            print(text, end='')
        return 0
    if args.command == 'references':
        from .references import (DEFAULT_DOCUMENT, document_is_current, readme_is_current, references_for,
                                 references_markdown, risk_suffix, validate_references, write_document,
                                 write_readme_counts)
        validate_references()
        if args.write is not None and args.check is not None:
            print('Use either --write or --check, not both.')
            return 2
        if args.write is not None:
            print(f'Written: {write_document(DEFAULT_DOCUMENT if args.write is True else args.write)}')
            if args.write is True and write_readme_counts():
                print('README counts updated.')
            return 0
        if args.check is not None:
            target = DEFAULT_DOCUMENT if args.check is True else args.check
            if args.check is True and not readme_is_current():
                print('Out of date: README.md counts (run forge-workbench references --write)')
                return 1
            if document_is_current(target):
                print(f'Current: {target}')
                return 0
            print(f'Out of date: {target} (run forge-workbench references --write)')
            return 1
        if args.markdown:
            print(references_markdown(), end='')
            return 0
        rows = references_for(args.area or None, risk=args.risk)
        if args.unreviewed:
            rows = [row for row in rows if not row.get('reviewed')]
        if args.missing_evidence:
            rows = [row for row in rows if not (row.get('compatibility') and row.get('license_source'))]
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        else:
            for row in rows:
                print(f'{row["title"]:<40} {row["url"]}{risk_suffix(row.get("risk", []))}')
            print(f'{len(rows)} references')
        return 0
    if args.command == 'catalog' and args.catalog_action == 'check':
        from .references import check_references
        report = check_references(stale_days=args.stale_days)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            for row in report:
                if row['status'] != 'ok':
                    extra = row.get('reason') or ('last push ' + str(row.get('pushed_at') or '')[:10])
                    print(f'{row["status"]:<12} {row["url"]} ({extra})')
            print('Summary:', dict(Counter(row['status'] for row in report)))
        return 0
    if args.command == 'skills' and args.skills_action == 'lint':
        from .skilltools import lint_skills
        result = lint_skills()
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            for finding in result['findings']:
                print(f'{finding["rule"]:<18} {finding["skill"]}: {finding["detail"]}')
            print(f'{len(result["findings"])} findings across {result["skills"]} skills')
        return 1 if args.strict and result['findings'] else 0
    if args.command == 'skills' and args.skills_action == 'eval':
        from .skill_evals import build_promptfoo_config, eval_coverage, write_promptfoo_config
        if args.coverage:
            print(json.dumps(eval_coverage(args.skill_names), indent=2, ensure_ascii=False))
            return 0
        cfg = (write_promptfoo_config(args.write, args.skill_names, args.provider) if args.write
               else build_promptfoo_config(args.skill_names, args.provider))
        meta = cfg['metadata']
        print(json.dumps({'written': str(args.write) if args.write else None, 'provider': cfg['providers'][0],
                          'tests': len(cfg['tests']), 'skills_with_evals': meta['aiwh_skills_with_evals'],
                          'skills_skipped': len(meta['aiwh_skills_skipped'])}, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'docs':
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
    if args.command == 'skills' and args.skills_action == 'import':
        from .skilltools import import_skills
        result = import_skills(args.source, args.project, agent=args.agent,
                               allow_scripts=args.allow_scripts, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'mcp' and args.mcp_action == 'plan':
        from .mcp_plan import mcp_plan
        result = mcp_plan(args.path, agent=args.agent, mcps=args.mcp or None, areas=args.area or None,
                          windows=args.windows, apply=args.apply)
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(f'Target: {result["target"]}')
            print(result['snippet'], end='')
            for item in result['manual_setup']:
                print(f'Manual setup: {item["mcp"]} ({item["url"]})')
            for note in result['notes']:
                print('Note:', note)
            print('Applied.' if result['applied'] else ('Not written: see notes.' if args.apply else 'Preview only; nothing was written.'))
        return 0
    if args.command == 'handoff' and args.handoff_action == 'export':
        from .handoff_export import export_handoff
        result = export_handoff(args.path, args.format, output=args.output)
        if args.output:
            print('\n'.join(result['written']) or 'Nothing new to write.')
        else:
            for name, content in result['files'].items():
                if len(result['files']) > 1:
                    print(f'===== {name}')
                print(content, end='')
        return 0
    if args.command == 'handoff' and args.handoff_action == 'plan':
        from .handoff_plan import build_plan, plan_markdown
        plan = build_plan(args.path, task_id=args.task)
        text = (json.dumps(plan, indent=2, ensure_ascii=False) + '\n') if args.json else plan_markdown(
            plan, max_tokens=args.max_tokens)
        if args.output:
            args.output.write_text(text, encoding='utf-8')
            print(f'Plan written: {args.output}')
        else:
            print(text, end='')
        return 0 if plan['task'] else 1
    if args.command == 'handoff' and args.handoff_action == 'check':
        from .handoff_plan import check_drift, drift_markdown
        result = check_drift(args.path, plan=args.plan)
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else drift_markdown(result), end='\n' if args.json else '')
        return {'current': 0, 'drifted': 1}.get(result['status'], 2)
    if args.command == 'handoff' and args.handoff_action == 'lint':
        from .handoff_plan import lint_handoff
        result = lint_handoff(args.path)
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            for finding in result['findings']:
                print(f'{finding["rule"]:<26} {finding["id"]}: {finding["detail"]}')
            print(f'{len(result["findings"])} findings across {result["tasks"]} tasks and '
                  f'{result["decisions"]} decisions')
        return 1 if args.strict and result['findings'] else 0
    if args.command == 'handoff' and args.handoff_action == 'claim':
        from .handoff_plan import claim_task
        try:
            result = claim_task(args.project, args.task, args.by, release=args.release, dry_run=args.dry_run)
        except ValueError as error:
            print(f'Not claimed: {error}')
            return 1
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'handoff' and args.handoff_action == 'decide':
        from .handoff_plan import record_decision
        result = record_decision(args.path, args.id, text=args.text, rationale=args.rationale,
                                 source=args.source, confidence=args.confidence,
                                 last_verified=args.last_verified, retract_reason=args.retract_reason,
                                 dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'handoff' and args.handoff_action == 'reject':
        from .handoff_plan import record_rejection
        result = record_rejection(args.path, args.id, text=args.text, rationale=args.rationale,
                                  dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'handoff' and args.handoff_action == 'feedback':
        from .handoff_plan import record_resource_feedback
        result = record_resource_feedback(args.path, args.id, selection=args.selection,
                                          rationale=args.rationale, usefulness=args.usefulness,
                                          goal=args.goal, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'handoff' and args.handoff_action == 'task':
        from .handoff_plan import update_task
        result = update_task(args.path, args.id, status=args.status, add_blockers=args.blocker,
                             clear_blockers=args.clear_blocker, add_deps=args.depends_on,
                             clear_deps=args.clear_depends_on, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'handoff' and args.handoff_action == 'hypothesis':
        from .handoff_plan import record_hypothesis
        result = record_hypothesis(args.path, args.id, text=args.text, status=args.status,
                                   evidence=args.evidence, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if args.command == 'favorite':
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
            _refresh_existing_report(home)
        return 0
    if args.command == 'report':
        items = read_catalog(home)
        if args.html is not None:
            target = home / 'catalog.html' if args.html is True else Path(args.html)
            _write_html_report(home, target)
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
    if args.command == 'attach':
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
    if args.command == 'search':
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
    if args.command == 'doctor' and args.usage:
        from .usage import format_usage, skill_token_comparison, usage_report
        report = usage_report(args.usage_root, project=args.project, since=args.since)
        print(format_usage(report).rstrip())
        cmp = skill_token_comparison(args.project, root=args.usage_root, since=args.since)
        pct = cmp['metadata_pct_of_avg_input']
        print(f"Installed skills: {cmp['skill_count']}; metadata ~{cmp['metadata_tokens']} tokens"
              + (f' ({pct:.1f}% of avg input/session)' if pct is not None else '')
              + f"; all bodies ~{cmp['body_tokens_if_all_loaded']} tokens")
        return 0
    if args.command == 'doctor':
        reg = registry()
        print('Area catalog:', validate_catalog())
        from .references import validate_references
        from .skilltools import lint_skills
        print('Reference catalog:', validate_references())
        print('Game-porting catalog:', validate_game_catalog())
        print('Skill lint findings:', len(lint_skills()['findings']), '(run forge-workbench skills lint)')
        print('Capabilities root:', reg['skills'][next(iter(reg['skills']))].parents[2])
        print('Skills:', len(reg['skills']), 'profiles:', len(reg['profiles']), 'agent roles:', len(reg['agents']))
        print('Catalog path:', home)
        for command in ('git','gh','codex','claude','hermes','rea','node','java'):
            print(f'{command}: {shutil.which(command) or "not detected"}')
        import os
        for variable in ('GHIDRA_INSTALL_DIR', 'JAVA_HOME'):
            print(f'{variable}: {os.environ.get(variable) or "not set"}')
        print('Detected profiles:', ', '.join(project_profile(args.project)))
        if args.hardware:
            from .runtime_probe import probe_hardware
            from .semantic import semantic_capabilities
            print('Hardware:', json.dumps(probe_hardware(), ensure_ascii=False))
            print('Semantic:', json.dumps(semantic_capabilities(), ensure_ascii=False))
        return 0
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
