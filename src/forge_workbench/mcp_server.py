"""Read-only local MCP (Model Context Protocol) stdio server for Forge Workbench.

Exposes search, recommendations, curated references, handoff plans, dry-run
continuity previews, AST project maps and personal favorites over JSON-RPC 2.0
on stdin/stdout using Python stdlib only. Never executes third-party code or
mutates project files.
"""
from __future__ import annotations

import io
import json
import math
import sys
import traceback
from pathlib import Path

from . import __version__
from .core import prepare_private_home, read_catalog

SUPPORTED_PROTOCOL_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
MAX_REQUEST_CHARS = 4 * 1024 * 1024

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


class UnknownTool(Exception):
    """Raised when ``tools/call`` names a tool this server does not expose."""


class ToolArgumentError(ValueError):
    """Raised when tool arguments do not satisfy the tool's ``inputSchema``."""


def _tool_schema(name):
    for tool in TOOLS:
        if tool['name'] == name:
            return tool['inputSchema']
    raise UnknownTool(f'Unknown tool: {name}')


def _check_value(key, value, spec):
    kind = spec.get('type')
    if kind == 'string':
        if not isinstance(value, str):
            raise ToolArgumentError(f"argument '{key}' must be a string")
    elif kind == 'boolean':
        if not isinstance(value, bool):
            raise ToolArgumentError(f"argument '{key}' must be a boolean")
    elif kind in ('integer', 'number'):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ToolArgumentError(f"argument '{key}' must be {'an integer' if kind == 'integer' else 'a number'}")
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ToolArgumentError(f"argument '{key}' must be a finite number")
            if kind == 'integer':
                if not value.is_integer():
                    raise ToolArgumentError(f"argument '{key}' must be an integer")
                value = int(value)
        if 'minimum' in spec and value < spec['minimum']:
            raise ToolArgumentError(f"argument '{key}' must be >= {spec['minimum']}")
        if 'maximum' in spec and value > spec['maximum']:
            raise ToolArgumentError(f"argument '{key}' must be <= {spec['maximum']}")
    elif kind == 'array':
        if not isinstance(value, list):
            raise ToolArgumentError(f"argument '{key}' must be an array")
        value = [_check_value(f'{key}[{index}]', item, spec.get('items', {})) for index, item in enumerate(value)]
    if 'enum' in spec and value not in spec['enum']:
        raise ToolArgumentError(f"argument '{key}' must be one of: {', '.join(map(str, spec['enum']))}")
    return value


def coerce_arguments(name, arguments):
    """Validate ``arguments`` against the tool's ``inputSchema`` and return a clean dict.

    Unknown keys are ignored. Raises ``ToolArgumentError`` (a ``ValueError``) on any violation.
    """
    schema = _tool_schema(name)
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolArgumentError('arguments must be an object')
    properties = schema.get('properties', {})
    for key in schema.get('required', []):
        if key not in arguments:
            raise ToolArgumentError(f"missing required argument '{key}'")
    return {key: _check_value(key, value, properties[key]) for key, value in arguments.items() if key in properties}


def _call_tool(name, arguments, *, home):
    args = coerce_arguments(name, arguments)
    if name == 'workbench_search':
        from .semantic import search_index
        query = args['query'].strip()
        if not query:
            raise ValueError('query is required')
        project = Path(args['project']) if args.get('project') else None
        return search_index(query, home=home, source=args.get('source', 'all'), project=project,
                            limit=args.get('limit', 10), reindex=args.get('reindex', False))
    if name == 'workbench_recommend':
        from .areas import recommend, validate_catalog
        validate_catalog()
        project = Path(args.get('project') or '.')
        goal = args.get('goal', '')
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
        return references_for(areas or None, risk=args.get('risk') or None, limit=args.get('limit', 25),
                              home=home if args.get('include_local', True) else None)
    if name == 'workbench_handoff_plan':
        from .handoff_plan import build_plan
        return build_plan(Path(args.get('project') or '.'), task_id=args.get('task') or None)
    if name == 'workbench_resume_preview':
        from .workbench import resume
        return resume(Path(args.get('project') or '.'), agent=args.get('agent') or 'codex', dry_run=True,
                      max_tokens=args.get('max_tokens'))
    if name == 'workbench_map':
        from .project_map import map_project
        return map_project(Path(args.get('project') or '.'))
    if name == 'workbench_favorites_list':
        from .favorites import list_favorites
        return list_favorites(home, kind=args.get('kind') or None,
                              category=args.get('category') or None,
                              sort=args.get('sort') or 'title')
    raise UnknownTool(f'Unknown tool: {name}')


def negotiate_protocol_version(requested):
    """Echo the client's protocol version only when supported; otherwise offer the newest one."""
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return PROTOCOL_VERSION


def _error(req_id, code, message):
    return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': code, 'message': message}}


def _tool_error_result(text):
    return {'content': [{'type': 'text', 'text': text}], 'isError': True}


def handle_request(message, *, home=None):
    """Process one decoded JSON-RPC 2.0 message; return a response dict or None when no reply is due."""
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
        return _error(None, -32600, 'Invalid Request')
    if 'method' not in message:
        # A response from the client to a server request (or a stray result/error): never answered.
        if 'result' in message or 'error' in message:
            return None
        return _error(None, -32600, 'Invalid Request')
    method = message.get('method')
    is_notification = 'id' not in message
    req_id = message.get('id')
    if not isinstance(method, str) or isinstance(req_id, (bool, dict, list)):
        return _error(None, -32600, 'Invalid Request')
    params = message.get('params') if isinstance(message.get('params'), dict) else {}

    if method == 'initialize':
        result = {
            'protocolVersion': negotiate_protocol_version(params.get('protocolVersion')),
            'capabilities': {'tools': {}},
            'serverInfo': {'name': 'forge-workbench', 'version': __version__},
        }
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = {'tools': TOOLS}
    elif method == 'tools/call':
        tool_name = params.get('name')
        if not isinstance(tool_name, str):
            return None if is_notification else _error(req_id, -32602, 'Invalid params: tool name must be a string')
        try:
            resolved_home = prepare_private_home() if home is None else Path(home)
            payload = _call_tool(tool_name, params.get('arguments'), home=resolved_home)
            result = {
                'content': [{'type': 'text', 'text': json.dumps(payload, indent=2, ensure_ascii=False, default=str)}],
                'isError': False,
            }
        except UnknownTool as error:
            return None if is_notification else _error(req_id, -32602, str(error))
        except (OSError, ValueError, RuntimeError) as error:
            result = _tool_error_result(f'Error: {error}')
        except Exception as error:  # noqa: BLE001 - a tool must never take the server down
            traceback.print_exc(file=sys.stderr)
            result = _tool_error_result(f'Internal error in {tool_name}: {type(error).__name__}: {error}')
    else:
        return None if is_notification else _error(req_id, -32601, f'Method not found: {method}')
    return None if is_notification else {'jsonrpc': '2.0', 'id': req_id, 'result': result}


def _utf8_streams(stdin, stdout):
    """Default to UTF-8 stdin and LF-terminated UTF-8 stdout regardless of the Windows code page."""
    if stdin is None:
        buffer = getattr(sys.stdin, 'buffer', None)
        stdin = io.TextIOWrapper(buffer, encoding='utf-8', errors='replace', newline='') if buffer else sys.stdin
    if stdout is None:
        stdout = sys.stdout
        reconfigure = getattr(stdout, 'reconfigure', None)
        if reconfigure:
            try:
                stdout.flush()
                reconfigure(encoding='utf-8', errors='replace', newline='\n')
            except (OSError, ValueError):
                pass
    return stdin, stdout


def _read_line(reader):
    """Read one line of at most MAX_REQUEST_CHARS; return (line, oversized)."""
    line = reader.readline(MAX_REQUEST_CHARS + 1)
    if len(line) > MAX_REQUEST_CHARS and not line.endswith('\n'):
        while True:  # discard the remainder of the oversized line without keeping it in memory
            chunk = reader.readline(1 << 16)
            if not chunk or chunk.endswith('\n'):
                break
        return '', True
    return line, False


def _serialize(response):
    text = json.dumps(response, ensure_ascii=False, default=str)
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:  # lone surrogates from \udXXX escapes
        text = json.dumps(response, default=str)
    return text


def serve_stdio(stdin=None, stdout=None, *, home=None):
    """Run the newline-delimited JSON-RPC 2.0 MCP loop until EOF."""
    reader, writer = _utf8_streams(stdin, stdout)
    while True:
        raw_line, oversized = _read_line(reader)
        if oversized:
            response = _error(None, -32600, f'Request too large (limit {MAX_REQUEST_CHARS} characters)')
        else:
            if not raw_line:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError as error:  # JSONDecodeError and int-digit limits
                response = _error(None, -32700, f'Parse error: {error}')
            else:
                try:
                    response = handle_request(message, home=home)
                except Exception as error:  # noqa: BLE001 - keep serving after any internal failure
                    traceback.print_exc(file=sys.stderr)
                    request_id = message.get('id') if isinstance(message, dict) else None
                    if isinstance(request_id, (bool, dict, list)):
                        request_id = None
                    response = (None if isinstance(message, dict) and 'id' not in message
                                else _error(request_id, -32603, f'Internal error: {type(error).__name__}: {error}'))
        if response is not None:
            try:
                writer.write(_serialize(response) + '\n')
                writer.flush()
            except OSError:  # includes BrokenPipeError: the client went away
                break
    return 0
