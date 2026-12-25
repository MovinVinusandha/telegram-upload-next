import asyncio
import inspect
import io
import os
import pathlib
import sys
import tempfile
from contextlib import ExitStack
from contextvars import ContextVar
from functools import partial
from typing import Iterable

import typing

from telethon import hints, TelegramClient, utils, helpers
from telethon.client.downloads import MIN_CHUNK_SIZE
from telethon.crypto import AES

from telegram_upload.client.transfer_client import TransferClient
from telegram_upload.transfer.concurrent import cancel_and_report, run_transfers
from telegram_upload.terminal import write
from telegram_upload.transfer.progress import get_progress_bar
from telegram_upload.transfer.download import DownloadFile
from telegram_upload.exceptions import TelegramUploadDataLoss, TelegramUploadNoSpaceError, failure_reason, preserve_failure
from telegram_upload.utils import free_disk_usage, sizeof_fmt, get_environment_integer, grouper, async_to_sync, invoke_async


if sys.version_info < (3, 10):
    from telegram_upload._compat import anext


PARALLEL_DOWNLOAD_BLOCKS = 10
_download_reservation = ContextVar('download_reservation', default=None)


class TelegramDownloadClient(TransferClient):
    def find_files(self, entity, *, history=False):
        for message in self.iter_messages(entity):
            if message.document:
                yield message
            elif not history:
                break

    async def iter_files(self, entity):
        async for message in self.iter_messages(entity=entity):
            if message.document:
                yield message

    def download_files(self, entity, download_files: Iterable[DownloadFile], delete_on_success: bool = False):
        pending_parts = []
        unconfirmed = False
        for download_file in download_files:
            item = None
            if self.transfer_display is not None:
                item = self.transfer_display.start(download_file.file_name, download_file.size)
            if download_file.size is not None and download_file.size > free_disk_usage():
                raise TelegramUploadNoSpaceError(
                    'There is no disk space to download "{}". Space required: {}'.format(
                        download_file.file_name, sizeof_fmt(download_file.size - free_disk_usage())
                    )
                )
            bar = None
            if item is None:
                progress, bar = get_progress_bar('Downloading', download_file.file_name, download_file.size)
            else:
                progress = item
            try:
                file_name = async_to_sync(invoke_async(
                    self.download_media, download_file.message, progress_callback=progress
                ))
                download_file.set_download_file_name(file_name)
                unconfirmed |= not bool(file_name)
                if item is not None:
                    item.finish("Completed" if file_name else "Failed", None if file_name else "No file was returned")
                elif file_name:
                    bar.stop()
                    write(f"Downloaded {file_name!r}", style="success", err=True)
            finally:
                if bar is not None:
                    bar.stop()
            if delete_on_success and file_name:
                if download_file.join_strategy is None:
                    self.delete_messages(entity, [download_file.message])
                else:
                    pending_parts.append(download_file)

        if pending_parts:
            messages = [part.message for part in pending_parts if part.join_strategy.joined]
            if messages:
                self.delete_messages(entity, messages)

        if unconfirmed:
            raise TelegramUploadDataLoss("Telegram did not return a file for one or more downloads.")

    @staticmethod
    def _get_proper_filename(file, kind, extension, date=None, possible_names=None):
        filename = TelegramClient._get_proper_filename(file, kind, extension, date, possible_names)
        reservation = _download_reservation.get()
        if reservation is not None:
            # Let Telethon see in-flight destinations as occupied. Its normal
            # suffix selection then works for both existing and active files.
            with open(filename, 'xb'):
                pass
            reservation.append(filename)
        return filename

    def download_files_concurrently(self, entity, files, concurrent, delete_on_success=False):
        reserved_bytes = 0
        unconfirmed = False

        async def download(download_file):
            nonlocal reserved_bytes, unconfirmed
            size = download_file.size or 0
            progress = None
            reservation = []
            token = _download_reservation.set(reservation)
            file_name = None
            remaining = size
            reserved_bytes += remaining

            def update(current, total):
                nonlocal remaining, reserved_bytes
                updated = max(0, size - current)
                reserved_bytes += updated - remaining
                remaining = updated
                if progress:
                    progress(current, total)

            def release_reservations():
                with ExitStack() as stack:
                    for path in reservation:
                        unlink = partial(pathlib.Path(path).unlink, missing_ok=True)
                        stack.enter_context(preserve_failure(unlink))

            try:
                with preserve_failure(release_reservations):
                    if self.transfer_display is not None:
                        progress = self.transfer_display.start(download_file.file_name, download_file.size)
                    available = free_disk_usage()
                    if reserved_bytes > available:
                        raise TelegramUploadNoSpaceError(
                            f'There is no disk space to download "{download_file.file_name}". '
                            f'Space required: {sizeof_fmt(reserved_bytes - available)}'
                        )
                    file_name = await invoke_async(
                        self.download_media, download_file.message, progress_callback=update
                    )
                    download_file.set_download_file_name(file_name)
                    unconfirmed |= not bool(file_name)
                    if progress:
                        progress.finish("Completed" if file_name else "Failed", None if file_name else "No file was returned")
                    if delete_on_success and file_name:
                        await invoke_async(self.delete_messages, entity, [download_file.message])
            except asyncio.CancelledError:
                if progress:
                    progress.finish("Cancelled")
                raise
            except Exception as error:
                if progress and not progress.finished:
                    progress.finish("Failed", failure_reason(error))
                elif progress:
                    self.transfer_display.write(
                        f"Post-download operation failed for {progress.name}. {failure_reason(error)}", style="error"
                    )
                raise
            finally:
                reserved_bytes -= remaining
                _download_reservation.reset(token)

        async_to_sync(run_transfers(files, download, concurrent))
        if unconfirmed:
            raise TelegramUploadDataLoss("Telegram did not return a file for one or more downloads.")

    async def _download_file(
            self: 'TelegramClient',
            input_location: 'hints.FileLike',
            file: 'hints.OutFileLike' = None,
            *,
            part_size_kb: float = None,
            file_size: int = None,
            progress_callback: 'hints.ProgressCallback' = None,
            dc_id: int = None,
            key: bytes = None,
            iv: bytes = None,
            msg_data: tuple = None) -> typing.Optional[bytes]:
        if not part_size_kb:
            if not file_size:
                part_size_kb = 64  # Reasonable default
            else:
                part_size_kb = utils.get_appropriated_part_size(file_size)

        part_size = int(part_size_kb * 1024)
        if part_size % MIN_CHUNK_SIZE != 0:
            raise ValueError(
                'The part size must be evenly divisible by 4096.')

        if isinstance(file, pathlib.Path):
            file = str(file.absolute())

        in_memory = file is None or file is bytes
        temporary_path = None
        if in_memory:
            f = io.BytesIO()
        elif isinstance(file, str):
            file = os.path.abspath(file)
            helpers.ensure_parent_dir_exists(file)
            f = tempfile.NamedTemporaryFile(mode='wb', dir=os.path.dirname(file), delete=False)
            temporary_path = f.name
        else:
            f = file

        try:
            async for chunk in self._iter_download_chunks(input_location, part_size, dc_id, msg_data, file_size):
                if iv and key:
                    chunk = AES.decrypt_ige(chunk, key, iv)
                r = f.write(chunk)
                if inspect.isawaitable(r):
                    await r

                if progress_callback:
                    r = progress_callback(f.tell(), file_size)
                    if inspect.isawaitable(r):
                        await r

            # Not all IO objects have flush (see #1227)
            if callable(getattr(f, 'flush', None)):
                f.flush()

            if in_memory:
                return f.getvalue()
            if temporary_path is not None:
                downloaded_size = f.tell()
                if file_size is not None and downloaded_size != file_size:
                    raise TelegramUploadDataLoss(
                        f'Downloaded {downloaded_size} bytes, expected {file_size}.'
                    )
                f.close()
                os.replace(temporary_path, file)
                temporary_path = None
                reservation = _download_reservation.get()
                if reservation:
                    reservation.clear()
        finally:
            if temporary_path is not None:
                try:
                    f.close()
                finally:
                    os.unlink(temporary_path)
            elif in_memory:
                f.close()

    async def _iter_download_chunks(self, input_location, part_size, dc_id, msg_data, file_size):
        if file_size is None:
            iterator = self._iter_download(input_location, request_size=part_size, dc_id=dc_id, msg_data=msg_data)
            async with iterator:
                async for chunk in iterator:
                    yield chunk
            return

        download_tasks = self._iter_download_chunk_tasks(input_location, part_size, dc_id, msg_data, file_size)
        parallel_blocks = get_environment_integer(
            "TELEGRAM_UPLOAD_PARALLEL_DOWNLOAD_BLOCKS", PARALLEL_DOWNLOAD_BLOCKS, minimum=1
        )
        for tasks in grouper(parallel_blocks, download_tasks):
            try:
                parts = await asyncio.gather(*tasks)
            except BaseException as error:
                await cancel_and_report(tasks, error)
                raise
            chunk = b''.join(filter(bool, parts))
            if not chunk:
                break
            yield chunk

    def _iter_download_chunk_tasks(self, input_location, part_size, dc_id, msg_data, file_size):
        async def download_chunk(offset):
            iterator = self._iter_download(
                input_location, offset=offset, request_size=part_size, dc_id=dc_id, msg_data=msg_data
            )
            async with iterator as chunks:
                return await anext(chunks)

        for offset in range(0, file_size, part_size):
            yield self.loop.create_task(download_chunk(offset))
