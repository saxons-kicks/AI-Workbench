"""Shared, table-driven credential detection used by output redaction and the security audit.

Every rule yields the span of the secret *value* (not the surrounding key), so
redaction keeps context such as ``GITHUB_TOKEN=[REDACTED]`` while the audit can
report the rule name and line without ever echoing the credential itself.
Placeholder values (``<your-key>``, ``${{ secrets.X }}``, ``xxx``, ``changeme``...)
are ignored to keep the audit quiet on templates and CI files.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = '[REDACTED]'

_KEYWORDS = (r'api[_-]?key|access[_-]?key|secret[_-]?key|private[_-]?key|auth[_-]?token|token|secret'
             r'|password|passwd|pwd|credentials?')

_PLACEHOLDER_WORDS = {
    'changeme', 'change_me', 'change-me', 'placeholder', 'example', 'sample', 'dummy', 'redacted',
    'none', 'null', 'nil', 'true', 'false', 'undefined', 'required', 'optional', 'string', 'str',
    'bool', 'int', 'bytes', 'secret', 'password', 'token', 'bearer', 'basic', 'digest', 'value',
    'your_api_key', 'your-api-key', 'your_token', 'your-token', 'todo', 'tbd', 'empty', 'unset',
}


@dataclass(frozen=True)
class SecretRule:
    name: str
    pattern: re.Pattern
    group: int = 0           # regex group holding the secret value
    require_digit: bool = False
    check_placeholder: bool = True
    severity: str = 'high'


RULES = (
    SecretRule('private-key-block', re.compile(
        r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----'
        r'(?:[\s\S]{0,16384}?-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|[A-Za-z0-9+/=\r\n]*)'),
        check_placeholder=False),
    SecretRule('authorization-header', re.compile(
        r'(?i)\b(?:proxy-)?authorization["\']?\s*[:=]\s*["\']?(?:(?:bearer|basic|token|digest|bot)\s+)?'
        r'([^\s"\',;]{4,})'), group=1),
    SecretRule('bearer-token', re.compile(r'(?i)\bbearer\s+([A-Za-z0-9._\-+/=]{8,})'), group=1,
               require_digit=True),
    SecretRule('slack-token', re.compile(r'\b(xox[abposr]-[A-Za-z0-9-]{10,})'), group=1),
    SecretRule('github-token', re.compile(r'\b(gh[pousr]_[A-Za-z0-9_]{12,}|github_pat_[A-Za-z0-9_]{16,})'),
               group=1),
    SecretRule('openai-style-key', re.compile(r'\b(sk-[A-Za-z0-9_\-]{12,})'), group=1, require_digit=True),
    SecretRule('aws-access-key', re.compile(r'\b((?:AKIA|ASIA)[0-9A-Z]{16})\b'), group=1),
    SecretRule('google-api-key', re.compile(r'\b(AIza[0-9A-Za-z_\-]{20,})'), group=1),
    SecretRule('credential-assignment', re.compile(
        r'(?i)(?<![A-Za-z0-9])[A-Za-z0-9_.-]*(?:' + _KEYWORDS + r')["\']?\s*[:=]\s*(["\']?)'
        r'([^\s"\',;]{4,})'), group=2),
)


def _is_placeholder(value):
    v = value.strip().strip('"\'')
    low = v.lower()
    if not v:
        return True
    if v[0] in '<$%{[(*' or v.startswith('#'):
        return True                                   # <your-key>, ${VAR}, %VAR%, {{ x }}, [REDACTED]
    if any(ch in v for ch in '()[]{}<>'):
        return True                                   # code: os.environ["X"], get_token()
    if low in _PLACEHOLDER_WORDS or low.startswith(('your', 'example', 'replace', 'insert', 'enter-')):
        return True
    if len(set(low) - set('.-_')) <= 1:
        return True                                   # xxxx, ****, 0000
    if v.isdigit() and len(v) <= 6:
        return True                                   # counts / ports, e.g. token: 4096
    return False


def _accept(rule, value):
    if rule.require_digit and not any(ch.isdigit() for ch in value):
        return False
    if rule.check_placeholder and _is_placeholder(value):
        return False
    return True


def scan_text(text):
    """Return non-overlapping findings ``{rule, severity, start, end, line}`` (secret value spans)."""
    text = str(text or '')
    hits = []
    for rule in RULES:
        for match in rule.pattern.finditer(text):
            start, end = match.span(rule.group)
            if start < 0 or not _accept(rule, match.group(rule.group)):
                continue
            hits.append((start, end, rule))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    merged = []
    for start, end, rule in hits:
        if merged and start < merged[-1][1]:
            prev = merged[-1]
            merged[-1] = (prev[0], max(prev[1], end), prev[2])
            continue
        merged.append((start, end, rule))
    return [{'rule': rule.name, 'severity': rule.severity, 'start': start, 'end': end,
             'line': text.count('\n', 0, start) + 1} for start, end, rule in merged]


def redact_text(text, *, replacement=REDACTED):
    """Replace every detected secret value with ``replacement``."""
    text = str(text or '')
    out, cursor = [], 0
    for finding in scan_text(text):
        out.append(text[cursor:finding['start']])
        out.append(replacement)
        cursor = finding['end']
    out.append(text[cursor:])
    return ''.join(out)


def has_secret(text):
    return bool(scan_text(text))
