"""Hermetic Git helpers for tests: ignore global/system config, signing and hooks.

Import with ``import _gitenv`` (``tests/`` is on ``sys.path`` under ``discover -s tests``; modules that are
run standalone add it themselves).
"""
import os
import shutil
import subprocess
import unittest

GIT_AVAILABLE = shutil.which('git') is not None
requires_git = unittest.skipUnless(GIT_AVAILABLE, 'git executable is required')

# Never read ~/.gitconfig, /etc/gitconfig, global excludes, gpg signing or hook directories.
GIT_ENV = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_TERMINAL_PROMPT': '0'}
GIT_ARGS = ['-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=']


def git(project, *args, check=True):
    """Run git inside ``project`` with the hermetic environment."""
    return subprocess.run(['git', *GIT_ARGS, '-C', str(project), *args], check=check, env=GIT_ENV,
                          capture_output=True, text=True, encoding='utf-8', errors='replace')


def init_repo(project, *, identity=True):
    """Initialise a repository at ``project`` (created if needed) with a test identity."""
    os.makedirs(project, exist_ok=True)
    subprocess.run(['git', *GIT_ARGS, 'init', '-q', str(project)], check=True, env=GIT_ENV, capture_output=True)
    if identity:
        git(project, 'config', 'user.email', 'test@example.org')
        git(project, 'config', 'user.name', 'Test Runner')
    return project
