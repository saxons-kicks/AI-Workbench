from importlib.metadata import PackageNotFoundError, version as _distribution_version

try:
    __version__ = _distribution_version('ai-workbench')
except PackageNotFoundError:
    __version__ = '0+unknown'
