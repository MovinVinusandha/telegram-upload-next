"""Compatibility import for `telegram_upload.transfer.captions`."""

import sys

from telegram_upload.transfer import captions

if __name__ == "__main__":
    captions.test_caption_format()
else:
    sys.modules[__name__] = captions
