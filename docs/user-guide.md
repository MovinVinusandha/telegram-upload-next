# telegram-upload-next User Guide

Upload and download files with your personal Telegram account. Per-file uploads are limited to **2,000 MiB for free accounts** and **4,000 MiB for Premium accounts**. Larger files can be split and reassembled.

Movin Vinusandha maintains this independent fork of telegram-upload. Install the distribution `telegram-upload-next` and use the commands `telegram-upload` and `telegram-download`. The Python import is `telegram_upload`. Use a separate environment for the original distribution because it installs the same commands and import.

## Before installing

- Beta 3 supports CPython 3.8 through 3.15. If you are working from source, see the [project metadata](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/pyproject.toml) and [CI matrix](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/.github/workflows/test.yml).
- Have a Telegram account and access to its login code. The commands sign in as your account.
- Install FFmpeg if you want generated video thumbnails or embedded audio cover art. Run `ffmpeg -version` to check whether it is on your PATH.

## Installation methods

Choose one installation method. The package name is the same for each method.

### pip in a virtual environment

Create and activate a virtual environment first. On Linux or macOS, run:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --pre telegram-upload-next
```

On Windows, you can install and run the commands from PowerShell without activating the environment:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --pre telegram-upload-next
.\.venv\Scripts\telegram-upload.exe --help
.\.venv\Scripts\telegram-download.exe --help
```

### uv or pipx

These tools install the commands in an isolated environment. Run the command for the tool you already use.

```sh
uv tool install --prerelease allow telegram-upload-next
pipx install --pip-args=--pre telegram-upload-next
```

To install a specific beta, use its Python package version in the requirement, such as `telegram-upload-next==1.0.0b3`.

To upgrade an existing pip install to Beta 3, run `python -m pip install --upgrade 'telegram-upload-next==1.0.0b3'` in its environment.

### Release wheel

Download the wheel and `SHA256SUMS.txt` from the same release. On a system with `sha256sum`, run the following from the download directory before installing. [GitHub releases](https://github.com/MovinVinusandha/telegram-upload-next/releases)

```sh
sha256sum --ignore-missing -c SHA256SUMS.txt
python -m pip install ./telegram_upload_next-1.0.0b3-py3-none-any.whl
```

Substitute the filename of the wheel you downloaded. You can also pass the wheel path to `uv tool install` or `pipx install`.

### Source checkout

With uv installed, run:

```sh
git clone https://github.com/MovinVinusandha/telegram-upload-next.git
cd telegram-upload-next
uv python install 3.14
uv sync --locked --no-dev
uv run telegram-upload --help
uv run telegram-download --help
```

Prefix the host commands in this guide with `uv run` when using a source checkout. To install from a locally built wheel, run `uv build` and then pass the wheel in `dist/` to your installer.

### Check the installation

For a PyPI or wheel install, run the commands below from your activated virtual environment or tool PATH. For a container install, see [Docker](#docker).

```sh
telegram-upload --help
telegram-download --help
```

## First transfer

1. Sign in at [my.telegram.org](https://my.telegram.org/) and create an application under **API development tools**. Copy its API ID and API hash.
2. Run an upload from the directory containing your file. Enter the API ID and hash at the prompts, followed by your international phone number, Telegram login code, and two-step verification password if prompted.
3. Open Saved Messages in Telegram to see the upload. Run the download command from the directory where you want the files saved.

```sh
telegram-upload --force-file report.pdf
telegram-download
```

The default chat is **Saved Messages** (`me`). Later runs reuse your login session. Downloads select Telegram documents, such as PDFs and media sent as files. Use `--force-file` on upload when you want photos to be picked up by the downloader. The default download starts at the newest message and stops at the first message without a document. Use `--history` to reach older files.

## Transfer progress and results

On a terminal, both transfer commands open a compact Rich header with the version, direction, selected chat, and effective concurrency. The header includes the file count and total size when available. Uploads using `--print-file-id` omit the header and continue writing file IDs to stdout.

The dashboard shows one row per active file with its batch position, such as `[2/3]`, and a progress bar, percentage, bytes transferred, size, speed, and estimated time remaining. The batch line shows progress in bytes, aggregate speed, and elapsed time. A second line counts active, waiting, completed, failed, and cancelled files. Narrow terminals shorten filenames and reduce the metrics shown. Live speed uses recent transfer bytes and drops to zero after two seconds without new bytes.

Files start in **Preparing** and move to **Uploading** or **Downloading** as progress arrives. When Telegram asks the client to wait, **FloodWait** shows the remaining delay. **Retrying** shows a connection retry. Retry warnings include the attempt number. Restarted transfers use the latest byte count, so an earlier attempt does not inflate progress.

An upload can reach 100% while Telegram is still confirming delivery. Album items wait for confirmation of the whole album. Downloads complete after each file or part is saved. Joining, forwarding, and deletion can still report a separate error.

The final summary counts successful, failed, skipped, and cancelled files. It reports successful bytes and average throughput over the full run. Individual failure lines name the affected files and give a reason when available. Split parts count as individual transfers. When the total is unknown, streaming uploads show the file number alone, such as `[2]`.

Press Ctrl+C to stop. Completed files are preserved. Active transfers and album items that still need confirmation count as cancelled. Concurrent transfers also count known queued files as cancelled. A sequential operation that stops early can report files left unprocessed.

Redirected stderr and dumb terminals receive plain start, retry, and result lines with a summary. Capture those messages with `telegram-download --concurrent 3 2>transfer.log`. Set `NO_COLOR=1` to turn off styling colours while keeping the live dashboard on a supported terminal. Click's `--help` remains plain when redirected.

This stderr excerpt was captured from the transfer display with a simulated interruption and a disposable filename.

```text
Cancellation requested.
[1/1] Cancelled 'sample.pdf' | 0.0B/1.0KiB (0.0%) | 0.0B/s | ETA ?
Transfer summary: 1 file | 0 successful, 0 failed, 0 skipped, 1 cancelled | 0.0B transferred | 0.0s | interrupted | 0.0B/s average | Cancelled
```

## Upload

```text
telegram-upload [OPTIONS] [FILES]...
```

An explicitly requested file or glob with no matches stops the batch before sign-in. Upload checks the
destination for chat restrictions Telegram reports before sending file data. Telegram can still reject the final
send if its rules depend on the media or permissions change during the transfer.

For filenames with spaces, quote each path. Supply files directly or use interactive mode to pick them. The examples use `mychannel`, `first_chat`, and `second_chat` as placeholders for chats you can access.

```sh
telegram-upload --to mychannel report.pdf notes.txt
telegram-upload --concurrent 2 '*.mp4'
telegram-upload --directories recursive --sort ./reports
telegram-upload --caption '{file.name} ({file.size.for_humans})' report.pdf
telegram-upload --album photo1.jpg photo2.jpg
telegram-upload --large-files split backup.tar
telegram-upload --forward first_chat --forward second_chat report.pdf
```

Pass multiple paths or a quoted wildcard such as `'*.mkv'`. For chat arguments, use a username, international phone number, or a known Telegram chat ID. Upload destinations also accept invite links when your account can resolve and access the chat.

| Option | What it does |
| --- | --- |
| `--concurrent INTEGER` | Transfer up to this many independent files at once. Defaults to 1 and caps values above 3 with a warning. |
| `--to CHAT` | Upload to the specified chat. Defaults to Saved Messages. |
| `-f, --forward CHAT` | Forward each uploaded message. Repeat to add destinations. |
| `--directories fail\|recursive` | Reject directory arguments by default or upload their contents recursively. |
| `--large-files fail\|split` | Reject oversized files by default or upload numbered parts such as `backup.tar.00`. |
| `--sort` | Sort by filename. Install the `sorting` extra for natural order such as `file2` before `file10`. |
| `--caption TEXT` | Set the caption. Defaults to the filename. Templates support file names, sizes, dates, media metadata, checksums, and the current time. |
| `--force-file` | Send as a document and preserve the filename. |
| `--no-thumbnail` | Skip local thumbnail generation. Telegram may still show a preview. |
| `--thumbnail-file PATH` | Supply a custom thumbnail. Use only one thumbnail option. |
| `-a, --album` | Group compatible photos and videos into albums of up to 10 items. |
| `--print-file-id` | Print the Telegram file ID after upload. |
| `-d, --delete-on-success` | Delete each local source after successful upload. For split files, deletion waits for every part to be confirmed. |

To enable natural sorting, install `telegram-upload-next[sorting]` with pip, pipx, or uv. In a source checkout, run `uv sync --locked --no-dev --extra sorting`, then use `uv run --no-dev --extra sorting telegram-upload --sort` followed by your file paths. See the [caption reference](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/caption_format.rst) for multiline captions, escaping braces, and previewing a template locally.

### Set captions and thumbnails

A caption template is evaluated for each file. Use `{file.name}` for the filename, `{file.stem}` for the name without its extension, and `{now.date}` for the current date. Double braces to include literal braces. You can preview a template in the Python environment where the package is installed.

```sh
python -m telegram_upload.caption_formatter report.pdf '{file.name} ({file.size.for_humans})'
telegram-upload --thumbnail-file cover.jpg video.mp4
telegram-upload --no-thumbnail video.mp4
```

### Check upload results

Use `telegram-upload --print-file-id report.pdf` to print the uploaded file ID. Use `telegram-upload --delete-on-success report.pdf` only when you want the local source removed after upload.

On systems that allow moving an open file, an active upload continues reading from that open file.
If the original path no longer points to the uploaded file, deletion is skipped. A source that moved
before it was opened must be supplied at its new path. Keep the source path available throughout a
split upload because later parts open it separately.

## Download

```text
telegram-download [OPTIONS]
```

Change to your intended output directory before running the command. The downloader saves the selected files there.

```sh
telegram-download --from mychannel --history
telegram-download --concurrent 3
telegram-download --split-files join
```

| Option | What it does |
| --- | --- |
| `--concurrent INTEGER` | Transfer up to this many independent files at once. Defaults to 1 and caps values above 3 with a warning. |
| `-f, --from CHAT` | Download from the specified chat. Defaults to Saved Messages. |
| `--history` | Scan the full history for documents. Use this or interactive mode. |
| `-m, --split-files keep\|join` | Keep parts as separate files by default or reassemble consecutive parts starting at `.00`. |
| `-d, --delete-on-success` | Delete Telegram messages after their files download successfully. In join mode, part messages are deleted only after a successful join. |

Select all parts when downloading a split file. The joiner keeps parts it cannot combine and refuses to overwrite an existing joined file. Allow disk space for both the downloaded parts and the assembled file.

### Download and reassemble a large upload

```sh
telegram-upload --large-files split backup.tar
telegram-download --history --split-files join
```

The download command scans all documents in the chosen chat. To retrieve only your backup parts, use `telegram-download --interactive --split-files join` and select every part of that backup.

### Use a chat as a download queue

```sh
telegram-download --from mychannel --delete-on-success
```

This removes downloaded Telegram messages where your account has permission to delete them. Add `--history` only if you want the same action to apply to older matching messages throughout the chat.

## Concurrent transfers

Both commands accept positive integers with `--concurrent`. Zero, negative numbers, and non-integers produce a CLI usage error. For example, `--concurrent 10` prints `Warning: Maximum concurrent transfers is 3. Requested 10; using 3 instead.`

File completion and upload message order can differ from input order. Uploads use one slot with a warning when combined with `--album`, `--sort`, `--large-files split`, `--forward`, or `--delete-on-success`. Downloads use one slot with a warning for `--split-files join`. Concurrent downloads use Telegram's numbered filename suffixes when an output name is already occupied.

Retries and rate-limit waits occupy the same slot as the original file. Workers share Telegram's FloodWait cooldown and the existing per-request retry and wait limits apply. If a file raises a terminal error, the batch stops scheduling and cancels its other active transfers. Successful transfers are kept.

More slots can increase network, memory, and disk usage. Thumbnail preparation and metadata inspection can still block the event loop briefly. A shared connection, disk speed, and Telegram rate limits can limit throughput gains. Reduce the number of slots if transfers slow down or repeatedly hit rate limits.

## Interactive mode and shared options

Run `telegram-upload -i` to select files in the current directory and choose a destination. Run `telegram-download -i` to choose a chat and select documents from its history. Use Up and Down to move, Page Up and Page Down to scroll faster, Space to select, and Enter to continue. Mouse selection is also available in terminals that support it. Pass `--to` or `--from` to skip the chat picker.

| Shared option | What it does |
| --- | --- |
| `--debug` | Show exception types and stack locations on stderr. Also available for `telegram-message`. |
| `-i, --interactive` | Open the terminal picker. Upload lets you choose local files and a destination. Download lets you choose a chat and documents. |
| `--config PATH` | Read credentials and an optional session path from an existing JSON file. |
| `-p, --proxy URL` | Use the specified proxy for the Telegram connection. |
| `--help` | Show the command's options and exit without signing in. |

## Configuration and proxies

The default credentials file is `~/.config/telegram-upload.json` and the default login session is `~/.config/telegram-upload.session`. Keep both private. The CLI hides your API hash, verification code, and password while you type. Set `TELEGRAM_UPLOAD_CONFIG_DIRECTORY` before launching to move both defaults. Use `--config PATH` to select an existing JSON file with `api_id`, `api_hash`, and an optional `session` path. Give concurrent processes and different machines separate session files and sign in separately.

For example, save the following as `work.json` and substitute your API credentials. Use an absolute session path if you run commands from different directories.

```json
{
  "api_id": 123456,
  "api_hash": "replace-with-your-api-hash",
  "session": "./work-account.session"
}
```

```sh
telegram-upload --config ./work.json report.pdf
telegram-download --config ./work.json --history
```

Both commands support HTTP, SOCKS4, SOCKS5, and MTProto proxies. Use `--proxy 'socks5://user:pass@proxy.example:1080'` or `--proxy 'mtproxy://secret@proxy.example:443'`. If the flag is omitted, the first defined variable wins in this order, `TELEGRAM_UPLOAD_PROXY`, `HTTPS_PROXY`, `HTTP_PROXY`. Set `TELEGRAM_UPLOAD_PROXY` to an empty value to bypass a proxy inherited from the environment.

| Environment variable | Default | What it controls |
| --- | --- | --- |
| `TELEGRAM_UPLOAD_PARALLEL_UPLOAD_BLOCKS` | 4 | Concurrent upload chunks. Try 2 if Telegram frequently rate-limits uploads. |
| `TELEGRAM_UPLOAD_PARALLEL_DOWNLOAD_BLOCKS` | 10 | Concurrent download chunks. |
| `TELEGRAM_UPLOAD_MAX_RECONNECT_RETRIES` | 3 | Default for `telegram-upload --retries`. An explicit flag takes precedence. |
| `TELEGRAM_UPLOAD_MIN_RECONNECT_WAIT` | 2 | Initial upper bound for the connection retry delay in seconds. |
| `TELEGRAM_UPLOAD_RECONNECT_TIMEOUT` | 5 | Timeout for reopening the main connection during a retry, in seconds. |
| `FFMPEG_COMMAND` | Platform default | FFmpeg executable used for thumbnails and cover art. |

## Transfer retries and rate limits

Both transfer commands allow three additional application retries per eligible Telegram request by default.
Use `--retries 0` to disable this layer. Temporary connection errors during a file-part request retry that
same part. The delay grows exponentially with jitter and is capped at 30 seconds. Telethon still handles
its own connection recovery and eligible temporary Telegram server errors.

```sh
telegram-upload --retries 4 --max-flood-wait 90 report.pdf
telegram-download --history --retries 2 --max-flood-wait 30
```

After login, the transfer commands take over Telegram FloodWait handling from Telethon. An eligible request
can wait up to 60 seconds total by default. The wait uses Telegram's requested duration and consumes one
retry. Use `--max-flood-wait 0` to stop immediately on a rate limit. Longer waits stop the command with an
error. Already in-flight requests may finish while new requests wait. Press Ctrl+C to interrupt a delay.

Permission and argument errors, missing files, and local write failures are skipped or reported without an application retry.
When the result of sending a file or album is unclear, check Telegram before running the command again.
An explicit FloodWait rejection can be retried using the same Telegram message identifiers. Only complete
downloads are written to the final path. A new invocation starts the download from the beginning.

## Docker

The Docker image uses Python 3.14 and includes FFmpeg. From a repository checkout, mount writable directories for files and the login session.

```sh
docker build -t telegram-upload-next .
mkdir -p config
docker run --rm -it -u "$(id -u):$(id -g)" \
  -v "$PWD:/files" -v "$PWD/config:/config" \
  telegram-upload-next upload '*.mkv'
```

Use `download` in place of `upload` to save files to the mounted directory. Both subcommands accept `--concurrent` with the same limits as a host installation. The image also exposes `message`; run `docker run --rm telegram-upload-next message --help` for its options. Keep the `/config` mount to reuse your login across container runs. Quote wildcard patterns so the tool expands them inside the container. For an interactive download from Saved Messages, for example:

```sh
docker run --rm -it -u "$(id -u):$(id -g)" \
  -v "$PWD:/files" -v "$PWD/config:/config" \
  telegram-upload-next download --from me --interactive
```

## Troubleshooting

If a transfer appears stalled, check stderr for a connection retry or Telegram rate-limit wait. For redirected logs, the next update normally arrives when the item finishes or its state changes. See the retry options above to control how long the command waits.

| Symptom | What to check |
| --- | --- |
| Download exits without fetching older files | Use `--history` or interactive mode. A message without a document stops the default scan. |
| A photo is missing from the downloads | Send it as a document using `--force-file`. |
| Session database is locked | Check for another running process using the same session file. Give concurrent processes different session paths. |
| Session was revoked or Telegram reports an unregistered authorization key | Configure a new session path and sign in again. In Docker, put it in the mounted `/config` directory. |
| Telegram reports a wrong session ID | Check for another process or machine sharing the session file. If you use a proxy and transfers fail, check its settings. |
| Uploads repeatedly hit rate limits | Use `--concurrent 1` and check stderr for the wait duration. For upload chunk tuning, try `TELEGRAM_UPLOAD_PARALLEL_UPLOAD_BLOCKS=2` on Linux or macOS. In PowerShell, run `$env:TELEGRAM_UPLOAD_PARALLEL_UPLOAD_BLOCKS = '2'` before launching the command. |
| Split parts did not join | Check that all numbered parts are present and that the destination has room for the assembled file. Move any existing file with the intended output name before retrying. |
| Thumbnails are missing | Check that FFmpeg is installed and that the source format supports the preview you expect. |

If Telegram cannot stream a video, try converting it to MP4 with H.264 video and AAC audio before uploading:

```sh
ffmpeg -i input.mov -c:v libx264 -pix_fmt yuv420p -c:a aac -movflags +faststart output.mp4
```

If a source checkout stops working after its dependencies change, run `uv sync --locked` from the repository root. Include your OS, Python version, package version, and the error message when reporting a problem. Remove API credentials and session details from any logs you share. [Issue tracker](https://github.com/MovinVinusandha/telegram-upload-next/issues)

### Diagnostics and exit codes

Transfer status, warnings, errors, and optional diagnostics go to stderr. Redirected output uses plain lines.
Use `--debug` to include exception types and stack locations, including chained causes. The diagnostic
stack omits exception arguments, request payloads, source lines, and local variables. The CLI keeps
raw Telethon transport logs out of terminal output and masks recognized credentials in error messages
and transfer labels. Review filenames and other identifying information before sharing logs.
For first-time sign-in, use a terminal that can hide verification codes and passwords.

For example, a malformed configuration produces:

```text
Error: Upload failed. Invalid config file. Check that it contains valid UTF-8 JSON.
```

If Telegram rejects your API credentials, correct `api_id` and `api_hash` in the selected configuration file and
retry. The command exits and leaves the configuration file available for editing. If Telegram denies access to a
chat, verify the identifier, membership, and permissions. For missing files or permission errors, check the local path
and the permissions of the account running the command. For connection failures, check your network and proxy.

| Code | Outcome |
| --- | --- |
| 0 | Command completed. An empty download scan or a batch with skipped inputs and successful transfers can still succeed. |
| 1 | Authentication, access, configuration, connection, or other operational failure, or an interrupted command. |
| 2 | Invalid command-line usage. |
| 3 | Invalid upload file, such as a file exceeding the size limit. |
| 28 | Insufficient disk space, including a filesystem write reporting no space. |
| 29 | Transfer data loss or missing confirmation, including a download that returns no file. |
| 30 | Invalid proxy configuration. |
| 31 | Invalid environment option. |

Press Ctrl+C to interrupt a transfer. The CLI exits with status 1 and retains completed files.

A download batch can finish other files before returning 29 for an unconfirmed download. Completed files
remain available. In a concurrent batch, an exception stops pending work and may cancel active peers. Check
the summary before rerunning the whole batch. The first error determines the exit status. Additional worker
and cleanup failures appear as warnings after the transfer display closes. A rate-limit failure includes the wait Telegram requested.

## More documentation

- [Caption templates](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/caption_format.rst)
- [Supported media formats](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/supported_file_types.rst)
- [Upload benchmark results](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/docs/benchmarks/upload_benchmark.rst)
- [Contributing, tests, and release process](https://github.com/MovinVinusandha/telegram-upload-next/blob/main/CONTRIBUTING.md)
