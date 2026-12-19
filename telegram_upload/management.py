"""Compatibility entry point for the upload and download commands."""

import sys

from telegram_upload.cli import commands

if __name__ == "__main__":
    commands.main()
else:
    sys.modules[__name__] = commands
