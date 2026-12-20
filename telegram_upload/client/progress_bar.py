"""Compatibility import for `telegram_upload.transfer.progress`."""

import sys

from telegram_upload.transfer import progress

sys.modules[__name__] = progress
