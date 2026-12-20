# telegram-upload-next

Movin Vinusandha maintains telegram-upload-next as an independent fork of telegram-upload. It uses your personal Telegram account to upload and download files. The per-file upload limit is 4,000 MiB for Premium users and 2,000 MiB for free users. The Python import and command names are `telegram_upload`, `telegram-upload`, and `telegram-download`.

The first independent beta is `1.0.0-beta.1` (Python package version `1.0.0b1`). The distribution name is `telegram-upload-next`. Use a separate environment if you also use the original distribution, since both install the same import and command names.

## Prerequisites

- CPython 3.8 through 3.14. Use Python 3.14 for local development.
- [uv](https://docs.astral.sh/uv/getting-started/installation/) for dependency management. On macOS and Linux, run `curl -LsSf https://astral.sh/uv/install.sh | sh`. On Windows, follow the linked installation instructions.
- FFmpeg on your PATH for generated video thumbnails and extraction of embedded audio cover art.
- A personal Telegram account and an application API ID and hash from [my.telegram.org](https://my.telegram.org/) for transfers.

## Set up the project

```sh
git clone https://github.com/MovinVinusandha/telegram-upload-next.git
cd telegram-upload-next
uv python install 3.14
uv sync --locked
```

The `.python-version` file sets the default development version. Use `uv sync --locked --no-dev` for a runtime-only environment.

## Install the beta wheel

Build a local wheel with `uv build`, or download the wheel and `SHA256SUMS.txt` from the fork's [GitHub releases](https://github.com/MovinVinusandha/telegram-upload-next/releases) once the beta is published. From the directory containing the downloaded assets, run `sha256sum --ignore-missing -c SHA256SUMS.txt` before installing.

```sh
uv tool install ./telegram_upload_next-1.0.0b1-py3-none-any.whl
telegram-upload --help
telegram-download --help
```

For a wheel built into `dist/`, substitute that path in the install command. You can also install the same wheel with one of these alternatives.

```sh
pipx install ./telegram_upload_next-1.0.0b1-py3-none-any.whl

python -m venv .venv-beta
. .venv-beta/bin/activate
python -m pip install ./telegram_upload_next-1.0.0b1-py3-none-any.whl
```

See [CONTRIBUTING.md](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/CONTRIBUTING.md) for development and the maintainer release process.

## Upload and download

The first run asks for your application API ID and hash, then prompts for Telegram login. The default chat for uploads and downloads is Saved Messages. By default, a noninteractive download stops at the first message without a file. Use `--history` to scan the full chat history for files. Use `--to` or `--from` to select another chat.

```sh
uv run telegram-upload video.mkv
uv run telegram-download
uv run telegram-upload --to username video.mkv
uv run telegram-download --from username --history
```

Use `--interactive` with either command to select chats and files in the terminal. Use `--large-files split` to upload large files in parts and `--split-files join` to reassemble them on download. The download command's `--delete-on-success` option deletes the Telegram message after the file is downloaded. For natural filename sorting with `--sort`, run `uv sync --locked --extra sorting` and `uv run --extra sorting telegram-upload --sort file1.mkv file2.mkv`. Both commands support `--help`. See the [usage guide](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/usage.rst) for options such as captions, thumbnails, and proxies.

By default, credentials and session data are stored in `~/.config/telegram-upload.json` and `~/.config/telegram-upload.session`. Keep both files private and create a separate session for each machine. Set `TELEGRAM_UPLOAD_CONFIG_DIRECTORY` before launching the CLI to move both defaults. Use `--config PATH` to select just the API credentials JSON file.

## Test, lint, and build

```sh
uv lock --check
uv sync --locked
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```

Run `uv run ruff format <changed-files>` to format the files you edit. The wheel and source distribution are written to `dist/`. To build the Sphinx documentation, run `uv run --group docs sphinx-build -b html docs docs/_build/html`.

To check compatibility on another supported version, install it with uv and select it explicitly.

```sh
uv python install 3.12
uv run --locked --python 3.12 pytest
```

## Docker

The Docker image uses Python 3.14 and includes FFmpeg.

```sh
docker build -t telegram-upload-next .
mkdir -p config
docker run --rm -it -u "$(id -u):$(id -g)" \
  -v "$PWD:/files" -v "$PWD/config:/config" \
  telegram-upload-next upload '*.mkv'
```

Quote wildcard patterns so they expand against files inside the container. Use `download` in place of `upload` to receive files. The files and configuration mounts must be writable by the container user.

## Acknowledgements

Nekmo and the upstream contributors developed the original application using [Telethon](https://github.com/LonamiWebs/Telethon). See the [original repository](https://github.com/Nekmo/telegram-upload) and [AUTHORS.md](AUTHORS.md) for credits.

Released under the [MIT license](LICENSE). For help with the fork, use its [issue tracker](https://github.com/MovinVinusandha/telegram-upload-next/issues).
