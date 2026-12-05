"""Read-only local MCP (Model Context Protocol) stdio server for Forge Workbench.

Exposes search, recommendations, curated references, handoff plans, dry-run
continuity previews, AST project maps and personal favorites over JSON-RPC 2.0
on stdin/stdout using Python stdlib only. Never executes third-party code or
mutates project files.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import __version__
from .core import prepare_private_home, read_catalog

PROTOCOL_VERSION = '2024-11-05'

TOOLS = [
    {
        'name': 'workbench_search',
        'description': 'Search the private catalog, curated references (including optional local overlay), skills, registered docs and project handoffs offline.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': 'Search query text.'},
                'source': {
                    'type': 'string',
                    'enum': ['all', 'catalog', 'references', 'skills', 'handoffs', 'docs'],
                    'default': 'all',
                },
                'project': {'type': 'string', 'description': 'Optional project path for handoff search.'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 10},
                'reindex': {'type': 'boolean', 'default': False},
            },
            'required': ['query'],
        },
    },
    {
        'name': 'workbench_recommend',
        'description': 'Generate an explainable read-only capability plan, curated shortlist, MCP advisor and private catalog matches for a project and goal.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project': {'type': 'string', 'default': '.'},
                'goal': {'type': 'string', 'default': ''},
                'areas': {'type': 'array', 'items': {'type': 'string'}},
                'no_feedback': {'type': 'boolean', 'default': False},
            },
        },
    },
    {
        'name': 'workbench_references',
        'description': 'Filter curated public references (and optional private local-references.json overlay) by area and risk label.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'areas': {'type': 'array', 'items': {'type': 'string'}},
                'risk': {'type': 'string'},
                'include_local': {'type': 'boolean', 'default': True},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200, 'default': 25},
            },
        },
    },
    {
        'name': 'workbench_handoff_plan',
        'description': 'Build a read-only self-contained execution plan for the next eligible documented task in a project.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project': {'type': 'string', 'default': '.'},
                'task': {'type': 'string', 'description': 'Optional specific task ID to plan.'},
            },
        },
    },
    {
        'name': 'workbench_resume_preview',
        'description': 'Preview the evidence-based continuity handoff for a project without writing any files.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project': {'type': 'string', 'default': '.'},
                'agent': {'type': 'string', 'default': 'codex'},
                'max_tokens': {'type': 'integer', 'minimum': 100},
            },
        },
    },
    {
        'name': 'workbench_map',
        'description': 'Build a deterministic AST and manifest map of a project (read-only).',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'project': {'type': 'string', 'default': '.'},
            },
        },
    },
    {
        'name': 'workbench_favorites_list',
        'description': 'List personal favorites saved in the private Forge Workbench home.',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'kind': {'type': 'string'},
                'category': {'type': 'string'},
                'sort': {'type': 'string', 'enum': ['title', 'added'], 'default': 'title'},
            },
        },
    },
]


def _call_tool(name, arguments, *, home):
    args = arguments if isinstance(arguments, dict) else {}
    if name == 'workbench_search':
        from .semantic import search_index
        query = str(args.get('query') or '').strip()
        if not query:
            raise ValueError('query is required')
        source = args.get('source') or 'all'
        if source not in {'all', 'catalog', 'references', 'skills', 'handoffs', 'docs'}:
            raise ValueError(f'Unsupported source: {source}')
        limit = max(1, min(50, int(args.get('limit', 10))))
        project = Path(args['project']) if args.get('project') else None
        return search_index(query, home=home, source=source, project=project,
                            limit=limit, reindex=bool(args.get('reindex', False)))
    if name == 'workbench_recommend':
        from .areas import recommend, validate_catalog
        validate_catalog()
        project = Path(args.get('project') or '.')
        goal = str(args.get('goal') or '')
        selected = list(args.get('areas') or [])
        items = read_catalog(home) if goal.strip() else None
        feedback = []
        if items and not args.get('no_feedback'):
            from .handoff_plan import read_resource_feedback
            try:
                feedback = read_resource_feedback(project)
            except ValueError:
                feedback = []
        return recommend(project, goal=goal, selected=selected, catalog_items=items,
                         resource_feedback=feedback, home=home)
    if name == 'workbench_references':
        from .references import references_for
        areas = list(args.get('areas') or [])
        risk = args.get('risk') or None
        limit = max(1, min(200, int(args.get('limit', 25))))
        include_local = bool(args.get('include_local', True))
        return references_for(areas or None, risk=risk, limit=limit,
                              home=home if include_local else None)
    if name == 'workbench_handoff_plan':
        from .handoff_plan import build_plan
        project = Path(args.get('project') or '.')
        return build_plan(project, task_id=args.get('task') or None)
    if name == 'workbench_resume_preview':
        from .workbench import resume
        project = Path(args.get('project') or '.')
        agent = str(args.get('agent') or 'codex')
        max_tokens = args.get('max_tokens')
        return resume(project, agent=agent, dry_run=True,
                      max_tokens=int(max_tokens) if max_tokens is not None else None)
    if name == 'workbench_map':
        from .project_map import map_project
        project = Path(args.get('project') or '.')
        return map_project(project)
    if name == 'workbench_favorites_list':
        from .favorites import list_favorites
        return list_favorites(home, kind=args.get('kind') or None,
                              category=args.get('category') or None,
                              sort=str(args.get('sort') or 'title'))
    raise KeyError(f'Unknown tool: {name}')


def handle_request(message, *, home=None):
    """Process one decoded JSON-RPC 2.0 request and return a response dict (or None for notifications)."""
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
        return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}}
    req_id = message.get('id')
    method = message.get('method')
    params = message.get('params') if isinstance(message.get('params'), dict) else {}
    is_notification = 'id' not in message

    if method == 'notifications/initialized' or (isinstance(method, str) and method.startswith('notifications/')):
        return None
    if method == 'initialize':
        client_version = params.get('protocolVersion') or PROTOCOL_VERSION
        result = {
            'protocolVersion': str(client_version),
            'capabilities': {'tools': {}},
            'serverInfo': {'name': 'forge-workbench', 'version': __version__},
        }
        return None if is_notification else {'jsonrpc': '2.0', 'id': req_id, 'result': result}
    if method == 'ping':
        return None if is_notification else {'jsonrpc': '2.0', 'id': req_id, 'result': {}}
    if method == 'tools/list':
        return None if is_notification else {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': TOOLS}}
    if method == 'tools/call':
        tool_name = params.get('name')
        tool_args = params.get('arguments') or {}
        resolved_home = prepare_private_home() if home is None else Path(home)
        try:
            payload = _call_tool(tool_name, tool_args, home=resolved_home)
            result = {
                'content': [{'type': 'text', 'text': json.dumps(payload, indent=2, ensure_ascii=False)}],
                'isError': False,
            }
        except KeyError as error:
            return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32602, 'message': str(error)}}
        except (OSError, ValueError, RuntimeError) as error:
            result = {
                'content': [{'type': 'text', 'text': f'Error: {error}'}],
                'isError': True,
            }
        return None if is_notification else {'jsonrpc': '2.0', 'id': req_id, 'result': result}

    if is_notification:
        return None
    return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32601, 'message': f'Method not found: {method}'}}


def serve_stdio(stdin=None, stdout=None, *, home=None):
    """Run the newline-delimited JSON-RPC 2.0 MCP loop until EOF."""
    reader = stdin if stdin is not None else sys.stdin
    writer = stdout if stdout is not None else sys.stdout
    for raw_line in reader:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            response = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': f'Parse error: {error}'}}
        else:
            response = handle_request(message, home=home)
        if response is not None:
            writer.write(json.dumps(response, ensure_ascii=False) + '\n')
            writer.flush()
    return 0
