"""Compatibility import for projects that still use the old module name.

``aiwh.X`` is an alias of the already imported ``forge_workbench.X`` module object,
so no module is loaded (or initialized) twice and ``aiwh.cli is forge_workbench.cli``.
"""
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import sys

import forge_workbench as _forge_workbench

__version__ = _forge_workbench.__version__

_ALIAS = __name__ + '.'
_TARGET = 'forge_workbench.'
# Real modules of this shim package; everything else is an alias.
_OWN_MODULES = frozenset({__name__ + '.__main__'})


class _AliasLoader(importlib.abc.Loader):
    """Return the existing ``forge_workbench`` module object under the ``aiwh`` name."""

    def __init__(self, target):
        self.target = target
        self._original_spec = None

    def create_module(self, spec):
        module = importlib.import_module(self.target)
        # The import machinery overwrites ``__spec__``; remember it so the canonical module keeps its own.
        self._original_spec = module.__spec__
        return module

    def exec_module(self, module):
        module.__spec__ = self._original_spec


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(_ALIAS) or fullname in _OWN_MODULES:
            return None
        real = _TARGET + fullname[len(_ALIAS):]
        try:
            if importlib.util.find_spec(real) is None:
                return None
        except (ImportError, ValueError):
            return None
        return importlib.machinery.ModuleSpec(fullname, _AliasLoader(real))


if not any(isinstance(finder, _AliasFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _AliasFinder())
