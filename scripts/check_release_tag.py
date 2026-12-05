"""Gate for release tags: only stable ``vX.Y.Z`` tags that equal the package version may be released.

Usage: ``python scripts/check_release_tag.py TAG [--pyproject PATH]`` (``TAG`` defaults to ``$TAG``).
Exit status: 0 when the tag is releasable, 1 when it is refused, 2 on usage errors.
"""
import argparse
import os
import re
import sys
from pathlib import Path

STABLE_TAG = re.compile(r'v\d+\.\d+\.\d+')
VERSION_LINE = re.compile(r'''^version\s*=\s*(["'])(?P<version>[^"']+)\1\s*(?:#.*)?$''')


def read_version(pyproject):
    """Return ``[project].version`` from a pyproject.toml (tomllib on 3.11+, a bounded scan on 3.10)."""
    text = Path(pyproject).read_text(encoding='utf-8')
    try:
        import tomllib
    except ImportError:  # Python 3.10
        tomllib = None
    if tomllib is not None:
        try:
            return tomllib.loads(text)['project']['version']
        except KeyError as error:
            raise ValueError(f'No [project].version found in {pyproject}') from error
    section = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('['):
            section = line
        elif section == '[project]':
            match = VERSION_LINE.match(line)
            if match:
                return match.group('version')
    raise ValueError(f'No [project].version found in {pyproject}')


def check_tag(tag, version):
    """Raise ``ValueError`` unless ``tag`` is a stable tag matching ``version`` exactly."""
    if not STABLE_TAG.fullmatch(tag or '') or tag != f'v{version}':
        raise ValueError(f'Refusing release for {tag}: expected a stable tag matching package version {version}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag', nargs='?', default=os.environ.get('TAG'))
    parser.add_argument('--pyproject', type=Path, default=Path(__file__).resolve().parents[1] / 'pyproject.toml')
    args = parser.parse_args(argv)
    if not args.tag:
        parser.error('a tag is required (argument or $TAG)')
    try:
        check_tag(args.tag, read_version(args.pyproject))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f'Tag {args.tag} matches the package version.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
