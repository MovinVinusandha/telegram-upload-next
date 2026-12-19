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
