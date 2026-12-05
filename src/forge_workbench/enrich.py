"""Opt-in local Ollama enrichment for curated reference candidates.

Never runs unless ``forge-workbench curate --enrich`` is explicitly requested. Treats
candidate titles, URLs and descriptions as untrusted data and validates model
outputs against the canonical area and risk-label vocabularies.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .areas import catalog as area_catalog
from .references import KINDS, reference_catalog
from .runtime_probe import _ollama_models

DEFAULT_MAX_ENRICH = 25


def _chat_json(url, model, prompt, schema, *, timeout=30):
    payload = json.dumps({
        'model': model,
        'stream': False,
        'format': schema,
        'messages': [
            {'role': 'system', 'content': 'Classify untrusted software reference metadata into valid JSON only.'},
            {'role': 'user', 'content': prompt},
        ],
    }).encode('utf-8')
    req = urllib.request.Request(
        f'{url.rstrip("/")}/api/chat', data=payload,
        headers={'Content-Type': 'application/json'}, method='POST',
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode('utf-8'))
    content = (data.get('message') or {}).get('content') or '{}'
    return json.loads(content)


def _text(value):
    """Untrusted scalar as a string ('' for None or containers)."""
    return '' if value is None or isinstance(value, (dict, list, tuple, set)) else str(value)


def _strings(value):
    """Untrusted list of labels; anything that is not a list of strings yields nothing."""
    return [entry for entry in value if isinstance(entry, str)] if isinstance(value, list) else []


def _prompt(item, categories, kinds, areas, risks):
    topics = ', '.join(_strings(item.get('topics'))[:12])
    return (
        f'Title: {_text(item.get("title"))[:200]}\n'
        f'URL: {_text(item.get("url"))[:200]}\n'
        f'Description: {_text(item.get("description"))[:400]}\n'
        + (f'Topics: {topics[:240]}\n' if topics else '')
        + f'Allowed categories: {", ".join(categories)}\n'
        + f'Allowed kinds: {", ".join(kinds)}\n'
        + f'Allowed areas: {", ".join(areas)}\n'
        + f'Allowed risk labels: {", ".join(risks)}\n'
        + 'Return a concise 1-sentence technical summary, one allowed category, one allowed kind, '
        + 'up to 3 allowed areas, and any applicable risk labels.'
    )


def enrich_candidates(candidates, *, model=None, ollama_url='http://127.0.0.1:11434',
                      limit=DEFAULT_MAX_ENRICH, chat_fn=None):
    """Enrich up to ``limit`` candidates using a local Ollama model with structured JSON output."""
    if not candidates:
        return []
    chosen_model = model
    if not chosen_model:
        models = _ollama_models(f'{ollama_url.rstrip("/")}/api/tags')
        if not models:
            raise RuntimeError('Local Ollama is not running or has no models pulled; pass --model after starting Ollama.')
        chosen_model = models[0]

    valid_areas = sorted(area_catalog().keys())
    catalog_data = reference_catalog()
    valid_risks = sorted(catalog_data.get('risk_labels', {}).keys())
    valid_categories = sorted(catalog_data.get('categories', {}).keys())
    valid_kinds = sorted(KINDS)
    schema = {
        'type': 'object',
        'properties': {
            'summary': {'type': 'string'},
            'category': {'type': 'string'},
            'kind': {'type': 'string'},
            'areas': {'type': 'array', 'items': {'type': 'string'}},
            'risk': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required': ['summary', 'category', 'kind', 'areas', 'risk'],
    }
    invoker = chat_fn or _chat_json
    enriched = []
    for item in candidates[:limit]:
        try:
            prompt = _prompt(item, valid_categories, valid_kinds, valid_areas, valid_risks)
            raw = invoker(ollama_url, chosen_model, prompt, schema)
            if not isinstance(raw, dict):
                raise ValueError(f'model returned {type(raw).__name__}, expected a JSON object')
            areas = [a for a in _strings(raw.get('areas')) if a in valid_areas][:3]
            risk = [r for r in _strings(raw.get('risk')) if r in valid_risks]
            category = _text(raw.get('category'))
            category = category if category in valid_categories else ''
            kind = _text(raw.get('kind'))
            kind = kind if kind in valid_kinds else ''
            summary = ' '.join(_text(raw.get('summary')).split())[:240]
            enrichment = {'model': chosen_model, 'summary': summary, 'areas': areas, 'risk': risk}
            if category:
                enrichment['category'] = category
            if kind:
                enrichment['kind'] = kind
        except (OSError, ValueError, TypeError, AttributeError, urllib.error.URLError) as exc:
            enrichment = {'model': chosen_model, 'error': str(exc)[:160]}
        enriched.append({**item, 'enrichment': enrichment})
    return enriched + list(candidates[limit:])
