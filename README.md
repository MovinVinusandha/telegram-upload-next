# telegram-upload-next

Upload and download files with your personal Telegram account. Per-file uploads are limited to **2,000 MiB for free accounts** and **4,000 MiB for Premium accounts**. Larger files can be split and reassembled.

Movin Vinusandha maintains this independent fork of telegram-upload. Install the distribution `telegram-upload-next` and use the commands `telegram-upload` and `telegram-download`. The Python import is `telegram_upload`. Use a separate environment for the original distribution because it installs the same commands and import.

## Quick start

With CPython 3.8 through 3.15, install the package in a virtual environment or use `uv tool install --prerelease allow telegram-upload-next`.

```sh
python -m pip install --pre telegram-upload-next
```

Create an application under **API development tools** at [my.telegram.org](https://my.telegram.org/). Have its API ID and hash ready for the first transfer, along with your Telegram login code.

```sh
telegram-upload --force-file report.pdf
telegram-download
```

Replace `report.pdf` with a local file. Uploads and downloads use Saved Messages by default. Downloads save documents to the current directory. Use `telegram-download --history` to reach older documents.

Use `telegram-upload --concurrent 2 '*.mp4'` or `telegram-download --concurrent 3` to transfer independent files together. The default is one file at a time. Higher positive values are capped at three with a warning. Files can finish out of input order.

Both transfer commands use Rich for per-file progress, retry and FloodWait status, and a batch summary on stderr. Press Ctrl+C to cancel active transfers and keep completed files. Redirected stderr uses plain text. See the [transfer output guide](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/user-guide.md#transfer-progress-and-results).

## Documentation

The user guide covers every upload and download option, including what each does, defaults, and examples. It also covers installation with pip, uv, pipx, a wheel, source, or Docker, plus login, captions, albums, split files, proxies, and troubleshooting. [Read the full user guide](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/user-guide.md)

Add `--debug` to upload, download, or message commands to show exception types and stack locations on stderr. The user guide covers troubleshooting and exit codes.

## Acknowledgements

Nekmo and the upstream contributors developed the original application using Telethon. [Original repository](https://github.com/Nekmo/telegram-upload) · [Authors](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/AUTHORS.md)

Released under the MIT license. [License](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/LICENSE) · [Issue tracker](https://github.com/MovinVinusandha/telegram-upload-next/issues)
