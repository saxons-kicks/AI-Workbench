"""CLI handlers for handoff subcommands."""
from __future__ import annotations

import json


def run_handoff(args):
    action = args.handoff_action
    if action == 'export':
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
    if action == 'plan':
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
    if action == 'check':
        from .handoff_plan import check_drift, drift_markdown
        result = check_drift(args.path, plan=args.plan)
        print(json.dumps(result, indent=2, ensure_ascii=False) if args.json else drift_markdown(result),
              end='\n' if args.json else '')
        return {'current': 0, 'drifted': 1}.get(result['status'], 2)
    if action == 'lint':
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
    if action == 'claim':
        from .handoff_plan import claim_task
        try:
            result = claim_task(args.project, args.task, args.by, release=args.release, dry_run=args.dry_run)
        except ValueError as error:
            print(f'Not claimed: {error}')
            return 1
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if action == 'decide':
        from .handoff_plan import record_decision
        result = record_decision(args.path, args.id, text=args.text, rationale=args.rationale,
                                 source=args.source, confidence=args.confidence,
                                 last_verified=args.last_verified, retract_reason=args.retract_reason,
                                 dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if action == 'reject':
        from .handoff_plan import record_rejection
        result = record_rejection(args.path, args.id, text=args.text, rationale=args.rationale,
                                  dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if action == 'feedback':
        from .handoff_plan import record_resource_feedback
        result = record_resource_feedback(args.path, args.id, selection=args.selection,
                                          rationale=args.rationale, usefulness=args.usefulness,
                                          goal=args.goal, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if action == 'task':
        from .handoff_plan import update_task
        result = update_task(args.path, args.id, status=args.status, add_blockers=args.blocker,
                             clear_blockers=args.clear_blocker, add_deps=args.depends_on,
                             clear_deps=args.clear_depends_on, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    if action == 'hypothesis':
        from .handoff_plan import record_hypothesis
        result = record_hypothesis(args.path, args.id, text=args.text, status=args.status,
                                   evidence=args.evidence, dry_run=args.dry_run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    return 2
