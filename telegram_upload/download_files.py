"""Compatibility import for `telegram_upload.transfer.download`."""

import sys

from telegram_upload.transfer import download

sys.modules[__name__] = download
