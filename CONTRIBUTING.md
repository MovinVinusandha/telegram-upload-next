# Contributing

Contributions are welcome. Use the [fork's issue tracker](https://github.com/MovinVinusandha/telegram-upload-next/issues) to report bugs or propose a change. Include your operating system, Python version, relevant setup details, and steps to reproduce the problem. For a feature proposal, describe the expected behavior and keep the scope focused.

Issues labeled `bug`, `enhancement`, or `help wanted` are good places to start. Contributions to documentation and docstrings are welcome too.

## Local development

Fork and clone the repository, then create a branch for your change and install the locked dependencies. The project uses Python 3.14 by default.

```sh
git switch -c your-branch
uv python install 3.14
uv lock --check
uv sync --locked
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
```

Use `uv run pytest tests/test_cli.py` to run a subset of tests. To check coverage, run `uv run pytest --cov=telegram_upload --cov-report=term-missing`.

Build the docs with the Python 3.14 development environment using
`uv run --locked --group docs sphinx-build -W -b html docs docs/_build/html`.
The lockfile selects patched Docutils on Python 3.13 and later. Older Python
versions still resolve documentation dependencies with known advisories.
Use the patched environment when building documentation from untrusted sources.

Run `uv audit --locked` to check the full lockfile. Use
`uv audit --locked --no-default-groups` to check the runtime and optional
extras separately from test and documentation tooling.

CI tests CPython 3.8 through 3.15. To reproduce those checks locally, run the following from the repository root.

```sh
uv python install 3.8 3.9 3.10 3.11 3.12 3.13 3.14 3.15
for python_version in 3.8 3.9 3.10 3.11 3.12 3.13 3.14 3.15; do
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

## Prepare and publish a release

Set the PEP 440 package version in `pyproject.toml`, update `uv.lock` with `uv lock`, and add a dated entry under Independent Release History. For this release, the package version is `1.0.0b3`, the Git tag and GitHub release are `v1.0.0-beta.3`, and the container tag is `1.0.0-beta.3`. For future versions, use `X.Y.Z` or `X.Y.ZaN`, `X.Y.ZbN`, or `X.Y.ZrcN` in Python metadata and `vX.Y.Z` or `vX.Y.Z-alpha.N`, `vX.Y.Z-beta.N`, or `vX.Y.Z-rc.N` for Git tags.

Build verification installs both distributions into separate clean environments and writes `SHA256SUMS.txt` beside them. Run the credential-free checks locally from the repository root.

```sh
uv run --no-project --python 3.14 python .github/scripts/check-release.py tag v1.0.0-beta.3
scratch=$(mktemp -d)
bash .github/scripts/build-release.sh "$scratch/dist"
(cd "$scratch/dist" && sha256sum -c SHA256SUMS.txt)
```

### Configure publishing once

1. Create separate accounts on [PyPI](https://pypi.org/account/register/) and [TestPyPI](https://test.pypi.org/account/register/), verify your email addresses, and configure two-factor authentication.
2. Add a pending Trusted Publisher using the values below on the [PyPI publishing page](https://pypi.org/manage/account/publishing/) and the [TestPyPI publishing page](https://test.pypi.org/manage/account/publishing/). After the first successful upload to each service, manage that publisher under the project on that service. [Trusted Publisher setup](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)

| Field | TestPyPI | PyPI |
| --- | --- | --- |
| Project name | `telegram-upload-next` | `telegram-upload-next` |
| GitHub owner | `MovinVinusandha` | `MovinVinusandha` |
| Repository | `telegram-upload-next` | `telegram-upload-next` |
| Workflow filename | `test-publish.yml` | `release.yml` |
| Environment | `testpypi` | `pypi` |

3. In GitHub repository settings, create `testpypi`, `pypi`, `ghcr`, and `github-release` environments with required reviewers. Enable prevention of self-review where a second reviewer is available. Restrict `testpypi` to the reviewed `main` branch or approved `release/*` branches. Restrict the other environments to `v*` tags. Protect `main` with required CI checks and configure a ruleset restricting creation and modification of `v*` tags to release maintainers. The workflows use OIDC and `GITHUB_TOKEN`; the environments need no publishing secrets. [GitHub environment settings](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

### TestPyPI and production

After approval, merge the release work through `dev` into `main` using the repository's branch review process. GitHub requires a manual workflow to exist on the default branch before it can be dispatched. Wait for the TestPyPI workflow to succeed before pushing the release tag.

```sh
gh workflow run test-publish.yml --ref main
gh run list --workflow test-publish.yml --limit 1
gh run watch TEST_RUN_ID --exit-status
```

Approve the `testpypi` environment deployment in GitHub. From the verified checkout, install dependencies pinned by the lockfile from PyPI, then install just the fork from TestPyPI. This avoids resolving dependencies across the two indexes.

```sh
scratch=$(mktemp -d)
uv venv --python 3.14 "$scratch/venv"
uv export --locked --no-dev --no-emit-project --output-file "$scratch/runtime.txt"
uv --no-config pip install --python "$scratch/venv/bin/python" \
  --default-index https://pypi.org/simple/ --require-hashes -r "$scratch/runtime.txt"
uv --no-config pip install --python "$scratch/venv/bin/python" \
  --no-deps --default-index https://test.pypi.org/simple/ 'telegram-upload-next==1.0.0b3'
uv pip check --python "$scratch/venv/bin/python"
(cd "$scratch" && venv/bin/telegram-upload --help && venv/bin/telegram-download --help && venv/bin/telegram-message --help)
```

Once TestPyPI verification and [the live Telegram checklist](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/release-1.0.0-beta.1.md#maintainer-live-transfer-checklist) pass, tag the tested commit on `main` and push the tag after approval.

```sh
git switch main
git pull --ff-only origin main
git tag -a v1.0.0-beta.3 -m 'Release 1.0.0-beta.3'
git push origin refs/tags/v1.0.0-beta.3
gh run list --workflow release.yml --limit 1
gh run watch RELEASE_RUN_ID --exit-status
```

Approve the protected deployments in GitHub. The workflow checks the tag against the package version and main ancestry, then reuses CI. It verifies the Python distributions and Linux AMD64 image before publishing. The GitHub release takes its notes from the changelog and attaches the same wheel, source distribution, and checksums used by the publishing run. GitHub marks beta releases as pre-releases and leaves the latest release designation unchanged. GHCR receives only the version tag, such as `1.0.0-beta.3`.

### Recover an interrupted release

Keep the original workflow artifacts. Fix the failed environment approval or publisher configuration and use **Re-run failed jobs** or `gh run rerun RUN_ID --failed`. The index check skips previously uploaded files only when they match the original bytes. If the registry has different files for that version, or the verified artifacts are gone and cannot be reproduced byte-for-byte, prepare a new version and tag. Keep the existing tag and published files intact.


## Transfer reporting

`telegram_upload.terminal` defines the Rich console theme and Click help formatting. The CLI owns `TransferDisplay`, which uses one Rich Live display for a batch on stderr and passes per-file callbacks to the clients. Redirected output uses plain event lines. Install Rich through the locked project dependencies with `uv sync --locked`. Callbacks receive absolute byte counts. Uploads report the sum of acknowledged chunks because requests can finish out of order. The clients report completion after delivery confirmation or after the download is published. Keep request retries independent of the renderer and mock Telegram calls in progress tests.

Concurrent batches use a fixed number of workers on the Telethon client loop. The workers consume a shared iterator and keep a slot through request retries and FloodWait. The CLI keeps ordered and dependent modes on the sequential path. When changing scheduling, test cancellation and failure with pending files, and check that downloads with matching filenames retain distinct destinations.

Keep CLI error formatting in `telegram_upload.exceptions`. Pass specific exceptions up from transfer code so the CLI can select an exit status and emit safe debug frames after the transfer display closes. Keep raw RPC messages, request data, and exception arguments out of diagnostic output. Test failure paths with mocked Telegram calls and assert stderr separately from stdout.

## Transfer performance checks

From the repository root, run the scheduler simulation:

```sh
uv run --locked python docs/benchmarks/transfer_scheduler.py
```

The simulation runs 12 and 3,000 files with one, two, and three workers and
a 1 ms asynchronous delay per file. It reports elapsed time, files per
second, process CPU time, peak traced Python allocations, and maximum active
transfers. The Rich run updates progress for each file and renders a sample
dashboard every 100 files to a discarded stream at 80 columns. Peak traced
allocations are a Python heap measure. These results measure simulated I/O
and rendering work and cannot predict Telegram transfer speeds.

For a live check, use a dedicated test account, session, and private test chat.
Use small and large batches of disposable files and record file counts,
total bytes, elapsed time, and the final transfer summary for each run.
Repeat with `--concurrent 1`, `--concurrent 2`, and `--concurrent 3` under
comparable conditions. Use a fresh download directory for every run and
compare file hashes with the originals. Record any retries and FloodWait
delays alongside the timings.

For cancellation checks, press Ctrl+C during an active transfer and during
any naturally occurring retry or rate-limit wait. Check that completed files
are intact, incomplete downloads have been cleaned up, the prompt is usable,
and the command reports exit code 1. Repeat in a narrow terminal and with
stderr redirected to a file. Use filenames with spaces, Unicode, and
brackets to check their display.
