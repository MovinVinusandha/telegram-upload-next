import asyncio
import hashlib
import os
from contextlib import contextmanager, nullcontext
from typing import Iterable, Optional

import click
from telethon import hints, TelegramClient, utils, helpers, custom
from telethon.crypto import AES
from telethon.tl import types, functions, TLRequest
from telethon.utils import pack_bot_file_id

from telegram_upload.terminal import redact, write
from telegram_upload.transfer.concurrent import cancel_and_report, run_transfers
from telegram_upload.transfer.progress import get_progress_bar
from telegram_upload.client.transfer_client import TransferClient
from telegram_upload.exceptions import TelegramUploadDataLoss, MissingFileError, failure_reason, preserve_failure
from telegram_upload.media.processing import get_file_mime
from telegram_upload.transfer.upload import File, SplitFile
from telegram_upload.utils import grouper, async_to_sync, get_environment_integer, invoke_async

PARALLEL_UPLOAD_BLOCKS = 4
ALBUM_FILES = 10


class TelegramUploadClient(TransferClient):
    parallel_upload_blocks = PARALLEL_UPLOAD_BLOCKS

    def __init__(self, *args, **kwargs):
        self.parallel_upload_blocks = get_environment_integer(
            "TELEGRAM_UPLOAD_PARALLEL_UPLOAD_BLOCKS", self.parallel_upload_blocks, minimum=1
        )
        self.upload_semaphore = asyncio.Semaphore(self.parallel_upload_blocks)
        super().__init__(*args, **kwargs)

    def forward_to(self, message, destinations):
        for destination in destinations:
            self.forward_messages(destination, [message])

    async def _send_album_media(self, entity, media):
        entity = await self.get_input_entity(entity)
        request = functions.messages.SendMultiMediaRequest(
            entity, multi_media=media, silent=None, schedule_date=None, clear_draft=None
        )
        result = await self(request)

        random_ids = [m.random_id for m in media]
        return self._get_response_message(random_ids, result, entity)

    def send_files_as_album(self, entity, files, delete_on_success=False, print_file_id=False,
                            forward=()):
        confirmed_parts = {}
        # A fresh iterator keeps the upload source from restarting between groups.
        for files_group in grouper(ALBUM_FILES, (file for file in files)):
            prepared = []
            try:
                for file in files_group:
                    progress = self._start_upload_progress(file)
                    media = self._prepare_file(entity, file, send_as_media=True, progress=progress)
                    if media is not None:
                        prepared.append((file, media, progress))
                        if progress:
                            progress.waiting()
                    elif progress:
                        progress.finish("Failed", "Telegram did not return media")
            finally:
                for file in files_group:
                    if not file.closed:
                        file.close()
            if not prepared:
                continue

            messages = async_to_sync(self._send_album_media(entity, [media for _, media, _ in prepared]))
            if not messages or len(messages) != len(prepared) or any(message is None for message in messages):
                raise TelegramUploadDataLoss('Telegram did not confirm delivery of every album item.')
            for _, _, progress in prepared:
                if progress:
                    progress.finish("Completed")
            for (file, _, _), message in zip(prepared, messages):
                self._complete_upload(file, message, delete_on_success, print_file_id, forward, confirmed_parts)

    async def _send_file_message_async(self, entity, file, thumb, progress):
        attributes = file.file_attributes
        force_document = file.force_file or (
            get_file_mime(file.path) == 'video' and (not attributes or not file.source_at_path())
        )
        message = await invoke_async(
            self.send_file, entity, file, thumb=thumb,
            file_size=file.file_size if isinstance(file, File) else None,
            caption=file.file_caption, force_document=force_document,
            progress_callback=progress, attributes=attributes,
        )
        if message is None:
            raise TelegramUploadDataLoss('Telegram did not confirm delivery of the file.')
        if hasattr(message.media, 'document') and file.file_size != message.media.document.size:
            raise TelegramUploadDataLoss(
                'Remote document size: {} bytes (local file size: {} bytes)'.format(
                    message.media.document.size, file.file_size))
        return message

    async def _send_media(self, entity, file: File, thumb, caption, progress):
        entity = await self.get_input_entity(entity)
        caption, entities = await self._parse_message_text(caption, ())
        _, fm, _ = await self._file_to_media(
            file, force_document=file.force_file, thumb=thumb, progress_callback=progress,
            file_size=file.file_size if isinstance(file, SplitFile) else None,
            attributes=file.file_attributes if file.force_file else None, supports_streaming=True)
        if isinstance(fm, types.InputMediaUploadedPhoto):
            r = await self(functions.messages.UploadMediaRequest(
                entity, media=fm
            ))

            fm = utils.get_input_media(r.photo)
        elif isinstance(fm, types.InputMediaUploadedDocument):
            r = await self(functions.messages.UploadMediaRequest(
                entity, media=fm
            ))

            fm = utils.get_input_media(r.document)

        return types.InputSingleMedia(
            fm,
            message=caption,
            entities=entities,
            # random_id is autogenerated
        )

    def _start_upload_progress(self, file):
        if self.transfer_display is not None:
            return self.transfer_display.start(file.file_name, file.file_size)

    def send_one_file(self, entity, file: File, send_as_media: bool = False, thumb: Optional[str] = None,
                      *, progress=None):
        bar = None
        if progress is None:
            progress, bar = get_progress_bar('Uploading', file.file_name, file.file_size)
        try:
            if send_as_media:
                return async_to_sync(self._send_media(entity, file, thumb, file.file_caption, progress))
            return async_to_sync(self._send_file_message_async(entity, file, thumb, progress))
        finally:
            if bar is not None:
                bar.stop()

    @contextmanager
    def _file_thumbnail(self, file):
        thumb = None

        def remove_thumbnail():
            if thumb and not file.is_custom_thumbnail:
                try:
                    os.remove(thumb)
                except FileNotFoundError:
                    pass

        with preserve_failure(remove_thumbnail), preserve_failure(file.close):
            display = self.transfer_display
            with display.pause_live_rows() if display else nullcontext():
                thumb = file.get_thumbnail()
            yield thumb

    def _prepare_file(self, entity, file, send_as_media, progress=None):
        with self._file_thumbnail(file) as thumb:
            kwargs = {"progress": progress} if progress is not None else {}
            message = self.send_one_file(entity, file, send_as_media, thumb=thumb, **kwargs)
        if message is None and progress is None:
            write('Failed to upload file "{}"'.format(file.file_name), err=True, style='error')
        return message

    def _complete_upload(self, file, message, delete_on_success, print_file_id, forward, confirmed_parts):
        if print_file_id:
            click.echo('Uploaded successfully "{}" (file_id {})'.format(redact(file.file_name),
                                                                        pack_bot_file_id(message.media)))
        if forward:
            self.forward_to(message, forward)
        if not delete_on_success:
            return
        if isinstance(file, SplitFile):
            if file.part_count is None:
                return
            confirmed = confirmed_parts.setdefault(file.part_group, set())
            confirmed.add(file.part_index)
            if len(confirmed) != file.part_count:
                return
            del confirmed_parts[file.part_group]

        display = self.transfer_display
        with display.pause_live_rows() if display else nullcontext():
            if not file.source_at_path():
                write(f"Warning: Skipping deletion because the original file moved from {file.path!r}.",
                      err=True, style="warning")
                return
            try:
                os.remove(file.path)
            except (FileNotFoundError, NotADirectoryError):
                write(f"Warning: Skipping deletion because the original file moved from {file.path!r}.",
                      err=True, style="warning")
            else:
                write('Deleted "{}"'.format(file.path), err=True)

    def send_files(self, entity, files: Iterable[File], delete_on_success=False, print_file_id=False,
                   forward=(), send_as_media: bool = False):
        has_files = False
        messages = []
        confirmed_parts = {}
        for file in files:
            has_files = True
            progress = None if send_as_media else self._start_upload_progress(file)
            message = self._prepare_file(entity, file, send_as_media, progress=progress)
            if progress and not send_as_media:
                progress.finish("Completed" if message is not None else "Failed",
                                None if message is not None else "Telegram did not return a message")
            if message is None:
                continue
            if not send_as_media:
                self._complete_upload(file, message, delete_on_success, print_file_id, forward, confirmed_parts)
            messages.append(message)
        if not has_files:
            raise MissingFileError('Files do not exist.')
        return messages

    def send_files_concurrently(self, entity, files, concurrent, print_file_id=False):
        """Send independent files, returning confirmed messages in completion order."""
        messages = []

        async def send(file):
            progress = None

            def close_file():
                if not file.closed:
                    file.close()

            try:
                with preserve_failure(close_file):
                    progress = self._start_upload_progress(file)
                    with self._file_thumbnail(file) as thumb:
                        message = await self._send_file_message_async(entity, file, thumb, progress)
                        messages.append(message)
                        if progress:
                            progress.finish("Completed")
                    if print_file_id:
                        display = self.transfer_display
                        with display.pause_live_rows() if display else nullcontext():
                            self._complete_upload(file, message, False, print_file_id, (), {})
            except asyncio.CancelledError:
                if progress:
                    progress.finish("Cancelled")
                raise
            except Exception as error:
                if progress and not progress.finished:
                    progress.finish("Failed", failure_reason(error))
                elif progress:
                    self.transfer_display.write(
                        f"Post-upload operation failed for {progress.name}. {failure_reason(error)}", style="error"
                    )
                raise

        async_to_sync(run_transfers(files, send, concurrent))
        if not messages:
            raise MissingFileError('Files do not exist.')
        return messages

    async def upload_file(
            self: 'TelegramClient',
            file: 'hints.FileLike',
            *,
            part_size_kb: float = None,
            file_size: int = None,
            file_name: str = None,
            use_cache: type = None,
            key: bytes = None,
            iv: bytes = None,
            progress_callback: 'hints.ProgressCallback' = None) -> 'types.TypeInputFile':
        """
        Uploads a file to Telegram's servers, without sending it.

        .. note::

            Generally, you want to use `send_file` instead.

        This method returns a handle (an instance of :tl:`InputFile` or
        :tl:`InputFileBig`, as required) which can be later used before
        it expires (they are usable during less than a day).

        Uploading a file will simply return a "handle" to the file stored
        remotely in the Telegram servers, which can be later used on. This
        will **not** upload the file to your own chat or any chat at all.

        Arguments
            file (`str` | `bytes` | `file`):
                The path of the file, byte array, or stream that will be sent.
                Note that if a byte array or a stream is given, a filename
                or its type won't be inferred, and it will be sent as an
                "unnamed application/octet-stream".

            part_size_kb (`int`, optional):
                Chunk size when uploading files. The larger, the less
                requests will be made (up to 512KB maximum).

            file_size (`int`, optional):
                The size of the file to be uploaded, which will be determined
                automatically if not specified.

                If the file size can't be determined beforehand, the entire
                file will be read in-memory to find out how large it is.

            file_name (`str`, optional):
                The file name which will be used on the resulting InputFile.
                If not specified, the name will be taken from the ``file``
                and if this is not a `str`, it will be ``"unnamed"``.

            use_cache (`type`, optional):
                This parameter currently does nothing, but is kept for
                backward-compatibility (and it may get its use back in
                the future).

            key ('bytes', optional):
                In case of an encrypted upload (secret chats) a key is supplied

            iv ('bytes', optional):
                In case of an encrypted upload (secret chats) an iv is supplied

            progress_callback (`callable`, optional):
                A callback function accepting two parameters:
                ``(sent bytes, total)``.

                When sending an album, the callback will receive a number
                between 0 and the amount of files as the "sent" parameter,
                and the amount of files as the "total". Note that the first
                parameter will be a floating point number to indicate progress
                within a file (e.g. ``2.5`` means it has sent 50% of the third
                file, because it's between 2 and 3).

        Returns
            :tl:`InputFileBig` if the file size is larger than 10MB,
            `InputSizedFile <telethon.tl.custom.inputsizedfile.InputSizedFile>`
            (subclass of :tl:`InputFile`) otherwise.

        Example
            .. code-block:: python

                # Photos as photo and document
                file = await client.upload_file('photo.jpg')
                await client.send_file(chat, file)                       # sends as photo
                await client.send_file(chat, file, force_document=True)  # sends as document

                file.name = 'not a photo.jpg'
                await client.send_file(chat, file, force_document=True)  # document, new name

                # As song or as voice note
                file = await client.upload_file('song.ogg')
                await client.send_file(chat, file)                   # sends as song
                await client.send_file(chat, file, voice_note=True)  # sends as voice note
        """
        if isinstance(file, (types.InputFile, types.InputFileBig)):
            return file  # Already uploaded

        async with helpers._FileStream(file, file_size=file_size) as stream:
            # Opening the stream will determine the correct file size
            file_size = stream.file_size

            if not part_size_kb:
                part_size_kb = utils.get_appropriated_part_size(file_size)

            if part_size_kb > 512:
                raise ValueError('The part size must be less or equal to 512KB')

            part_size = int(part_size_kb * 1024)
            if part_size % 1024 != 0:
                raise ValueError(
                    'The part size must be evenly divisible by 1024')

            # Set a default file name if None was specified
            file_id = helpers.generate_random_long()
            if not file_name:
                file_name = stream.name or str(file_id)

            # If the file name lacks extension, add it if possible.
            # Else Telegram complains with `PHOTO_EXT_INVALID_ERROR`
            # even if the uploaded image is indeed a photo.
            if not os.path.splitext(file_name)[-1]:
                file_name += utils._get_extension(stream)

            # Determine whether the file is too big (over 10MB) or not
            # Telegram does make a distinction between smaller or larger files
            is_big = file_size > 10 * 1024 * 1024
            hash_md5 = hashlib.md5()

            part_count = (file_size + part_size - 1) // part_size
            if not part_count:
                raise ValueError('Cannot upload an empty file.')
            self._log[__name__].info('Uploading file of %d bytes in %d chunks of %d',
                                    file_size, part_count, part_size)

            acknowledged = 0

            async def report_part(size, total):
                nonlocal acknowledged
                acknowledged += size
                await helpers._maybe_await(progress_callback(acknowledged, total))

            pending = set()
            semaphore = self.upload_semaphore
            try:
                for part_index in range(part_count):
                    # Read the file by in chunks of size part_size
                    part = await helpers._maybe_await(stream.read(part_size))

                    if not isinstance(part, bytes):
                        raise TypeError(
                            'file descriptor returned {}, not bytes (you must '
                            'open the file in bytes mode)'.format(type(part)))

                    # `file_size` could be wrong in which case `part` may not be
                    # `part_size` before reaching the end.
                    if len(part) != part_size and part_index < part_count - 1:
                        raise ValueError(
                            'read less than {} before reaching the end; either '
                            '`file_size` or `read` are wrong'.format(part_size))

                    chunk_size = len(part)

                    # Encryption part if needed
                    if key and iv:
                        part = AES.encrypt_ige(part, key, iv)

                    if not is_big:
                        # Bit odd that MD5 is only needed for small files and not
                        # big ones with more chance for corruption, but that's
                        # what Telegram wants.
                        hash_md5.update(part)

                    # The SavePartRequest is different depending on whether
                    # the file is too large or not (over or less than 10MB)
                    if is_big:
                        request = functions.upload.SaveBigFilePartRequest(
                            file_id, part_index, part_count, part)
                    else:
                        request = functions.upload.SaveFilePartRequest(
                            file_id, part_index, part)
                    await semaphore.acquire()
                    task = self.loop.create_task(
                        self._send_file_part(
                            request, part_index, part_count, chunk_size, file_size,
                            report_part if progress_callback else None,
                        )
                    )
                    task.add_done_callback(lambda _: semaphore.release())
                    pending.add(task)
                    if len(pending) >= self.parallel_upload_blocks:
                        done, remaining = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                        await asyncio.gather(*done)
                        pending = remaining
                await asyncio.gather(*pending)
            except BaseException as error:
                await cancel_and_report(pending, error)
                raise
        if is_big:
            return types.InputFileBig(file_id, part_count, file_name)
        else:
            return custom.InputSizedFile(
                file_id, part_count, file_name, md5=hash_md5, size=file_size
            )

    # endregion

    async def _send_file_part(self, request: TLRequest, part_index: int, part_count: int, pos: int, file_size: int,
                              progress_callback: Optional['hints.ProgressCallback'] = None) -> None:
        """
        Submit the file request part to Telegram and report progress on success.

        :param request: SaveBigFilePartRequest or SaveFilePartRequest. This request will be awaited.
        :param part_index: Part index as integer. Used in logging.
        :param part_count: Total parts count as integer. Used in logging.
        :param pos: Byte count reported when the part is acknowledged.
        :param file_size: Total file size. Used for progress bar.
        :param progress_callback: Callback to use after submit the request. Optional.
        :return: None
        """
        if not await self(request):
            raise RuntimeError('Failed to upload file part {}.'.format(part_index))
        self._log[__name__].debug('Uploaded %d/%d', part_index + 1, part_count)
        if progress_callback:
            await helpers._maybe_await(progress_callback(pos, file_size))
