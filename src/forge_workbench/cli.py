"""CLI for importing knowledge, preparing new repos, and continuing existing work."""
import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from . import __version__
from .cli_catalog import run_catalog, run_curate, run_mcp, run_references, run_skills
from .cli_handoff import run_handoff
from .cli_project import run_project_command
from .cli_sync import run_attach, run_docs, run_favorite, run_report, run_search, run_sync
from .core import (atomic_replace, DEFAULT_HOME, LEGACY_DEFAULT_HOME, NEW_DEFAULT_HOME, detect_browser_files,
                   github_from_gh, now, read_catalog)
from .favorites import KINDS
from .game_porting import game_catalog
from .workbench import AGENTS


def get_parser():
    p = argparse.ArgumentParser(prog='forge-workbench', description='Forge Workbench: project bootstrap and continuity')
    p.add_argument('--home', type=Path, default=None,
                   help='private local catalog directory; default ~/.forge-workbench')
    p.add_argument('--version', action='version', version=f'forge-workbench {__version__}')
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
    cu.add_argument('--enrich', action='store_true', help='opt-in local Ollama enrichment (summary, category, kind, areas, risk)')
    cu.add_argument('--model', help='local Ollama model name for --enrich')
    cu.add_argument('--output', type=Path, help='write the Markdown/JSON report to this file')
    cu.add_argument('--draft-decisions', type=Path, metavar='FILE',
                    help='write a reviewable JSON decisions draft ready for curate --decisions')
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
    rf.add_argument('--category', help='only references in this catalog category')
    rf.add_argument('--risk', help='only references carrying this risk label')
    rf.add_argument('--include-local', action='store_true',
                    help='merge optional private <home>/local-references.json overlay')
    rf.add_argument('--export-local', action='store_true',
                    help='copy matching references (--category/--risk) to private <home>/local-references.json')
    rf.add_argument('--prune', action='store_true',
                    help='with --export-local: also remove exported entries from the public catalog')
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
    mc = sub.add_parser('mcp', help='MCP configuration previews and local read-only stdio server')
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
    mc_sub.add_parser('serve', help='run a local read-only MCP stdio server (search, recommend, handoff, map)')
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
    managed_recover = managed_sub.add_parser('recover', help='recover or set aside an interrupted managed-file transaction')
    managed_recover.add_argument('path', nargs='?', type=Path, default=Path.cwd())
    managed_recover.add_argument('--abandon', action='store_true',
                                 help='keep current files and move the journal and backups aside')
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
    gi.add_argument('--agent', choices=['codex', 'claude', 'antigravity'], required=True)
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
    gp.add_argument('--track', choices=['auto', 'matching-decomp', 'static-recomp', 'compatibility-runtime', 'triage'], default='auto')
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
    se.add_argument('--project', type=Path, default=None, help='project path for indexing .ai-workbench handoffs')
    se.add_argument('--limit', type=int, default=10)
    se.add_argument('--reindex', action='store_true', help='rebuild the local SQLite search index')
    se.add_argument('--json', action='store_true')
    dc = sub.add_parser('docs', help='register local documents for forge-workbench search (explicit paths only)')
    dc_sub = dc.add_subparsers(dest='docs_action', required=True)
    dca = dc_sub.add_parser('add', help='register files/directories; indexed on the next search')
    dca.add_argument('paths', nargs='+', type=Path)
    dc_sub.add_parser('list', help='list registered document roots')
    dcr = dc_sub.add_parser('remove', help='unregister document roots')
    dcr.add_argument('paths', nargs='+', type=Path)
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


def _write_html_report(home, target):
    from .favorites import read_favorites
    from .html_report import catalog_html
    from .references import risk_index

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = catalog_html(read_catalog(home), generated=now(), risks=risk_index(home=home),
                           favorites=read_favorites(home))
    descriptor, temporary = tempfile.mkstemp(prefix='.catalog-html-', suffix='.tmp', dir=target.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        atomic_replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _refresh_existing_report(home):
    target = Path(home) / 'catalog.html'
    if target.is_file():
        try:
            _write_html_report(home, target)
        except (OSError, ValueError) as error:
            print(f'Catalog HTML refresh failed: {error}', file=sys.stderr)


def _sync(args, home):
    return run_sync(args, home, detect_browsers=detect_browser_files,
                    load_github=github_from_gh, refresh_report=_refresh_existing_report)


def _error_text(error):
    if isinstance(error, KeyError) and len(error.args) == 1:
        return str(error.args[0])
    return str(error) or type(error).__name__


def main(argv=None):
    """Run the CLI.

    Exit codes: 0 success, 1 findings (audit --strict, validate, ...), 2 usage or user error,
    3 unexpected internal error, 130 interrupted. Set FORGE_WORKBENCH_DEBUG=1 for tracebacks.
    """
    _utf8_stdout()
    args = get_parser().parse_args(argv)
    debug = bool(os.environ.get('FORGE_WORKBENCH_DEBUG'))
    prefix = f'forge-workbench {args.command}:'
    try:
        return _main(args)
    except KeyboardInterrupt:
        print(f'{prefix} interrupted', file=sys.stderr)
        return 130
    except FileNotFoundError as error:
        if debug:
            raise
        print(f'{prefix} file not found: {error.filename or error}', file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error) as error:
        if debug:
            raise
        print(f'{prefix} {_error_text(error)}', file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - last resort for genuine bugs: short message plus a hint
        if debug:
            raise
        print(f'{prefix} unexpected {type(error).__name__}: {_error_text(error)}\n'
              'Set FORGE_WORKBENCH_DEBUG=1 and rerun to see the full traceback.', file=sys.stderr)
        return 3


def _main(args):
    from .core import prepare_private_home

    if args.home is not None:
        home = args.home.expanduser()
    elif getattr(args, 'dry_run', False) and not NEW_DEFAULT_HOME.exists() and LEGACY_DEFAULT_HOME.exists():
        home = LEGACY_DEFAULT_HOME
    elif (args.command in {'init', 'recommend', 'sync', 'curate', 'favorite', 'report', 'attach', 'search', 'docs'}
          or (args.command == 'references' and (args.include_local or args.export_local))
          or (args.command == 'mcp' and args.mcp_action == 'serve')):
        home = prepare_private_home()
    else:
        home = DEFAULT_HOME

    cmd = args.command
    if cmd == 'doctor' and not args.usage:
        import forge_workbench
        print('Forge Workbench version:', __version__)
        print('Package location:', Path(forge_workbench.__file__).resolve().parent)
    if cmd == 'sync':
        return _sync(args, home)
    if cmd == 'favorite':
        return run_favorite(args, home, refresh_report=_refresh_existing_report)
    if cmd == 'report':
        return run_report(args, home, write_html_report=_write_html_report)
    if cmd == 'attach':
        return run_attach(args, home)
    if cmd == 'search':
        return run_search(args, home)
    if cmd == 'docs':
        return run_docs(args, home)
    if cmd == 'curate':
        return run_curate(args, home, load_github=github_from_gh, refresh_report=_refresh_existing_report)
    if cmd == 'references':
        return run_references(args, home, refresh_report=_refresh_existing_report)
    if cmd == 'catalog':
        return run_catalog(args)
    if cmd == 'skills':
        return run_skills(args)
    if cmd == 'mcp':
        return run_mcp(args, home)
    if cmd == 'handoff':
        return run_handoff(args)
    return run_project_command(args, home)


if __name__ == '__main__':
    raise SystemExit(main())
