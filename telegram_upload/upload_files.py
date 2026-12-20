"""Compatibility import for `telegram_upload.transfer.upload`."""

import sys

from telegram_upload.transfer import upload

sys.modules[__name__] = upload
