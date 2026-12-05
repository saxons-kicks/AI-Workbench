"""CLI handlers for curate, references, catalog, skills and mcp."""
from __future__ import annotations

import json
import sys
from collections import Counter

from .core import (browser_html_export, catalog_metadata, chromelike_bookmarks, github_stars,
                   json_read, last_new_batch, read_catalog)


def run_curate(args, home, *, load_github, refresh_report):
    from .references import (accept_reference, curate, curate_markdown, draft_decisions, load_decisions,
                             read_rejections, reject_reference, review_reference, write_document,
                             write_readme_counts)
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
            refresh_report(home)
            try:
                from .semantic import refresh_existing_index
                refresh_existing_index(home, sources=('references',))
            except (OSError, ValueError):
                pass
        return 1 if failures else 0
    incoming = []
    for path in args.html:
        incoming += browser_html_export(path)
    for path in args.browser_json:
        incoming += chromelike_bookmarks(path, 'manual', path.parent.name)
    for path in args.stars_json:
        incoming += github_stars(json_read(path))
    if args.github:
        incoming += load_github()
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
    if args.draft_decisions:
        draft = draft_decisions(candidates)
        args.draft_decisions.parent.mkdir(parents=True, exist_ok=True)
        args.draft_decisions.write_text(json.dumps(draft, indent=2, ensure_ascii=False) + '\n',
                                        encoding='utf-8', newline='\n')
        print(f'{len(draft["accept"])} draft decisions written to {args.draft_decisions}')
        return 0
    text = (json.dumps(candidates, indent=2, ensure_ascii=False) + '\n') if args.json else curate_markdown(candidates)
    if args.output:
        args.output.write_text(text, encoding='utf-8')
        print(f'{len(candidates)} candidates written to {args.output}')
    else:
        print(text, end='')
    return 0


def run_references(args, home, *, refresh_report):
    from .references import (DEFAULT_DOCUMENT, document_is_current, export_local_references,
                             readme_is_current, references_for, references_markdown, risk_suffix,
                             validate_references, write_document, write_readme_counts)
    validate_references()
    if args.export_local:
        if not args.category and not args.risk:
            print('Specify --category or --risk with --export-local.', file=sys.stderr)
            return 2
        result = export_local_references(home, category=args.category, risk=args.risk, prune=args.prune)
        if result['pruned']:
            write_document()
            write_readme_counts()
            refresh_report(home)
            try:
                from .semantic import refresh_existing_index
                refresh_existing_index(home, sources=('references',))
            except (OSError, ValueError):
                pass
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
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
    rows = references_for(args.area or None, risk=args.risk,
                          home=home if args.include_local else None)
    if args.category:
        rows = [row for row in rows if row.get('category') == args.category]
    if args.unreviewed:
        rows = [row for row in rows if not row.get('reviewed')]
    if args.missing_evidence:
        rows = [row for row in rows if not (row.get('compatibility') and row.get('license_source'))]
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        for row in rows:
            local_tag = ' [local]' if row.get('local') else ''
            print(f'{row["title"]:<40} {row["url"]}{risk_suffix(row.get("risk", []))}{local_tag}')
        print(f'{len(rows)} references')
    return 0


def run_catalog(args):
    if args.catalog_action == 'check':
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
    return 2


def run_skills(args):
    if args.skills_action == 'lint':
        from .skilltools import lint_skills
        result = lint_skills()
        if args.json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            for finding in result['findings']:
                print(f'{finding["rule"]:<18} {finding["skill"]}: {finding["detail"]}')
            print(f'{len(result["findings"])} findings across {result["skills"]} skills')
        return 1 if args.strict and result['findings'] else 0
    if args.skills_action == 'eval':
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
    if args.skills_action == 'import':
        from .skilltools import import_skills
        result = import_skills(args.source, args.project, agent=args.agent,
                               allow_scripts=args.allow_scripts, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    return 2


def run_mcp(args, home):
    if args.mcp_action == 'plan':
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
    if args.mcp_action == 'serve':
        from .mcp_server import serve_stdio
        return serve_stdio(home=home)
    return 2
