# telegram-upload-next 1.0.0-beta.1

This is the first beta of telegram-upload-next, Movin Vinusandha’s independently maintained fork of Nekmo’s telegram-upload. It retains the `telegram-upload` and `telegram-download` commands and the `telegram_upload` Python import. The distribution is `telegram-upload-next` and its Python package version is `1.0.0b1`.

## What changed

- Packaging now uses Hatchling and uv. The lockfile and CI matrix cover CPython 3.8 through 3.14. Runtime dependencies include Telethon 1.46. The Docker build uses Python 3.14, includes FFmpeg, and runs as a non-root user.
- Uploads keep local sources until delivery and requested forwarding succeed. Multipart failures cancel pending work, and parallel downloads publish files after all parts complete. Split downloads validate and assemble parts before cleanup.
- Album options and split captions are preserved. Quoted wildcards expand, interactive download pages retain their files, and incomplete video metadata falls back to a document upload. Login and invalid-session errors are clearer. Video thumbnails and embedded audio cover art are handled by FFmpeg.
- Use `telegram-download --history` to scan beyond messages without files. The CLI, media, transfer, and connection code now live in focused modules with compatibility imports for legacy paths.

## Installation

Download the wheel from the release assets and install it in a dedicated environment.

```sh
uv tool install ./telegram_upload_next-1.0.0b1-py3-none-any.whl
telegram-upload --help
telegram-download --help
```

To run from source, check out the release tag and run `uv sync --locked`. See the README for Docker and Telegram account setup.

## Compatibility and limitations

- Use CPython 3.8 through 3.14. The fork and upstream distributions share command and import names, so install them in separate environments.
- Telegram account credentials and a personal session are required for transfers. Keep the configuration and session files private.
- Telegram limits each upload to 2,000 MiB for free accounts and 4,000 MiB for Premium accounts. Use `--large-files split` for larger files and `--split-files join` on download.
- FFmpeg must be on PATH for generated video thumbnails and embedded audio cover extraction. Docker bind mounts must be writable by the selected container user.
- The beta verification uses credential-free tests. See the live-transfer checklist below if validating an account before rollout.

## Credits

Nekmo and the upstream contributors created the original telegram-upload. This fork preserves their attribution, historical changelog, and MIT license. [Original project](https://github.com/Nekmo/telegram-upload)

## Maintainer live-transfer checklist

Use a dedicated test account or private chat and disposable files. The commands below use Saved Messages, so keep unrelated recent attachments out of the test account. Enter the API credentials and login details at the prompts.

```sh
uv sync --locked
scratch=$(mktemp -d)
mkdir -m 700 "$scratch/config"
mkdir "$scratch/out"
export TELEGRAM_UPLOAD_CONFIG_DIRECTORY="$scratch/config"
printf 'telegram-upload-next beta smoke\n' > "$scratch/smoke.txt"
uv run --locked telegram-upload --to me --caption 'Beta smoke {file.name}' "$scratch/smoke.txt"
(
  cd "$scratch/out"
  "$OLDPWD/.venv/bin/telegram-download" --from me
)
cmp "$scratch/smoke.txt" "$scratch/out/smoke.txt"
```

- Run both commands again to verify session reuse. In Telegram, add a text-only message after the smoke upload, then check default download stopping behavior and run `telegram-download --from me --history` in a fresh directory on the dedicated account.
- Run `telegram-download --from me --interactive` and select the smoke file. Test an album of disposable media with `telegram-upload --to me --album 'test-media/*.jpg'` and check its captions. Check a disposable video thumbnail with FFmpeg available.
- If upload bandwidth permits, upload a disposable file just above the account limit with `telegram-upload --to me --large-files split path/to/file`. Download it with `telegram-download --from me --split-files join` in a fresh directory and compare hashes. Test deletion flags only on disposable fixtures.
- Remove the test messages and private scratch data after verification.
