# -*- coding: utf-8 -*-

"""Console script for telegram-upload."""
import os
import re
import sys
from contextlib import ExitStack, nullcontext, redirect_stdout
from glob import glob

import click

from telethon.errors import RPCError
from telethon.tl.types import User

from telegram_upload.cli.interactive import show_checkboxlist, show_radiolist
from telegram_upload.cli.transfer_display import TransferDisplay
from telegram_upload.client import TelegramManagerClient
from telegram_upload.client.transfer_client import DEFAULT_MAX_FLOOD_WAIT, DEFAULT_RETRIES
from telegram_upload.config import default_config, CONFIG_FILE
from telegram_upload.terminal import Command, write
from telegram_upload.transfer.concurrent import MAX_CONCURRENT, transfer_limit
from telegram_upload.transfer.download import KeepDownloadSplitFiles, JoinDownloadSplitFiles, get_message_file_attribute
from telegram_upload.exceptions import (
    SESSION_ERRORS,
    MissingFileError,
    TelegramInvalidFile,
    TelegramUploadError,
    diagnostics,
    failure_reason,
    preserve_failure,
)
from telegram_upload.transfer.upload import NoDirectoriesFiles, RecursiveFiles, NoLargeFiles, SplitFiles
from telegram_upload.utils import async_to_sync, amap, sync_to_async_iterator


try:
    from natsort import natsorted
except ImportError:
    natsorted = None


DIRECTORY_MODES = {
    'fail': NoDirectoriesFiles,
    'recursive': RecursiveFiles,
}
LARGE_FILE_MODES = {
    'fail': NoLargeFiles,
    'split': SplitFiles,
}
DOWNLOAD_SPLIT_FILE_MODES = {
    'keep': KeepDownloadSplitFiles,
    'join': JoinDownloadSplitFiles,
}



def concurrent_option(command):
    return click.option(
        "--concurrent", type=click.IntRange(min=1), default=1, show_default=True,
        help="Simultaneous file transfers. Values above 3 are reduced to 3 with a warning.",
    )(command)


def effective_concurrency(requested, sequential=False):
    limit = transfer_limit(requested)
    if requested > MAX_CONCURRENT:
        write(
            f"Warning: Maximum concurrent transfers is {MAX_CONCURRENT}. Requested {requested}; using {limit} instead.",
            err=True, style="warning",
        )
    if limit > 1 and sequential:
        write(f"Warning: {sequential} require sequential transfers; using 1.", err=True, style="warning")
        return 1
    return limit

def start_client(client):
    # Telethon's sign-in banner prints the account name directly to stdout.
    # The CLI's account prompts use stderr and remain visible.
    with open(os.devnull, "w") as sink, redirect_stdout(sink):
        client.start()


def get_file_display_name(message):
    display_name_parts = []
    is_document = message.document
    if is_document and message.document.mime_type:
        display_name_parts.append(message.document.mime_type.split('/')[0])
    if is_document:
        filename = get_message_file_attribute(message)
        if filename:
            display_name_parts.append(filename.file_name)
    if message.text:
        display_name_parts.append(f'[{message.text}]' if display_name_parts else message.text)
    from_user = message.sender and isinstance(message.sender, User)
    if from_user:
        display_name_parts.append('by')
    if from_user and message.sender.first_name:
        display_name_parts.append(message.sender.first_name)
    if from_user and message.sender.last_name:
        display_name_parts.append(message.sender.last_name)
    if from_user and message.sender.username:
        display_name_parts.append(f'@{message.sender.username}')
    display_name_parts.append(f'{message.date}')
    return ' '.join(display_name_parts)


async def interactive_select_files(client, entity: str):
    iterator = client.iter_files(entity)
    iterator = amap(lambda x: (x, get_file_display_name(x)), iterator,)
    return await show_checkboxlist(iterator)


async def interactive_select_local_files():
    iterator = filter(lambda x: os.path.isfile(x) and os.path.lexists(x), os.listdir('.'))
    iterator = sync_to_async_iterator(map(lambda x: (x, x), iterator))
    return await show_checkboxlist(iterator, 'Not files were found in the current directory '
                                             '(subdirectories are not supported). Exiting...')


async def interactive_select_dialog(client):
    iterator = client.iter_dialogs()
    iterator = amap(lambda x: (x, x.name), iterator,)
    value = await show_radiolist(iterator, 'Not dialogs were found in your Telegram session. '
                                           'Have you started any conversations?')
    return value.id if value else None


class MutuallyExclusiveOption(click.Option):
    def __init__(self, *args, **kwargs):
        self.mutually_exclusive = set(kwargs.pop('mutually_exclusive', []))
        help = kwargs.get('help', '')
        if self.mutually_exclusive:
            kwargs['help'] = help + (
                ' NOTE: This argument is mutually exclusive with'
                ' arguments: [{}].'.format(self.mutually_exclusive_text)
            )
        super(MutuallyExclusiveOption, self).__init__(*args, **kwargs)

    def handle_parse_result(self, ctx, opts, args):
        if self.mutually_exclusive.intersection(opts) and self.name in opts:
            raise click.UsageError(
                "Illegal usage: `{}` is mutually exclusive with "
                "arguments `{}`.".format(
                    self.name,
                    self.mutually_exclusive_text
                )
            )

        return super(MutuallyExclusiveOption, self).handle_parse_result(
            ctx,
            opts,
            args
        )

    @property
    def mutually_exclusive_text(self):
        return ', '.join([x.replace('_', '-') for x in self.mutually_exclusive])


def upload_file_stat(path):
    try:
        return os.stat(path)
    except FileNotFoundError as error:
        raise MissingFileError(f"Upload file {path!r} does not exist. Check the path.") from error


def upload_paths(patterns):
    paths = []
    for pattern in patterns:
        try:
            os.stat(pattern)
        except FileNotFoundError as error:
            matches = [] if os.path.lexists(pattern) else sorted(glob(pattern))
            if not matches:
                raise MissingFileError(f"Upload file {pattern!r} does not exist. Check the path.") from error
            for path in matches:
                upload_file_stat(path)
            paths.extend(matches)
        else:
            paths.append(pattern)
    return paths


@click.command(cls=Command, epilog="Example: telegram-upload --concurrent 2 '*.mp4'")
@concurrent_option
@click.argument('files', nargs=-1)
@click.option('--to', default=None, help='Phone number, username, invite link or "me" (saved messages). '
                                         'By default "me".')
@click.option('--config', default=None, help='Configuration file to use. By default "{}".'.format(CONFIG_FILE))
@click.option('-d', '--delete-on-success', is_flag=True, help='Delete local file after successful upload.')
@click.option('--print-file-id', is_flag=True, help='Print the id of the uploaded file after the upload.')
@click.option('--force-file', is_flag=True, help='Force send as a file. The filename will be preserved '
                                                 'but the preview will not be available.')
@click.option('-f', '--forward', multiple=True, help='Forward the file to a chat (alias or id) or user (username, '
                                                     'mobile or id). This option can be used multiple times.')
@click.option('--directories', default='fail', type=click.Choice(list(DIRECTORY_MODES.keys())),
              help='Defines how to process directories. By default directories are not accepted and will raise an '
                   'error.')
@click.option('--large-files', default='fail', type=click.Choice(list(LARGE_FILE_MODES.keys())),
              help='Defines how to process large files unsupported for Telegram. By default large files are not '
                   'accepted and will raise an error.')
@click.option('--caption', type=str, help='Change file description. By default the file name.')
@click.option('--no-thumbnail', is_flag=True, cls=MutuallyExclusiveOption, mutually_exclusive=["thumbnail_file"],
              help='Disable thumbnail generation. For some known file formats, Telegram may still generate a '
                   'thumbnail or show a preview.')
@click.option('--thumbnail-file', default=None, cls=MutuallyExclusiveOption, mutually_exclusive=["no_thumbnail"],
              help='Path to the preview file to use for the uploaded file.')
@click.option('-p', '--proxy', default=None,
              help='Use an http proxy, socks4, socks5 or mtproxy. For example socks5://user:pass@1.2.3.4:8080 '
                   'for socks5 and mtproxy://secret@1.2.3.4:443 for mtproxy.')
@click.option('-a', '--album', is_flag=True,
              help='Send video or photos as an album.')
@click.option('-i', '--interactive', is_flag=True,
              help='Use interactive mode.')
@click.option('--sort', is_flag=True,
              help='Sort files by name before upload it. Install the natsort Python package for natural sorting.')
@click.option(
    "--retries",
    type=click.IntRange(min=0),
    default=DEFAULT_RETRIES,
    show_default=True,
    envvar="TELEGRAM_UPLOAD_MAX_RECONNECT_RETRIES",
    help="Additional retries per eligible request. Use 0 to disable application retries.",
)
@click.option(
    "--max-flood-wait",
    type=click.IntRange(min=0),
    default=DEFAULT_MAX_FLOOD_WAIT,
    show_default=True,
    help="Maximum automatic Telegram rate-limit wait in seconds per request. Use 0 to disable waiting.",
)
@diagnostics("Upload")
def upload(files, to, config, delete_on_success, print_file_id, force_file, forward, directories, large_files, caption,
           no_thumbnail, thumbnail_file, proxy, album, interactive, sort, retries, max_flood_wait, concurrent=1):
    """Upload one or more files to Telegram using your personal account.
    The per-file upload limit is 2,000 MiB for free users and 4,000 MiB for Premium users.
    By default, they will be saved in your saved messages.
    """
    limit = effective_concurrency(
        concurrent,
        "Albums, sorting, splitting, forwarding, and upload deletion"
        if album or sort or large_files == "split" or forward or delete_on_success else False,
    )
    if interactive and not files:
        write('Select the local files to upload:')
        write('[SPACE] Select file [ENTER] Next step')
        files = async_to_sync(interactive_select_local_files())
        if not files:
            return
    paths = upload_paths(files)
    if not paths:
        raise MissingFileError("Choose at least one file to upload.")
    if thumbnail_file:
        try:
            os.stat(thumbnail_file)
        except FileNotFoundError as error:
            raise MissingFileError(f"Thumbnail file {thumbnail_file!r} does not exist. Check --thumbnail-file.") from error

    client = TelegramManagerClient(config or default_config(), proxy=proxy)
    with ExitStack() as stack:
        stack.enter_context(preserve_failure(client.disconnect))
        start_client(client)
        display = stack.enter_context(TransferDisplay("Uploading"))
        display.concurrency = limit
        client.transfer_display = display
        client.configure_transfer_retries(retries, max_flood_wait, display.retry)
        if interactive and to is None:
            write('Select the recipient dialog of the files:')
            write('[SPACE] Select dialog [ENTER] Next step')
            to = async_to_sync(interactive_select_dialog(client))
        elif to is None:
            to = 'me'
        if to is None:
            return
        if isinstance(to, str) and to.lstrip("-+").isdigit():
            to = int(to)
        if directories == 'fail' and large_files == 'fail':
            display.total = len(paths)

        def valid(file):
            if upload_file_stat(file).st_size:
                return True
            write(f"Skipping {file!r} because it is empty.", err=True, style="warning")
            display.start(file, None, announce=False).finish("Skipped")
            return False

        files = filter(valid, paths)
        files = DIRECTORY_MODES[directories](client, files)
        files = list(files)
        if not files:
            raise MissingFileError("No uploadable files were found.")
        client.check_upload_destination(to, files, force_file=force_file)
        if no_thumbnail:
            thumbnail = False
        elif thumbnail_file:
            thumbnail = thumbnail_file
        else:
            thumbnail = None
        total_size = None
        if limit > 1:
            total_size = 0
            display.total = len(files) + display.index
            for path in files:
                size = os.path.getsize(path)
                total_size += size
                if size > client.max_file_size:
                    raise TelegramInvalidFile(f'"{path}" file is too large for Telegram.', path=path)
            display.status()

        files_cls = LARGE_FILE_MODES[large_files]
        files = files_cls(client, files, caption=caption, thumbnail=thumbnail, force_file=force_file)
        if large_files == 'fail' and limit == 1:
            # Validate now
            files = list(files)
        if sort and natsorted:
            files = natsorted(files, key=lambda x: x.name)
        elif sort:
            files = sorted(files, key=lambda x: x.name)
        if isinstance(files, list):
            display.total = len(files) + display.index
            try:
                total_size = sum(file.file_size for file in files)
            except OSError:
                total_size = None
        display.header(to, total_size=total_size, enabled=not print_file_id)
        if album:
            client.send_files_as_album(to, files, delete_on_success, print_file_id, forward)
        elif limit > 1:
            client.send_files_concurrently(to, files, limit, print_file_id)
        else:
            client.send_files(to, files, delete_on_success, print_file_id, forward)


@click.command(cls=Command, epilog='Example: telegram-download --from @example --concurrent 3')
@concurrent_option
@click.option('--from', '-f', 'from_', default='',
              help='Phone number, username, chat id or "me" (saved messages). By default "me".')
@click.option('--config', default=None, help='Configuration file to use. By default "{}".'.format(CONFIG_FILE))
@click.option('-d', '--delete-on-success', is_flag=True,
              help='Delete telegram message after successful download. Useful for creating a download queue.')
@click.option('-p', '--proxy', default=None,
              help='Use an http proxy, socks4, socks5 or mtproxy. For example socks5://user:pass@1.2.3.4:8080 '
                   'for socks5 and mtproxy://secret@1.2.3.4:443 for mtproxy.')
@click.option('-m', '--split-files', default='keep', type=click.Choice(list(DOWNLOAD_SPLIT_FILE_MODES.keys())),
              help='Defines how to download large files split in Telegram. By default the files are not merged.')
@click.option('-i', '--interactive', is_flag=True,
              help='Use interactive mode.')
@click.option('--history', is_flag=True, cls=MutuallyExclusiveOption, mutually_exclusive=['interactive'],
              help='Scan the full chat history for files.')
@click.option(
    "--retries",
    type=click.IntRange(min=0),
    default=DEFAULT_RETRIES,
    show_default=True,
    help="Additional retries per eligible request. Use 0 to disable application retries.",
)
@click.option(
    "--max-flood-wait",
    type=click.IntRange(min=0),
    default=DEFAULT_MAX_FLOOD_WAIT,
    show_default=True,
    help="Maximum automatic Telegram rate-limit wait in seconds per request. Use 0 to disable waiting.",
)
@diagnostics("Download")
def download(from_, config, delete_on_success, proxy, split_files, interactive, history=False,
             retries=DEFAULT_RETRIES, max_flood_wait=DEFAULT_MAX_FLOOD_WAIT, concurrent=1):
    """Download files from a chat, defaulting to Saved Messages.

    Queue mode stops at the first message without a file. Use --history to scan older messages.
    Use --delete-on-success to remove each downloaded message from the chat.
    """
    limit = effective_concurrency(
        concurrent,
        "Joined downloads" if split_files == "join" else False,
    )
    client = TelegramManagerClient(config or default_config(), proxy=proxy)
    with ExitStack() as stack:
        stack.enter_context(preserve_failure(client.disconnect))
        start_client(client)
        display = stack.enter_context(TransferDisplay("Downloading"))
        display.concurrency = limit
        client.transfer_display = display
        client.configure_transfer_retries(retries, max_flood_wait, display.retry)
        if not interactive and not from_:
            from_ = 'me'
        elif isinstance(from_, str)  and from_.lstrip("-+").isdigit():
            from_ = int(from_)
        elif interactive and not from_:
            write('Select the dialog of the files to download:')
            write('[SPACE] Select dialog [ENTER] Next step')
            from_ = async_to_sync(interactive_select_dialog(client))
        if interactive:
            write('Select all files to download:')
            write('[SPACE] Select files [ENTER] Download selected files')
            messages = async_to_sync(interactive_select_files(client, from_))
        else:
            finding = (
                display.console.status("Finding Telegram files", spinner_style="info")
                if display.interactive and display.unicode else nullcontext()
            )
            with finding:
                messages = list(client.find_files(from_, history=history))
        messages_cls = DOWNLOAD_SPLIT_FILE_MODES[split_files]
        messages = list(messages)
        display.total = len(messages)
        sizes = [getattr(getattr(message, "document", None), "size", None) for message in messages]
        display.header(from_, total_size=sum(sizes) if all(isinstance(size, int) for size in sizes) else None)
        download_files = messages_cls(reversed(messages))
        if limit > 1:
            display.status()
            client.download_files_concurrently(from_, download_files, limit, delete_on_success)
        else:
            client.download_files(from_, download_files, delete_on_success)


def _message_destination(value):
    # Leave international phone numbers as strings for Telethon's contact lookup.
    if re.fullmatch(r"-?[0-9]+", value):
        return int(value)
    return value


@click.command(cls=Command, epilog="Example: telegram-message --to me 'Hello'")
@click.argument("messages", nargs=-1, required=True)
@click.option("--to", help="Username, chat ID, international phone number, or chat link. Defaults to Saved Messages.")
@click.option("--config", help=f"Configuration file to use. Defaults to {CONFIG_FILE}.")
@click.option(
    "-pm",
    "--parse-mode",
    type=click.Choice(["text", "markdown", "html"], case_sensitive=False),
    default="text",
    show_default=True,
    help="Formatting to apply to each message.",
)
@click.option("-f", "--forward", multiple=True, help="Forward each sent message to this chat. Repeat for more chats.")
@click.option("-p", "--proxy", help="Proxy URL. Supports HTTP, SOCKS4, SOCKS5, and MTProto.")
@click.option("-i", "--interactive", is_flag=True, help="Choose the destination in the terminal.")
@diagnostics("Send message")
def message(messages, to, config, parse_mode, forward, proxy, interactive):
    """Send one or more text messages using your Telegram account."""
    if any(not text.strip() for text in messages):
        raise click.UsageError("Messages must contain text.")

    destination = _message_destination(to) if to is not None else "me"
    forward_destinations = tuple(_message_destination(value) for value in forward)
    client = TelegramManagerClient(config or default_config(), proxy=proxy)
    with ExitStack() as stack:
        stack.enter_context(preserve_failure(client.disconnect))
        start_client(client)
        if interactive and to is None:
            write("Select the recipient dialog of the messages:")
            write("[SPACE] Select dialog [ENTER] Send")
            destination = async_to_sync(interactive_select_dialog(client))
            if destination is None:
                return

        mode = None if parse_mode == "text" else parse_mode
        for index, text in enumerate(messages, start=1):
            sent_message = None
            try:
                sent_message = client.send_message(destination, text, parse_mode=mode)
                if sent_message is None:
                    raise click.ClickException(f"Telegram did not confirm delivery of message {index}.")
                for chat in forward_destinations:
                    if client.forward_messages(chat, sent_message) is None:
                        raise click.ClickException(f"Message {index} was sent, but Telegram did not confirm forwarding.")
            except SESSION_ERRORS:
                raise
            except (RPCError, ValueError, OSError) as error:
                if sent_message is None:
                    failure = f"Could not send message {index}."
                else:
                    failure = f"Message {index} was sent, but forwarding failed."
                raise TelegramUploadError(f"{failure} {failure_reason(error)}") from error


upload_cli = upload
download_cli = download
message_cli = message


def main():
    sys.argv[0] = re.sub(r'(-script\.pyw|\.exe)?$', '', sys.argv[0])
    commands = {'upload': upload_cli, 'download': download_cli, 'message': message_cli}
    if len(sys.argv) < 2:
        write(f"A command is required. Available commands: {', '.join(commands)}", err=True, style="error")
        sys.exit(1)
    if sys.argv[1] not in commands:
        write(f"Invalid command. Available commands: {', '.join(commands)}", err=True, style="error")
        sys.exit(1)
    fn = commands[sys.argv[1]]
    sys.argv = [sys.argv[0]] + sys.argv[2:]
    sys.exit(fn())
