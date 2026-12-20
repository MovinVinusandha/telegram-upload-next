# -*- coding: utf-8 -*-

"""Top-level package for telegram-upload."""

from importlib.metadata import PackageNotFoundError, version

__author__ = """Nekmo"""
__email__ = "contacto@nekmo.com"
try:
    __version__ = version("telegram-upload-next")
except PackageNotFoundError:
    __version__ = "unknown"
