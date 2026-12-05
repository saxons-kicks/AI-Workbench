"""CLI handlers for project bootstrap, continuity, diagnostics and clean-room tools."""
from __future__ import annotations

import json
import os
import shutil
import sys

from .areas import catalog as area_catalog, markdown_plan, recommend, validate_catalog
from .core import project_profile, read_catalog
from .game_porting import assess_game_port, game_port_markdown, save_game_plan, validate_game_catalog
from .workbench import bootstrap, global_integration, inspect_project, registry, remove_managed, resume


def run_project_command(args, home):
    cmd = args.command
    if cmd == 'init':
        report = bootstrap(args.path, agent=args.agent, profiles=args.profile or None,
                           areas=args.area or None, goal=args.goal, auto_areas=args.auto_areas,
                           create=args.create, dry_run=args.dry_run, home=home,
                           exclude_skills=args.exclude_skill, preset=args.preset)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        # Exit 1 when any managed path was left untouched as a conflict (also on --dry-run).
        return 1 if report['managed_files']['conflicting'] else 0
    if cmd == 'managed' and args.managed_action == 'remove':
        result = remove_managed(args.path, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if cmd == 'managed' and args.managed_action == 'recover':
        from .manifest import abandon_transaction, recover_transaction
        result = abandon_transaction(args.path) if args.abandon else recover_transaction(args.path)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if cmd == 'resume':
        result = resume(args.path, agent=args.agent, dry_run=args.dry_run, max_tokens=args.max_tokens)
        print(result['markdown'])
        print('Preview only.' if args.dry_run else 'Saved local .ai-workbench/CONTEXT.md')
        return 0
    if cmd == 'map':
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
    if cmd == 'audit':
        if args.security:
            from .security_audit import security_audit
            result = security_audit(args.path)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 1 if args.strict and not result['ok'] else 0
        print(json.dumps(inspect_project(args.path), indent=2, ensure_ascii=False))
        return 0
    if cmd == 'validate':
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
                print('Validation plan (not run; pass --approve to execute):')
                print(f'- Command: {result["command"]}')
                print(f'- Working directory: {result["cwd"]}')
                print(f'- Timeout: {result["timeout"]}s')
                print(f'- Revision: {result["head_commit"] or "unknown"}')
            else:
                print(f'Validation {result["status"]} (exit={result["exit_code"]}, {result["duration_seconds"]}s)')
                if result['output'].strip():
                    print(result['output'])
        return 0 if result['status'] in ('not_run', 'passed') else 1
    if cmd == 'global-integration':
        print(json.dumps(global_integration(args.agent, dry_run=not args.apply, disable=args.disable), indent=2))
        return 0
    if cmd == 'profiles':
        for name, entry in registry()['profiles'].items():
            print(f'{name:<20} {entry.get("description", "")}')
        return 0
    if cmd == 'areas':
        validate_catalog()
        for name, entry in area_catalog().items():
            print(f'{name:<24} {entry["label"]}')
        return 0
    if cmd == 'recommend':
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
                           resource_feedback=feedback, home=home)
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else markdown_plan(result))
        return 0
    if cmd == 'game-port':
        validate_game_catalog()
        result = assess_game_port(args.path, binary=args.binary, platform=args.platform,
                                  track=args.track, goal=args.goal)
        if args.save:
            result['saved_to'] = str(save_game_plan(args.path, result))
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else game_port_markdown(result))
        return 0
    if cmd == 'capabilities':
        reg = registry()
        print(f"Skills: {len(reg['skills'])} | Agent roles: {len(reg['agents'])} | Profiles: {len(reg['profiles'])}")
        print('Skills:', ', '.join(sorted(reg['skills'])))
        print('Agents:', ', '.join(sorted(reg['agents'])))
        return 0
    if cmd == 'inspect':
        from .artifact import inspect_artifact, inspect_markdown
        result = inspect_artifact(args.target)
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else inspect_markdown(result),
              end='' if not args.json else '\n')
        return 0
    if cmd == 'spec' and args.spec_action == 'check':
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
    if cmd == 'cleanroom' and args.cleanroom_action == 'init':
        from .cleanroom import cleanroom_init
        result = cleanroom_init(args.path, dry_run=args.dry_run, rea_tools=args.rea_tools, mode=args.mode)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if cmd == 'doctor' and args.usage:
        from .usage import format_usage, skill_token_comparison, usage_report
        report = usage_report(args.usage_root, project=args.project, since=args.since)
        print(format_usage(report).rstrip())
        cmp = skill_token_comparison(args.project, root=args.usage_root, since=args.since)
        pct = cmp['metadata_pct_of_avg_input']
        print(f"Installed skills: {cmp['skill_count']}; metadata ~{cmp['metadata_tokens']} tokens"
              + (f' ({pct:.1f}% of avg input/session)' if pct is not None else '')
              + f"; all bodies ~{cmp['body_tokens_if_all_loaded']} tokens")
        return 0
    if cmd == 'doctor':
        reg = registry()
        print('Area catalog:', validate_catalog())
        from .references import read_local_references, validate_references
        from .skilltools import lint_skills
        print('Reference catalog:', validate_references())
        local_refs = read_local_references(home)
        if local_refs:
            print('Local reference overlay:', len(local_refs))
        print('Game-porting catalog:', validate_game_catalog())
        print('Skill lint findings:', len(lint_skills()['findings']), '(run forge-workbench skills lint)')
        print('Capabilities root:', reg['skills'][next(iter(reg['skills']))].parents[2])
        print('Skills:', len(reg['skills']), 'profiles:', len(reg['profiles']), 'agent roles:', len(reg['agents']))
        print('Catalog path:', home)
        for command in ('git', 'gh', 'codex', 'claude', 'hermes', 'rea', 'node', 'java'):
            print(f'{command}: {shutil.which(command) or "not detected"}')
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
