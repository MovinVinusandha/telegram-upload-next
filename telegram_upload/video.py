"""Compatibility import for `telegram_upload.media.processing`."""

import sys

from telegram_upload.media import processing

sys.modules[__name__] = processing
