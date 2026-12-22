#!/usr/bin/env bash
set -euo pipefail

bin=$1
"$bin/telegram-upload" --help >/dev/null
"$bin/telegram-download" --help >/dev/null
"$bin/telegram-message" --help >/dev/null
"$bin/python" -m telegram_upload.management upload --help >/dev/null
"$bin/python" -m telegram_upload.management download --help >/dev/null
"$bin/python" -m telegram_upload.management message --help >/dev/null
"$bin/python" -m telegram_upload.caption_formatter --help >/dev/null
"$bin/python" -c 'from importlib.metadata import version; import telegram_upload; assert telegram_upload.__version__ == version("telegram-upload-next")'
