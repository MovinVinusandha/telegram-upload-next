# Contributing

Contributions are welcome. Use the [fork's issue tracker](https://github.com/MovinVinusandha/telegram-upload-next/issues) to report bugs or propose a change. Include your operating system, Python version, relevant setup details, and steps to reproduce the problem. For a feature proposal, describe the expected behavior and keep the scope focused.

Issues labeled `bug`, `enhancement`, or `help wanted` are good places to start. Contributions to documentation and docstrings are welcome too.

## Local development

Fork and clone the repository, then create a branch for your change and install the locked dependencies. The project uses Python 3.14 by default.

```sh
git switch -c your-branch
uv python install 3.14
uv sync --locked
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Use `uv run pytest tests/test_cli.py` to run a subset of tests. To check coverage, run `uv run pytest --cov=telegram_upload --cov-report=term-missing`.

CI tests CPython 3.8 through 3.14. To reproduce those checks locally, run the following from the repository root.

```sh
uv python install 3.8 3.9 3.10 3.11 3.12 3.13 3.14
for python_version in 3.8 3.9 3.10 3.11 3.12 3.13 3.14; do
  uv run --locked --python "$python_version" pytest &&
    uv run --locked --python "$python_version" telegram-upload --help &&
    uv run --locked --python "$python_version" telegram-download --help &&
    uv build --python "$python_version" || exit 1
done
```

Add tests for behavior changes, update relevant documentation, and check the supported Python versions listed in `pyproject.toml`. Use a descriptive commit message and open a pull request against this fork.

## Package architecture

- `telegram_upload.cli.commands` defines the Click commands and coordinates transfers. `cli.interactive` contains the paginated selectors used by interactive mode.
- `telegram_upload.client` manages Telegram login, sessions, and connections. `client.proxy` parses proxy settings. The upload and download clients handle Telethon requests, and the manager combines both clients.
- `telegram_upload.transfer` prepares local files and captions for upload, models and joins downloaded files, and provides progress callbacks for both clients.
- `telegram_upload.media.processing` handles MIME classification, Hachoir metadata, and FFmpeg thumbnails. `config.py` owns JSON settings and default paths, `exceptions.py` defines application errors and CLI error handling, and `utils.py` and `_compat.py` provide shared helpers.

For uploads, the CLI resolves paths and selects file policies, then the upload client sends the prepared files and reports progress. For downloads, the CLI selects messages and a split-file policy, then the download client writes the files and the transfer code joins parts when requested.

Use the paths above for new imports. The previous module paths remain available for callers. Docker dispatches through the compatible `python -m telegram_upload.management` entry point, and `python -m telegram_upload.caption_formatter` still previews captions.
