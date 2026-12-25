import datetime
import mimetypes
import math
import os
from io import FileIO, SEEK_SET
from typing import Optional, Union, TYPE_CHECKING

from telegram_upload.terminal import write
from hachoir.metadata.metadata import RootMetadata
from hachoir.metadata.video import MP4Metadata
from telethon.tl.types import DocumentAttributeVideo, DocumentAttributeFilename

from telegram_upload.transfer.captions import CaptionFormatter, FilePath
from telegram_upload.exceptions import TelegramInvalidFile, ThumbError
from telegram_upload.media.processing import get_file_mime as get_file_mime, get_file_thumb as get_file_thumb
from telegram_upload.media.processing import video_metadata
from telegram_upload.utils import scantree, truncate

mimetypes.init()


if TYPE_CHECKING:
    from telegram_upload.client import TelegramManagerClient


def is_valid_file(file, error_logger=None):
    error_message = None
    if not os.path.lexists(file):
        error_message = 'Skipping "{}" because the file does not exist. Check the path.'.format(file)
    elif not os.path.getsize(file):
        error_message = 'Skipping "{}" because it is empty.'.format(file)
    if error_message and error_logger is not None:
        error_logger(error_message)
    return error_message is None


def metadata_has(metadata: RootMetadata, key: str):
    try:
        return metadata.has(key)
    except ValueError:
        return False


def get_file_attributes(file):
    attrs = []
    mime = get_file_mime(file)
    if mime == 'video':
        metadata = video_metadata(file)
        video_meta = metadata
        meta_groups = None
        if hasattr(metadata, '_MultipleMetadata__groups'):
            # Is mkv
            meta_groups = metadata._MultipleMetadata__groups
        if meta_groups and not metadata_has(metadata, 'width'):
            video_meta = next((meta_groups[key] for key in meta_groups._key_list if key.startswith('video')),
                              metadata)
        if (metadata is not None and metadata_has(metadata, 'duration')
                and metadata_has(video_meta, 'width') and metadata_has(video_meta, 'height')):
            supports_streaming = isinstance(video_meta, MP4Metadata)
            attrs.append(DocumentAttributeVideo(
                metadata.get('duration').seconds,
                video_meta.get('width'),
                video_meta.get('height'),
                False,
                supports_streaming,
            ))
    return attrs


class UploadFilesBase:
    def __init__(self, client: 'TelegramManagerClient', files, thumbnail: Union[str, bool, None] = None,
                 force_file: bool = False, caption: Union[str, None] = None):
        self._iterator = None
        self.client = client
        self.files = files
        self.thumbnail = thumbnail
        self.force_file = force_file
        self.caption = caption

    def get_iterator(self):
        raise NotImplementedError

    def __iter__(self):
        self._iterator = self.get_iterator()
        return self

    def __next__(self):
        if self._iterator is None:
            self._iterator = self.get_iterator()
        return next(self._iterator)


class RecursiveFiles(UploadFilesBase):

    def get_iterator(self):
        for file in self.files:
            if os.path.isdir(file):
                yield from map(lambda file: file.path,
                               filter(lambda x: not x.is_dir(), scantree(file, True)))
            else:
                yield file


class NoDirectoriesFiles(UploadFilesBase):
    def get_iterator(self):
        for file in self.files:
            if os.path.isdir(file):
                raise TelegramInvalidFile('"{}" is a directory.'.format(file), path=file)
            else:
                yield file


class LargeFilesBase(UploadFilesBase):
    def get_iterator(self):
        for file in self.files:
            if os.path.getsize(file) > self.client.max_file_size:
                yield from self.process_large_file(file)
            else:
                yield self.process_normal_file(file)

    def process_normal_file(self, file: str) -> 'File':
        return File(self.client, file, force_file=self.force_file, thumbnail=self.thumbnail, caption=self.caption)

    def process_large_file(self, file):
        raise NotImplementedError


class NoLargeFiles(LargeFilesBase):
    def process_large_file(self, file):
        raise TelegramInvalidFile('"{}" file is too large for Telegram.'.format(file), path=file)


class File(FileIO):
    force_file = False

    def __init__(self, client: 'TelegramManagerClient', path: str, force_file: Union[bool, None] = None,
                 thumbnail: Union[str, bool, None] = None, caption: Union[str, None] = None):
        super().__init__(path)
        self._source_stat = os.fstat(self.fileno())
        self.client = client
        self.path = path
        self.force_file = self.force_file if force_file is None else force_file
        self._thumbnail = thumbnail
        self._caption = caption

    @property
    def file_name(self):
        return os.path.basename(self.path)

    @property
    def file_size(self):
        return self._source_stat.st_size

    def source_at_path(self):
        try:
            return os.path.samestat(self._source_stat, os.stat(self.path))
        except (FileNotFoundError, NotADirectoryError):
            return False

    @property
    def short_name(self):
        return '.'.join(self.file_name.split('.')[:-1])

    @property
    def is_custom_thumbnail(self):
        return self._thumbnail is not False and self._thumbnail is not None

    @property
    def file_caption(self) -> str:
        """Get file caption. If caption parameter is not set, return file name.
        If caption is set, format it with CaptionFormatter.
        Anyways, truncate caption to max_caption_length.
        """
        if self._caption is not None:
            formatter = CaptionFormatter()
            caption = formatter.format(self._caption, file=FilePath(self.path), now=datetime.datetime.now())
        else:
            caption = self.short_name
        return truncate(caption, self.client.max_caption_length)

    def get_thumbnail(self):
        thumb = None
        if self._thumbnail is None and not self.force_file and self.source_at_path():
            try:
                thumb = get_file_thumb(self.path)
            except (FileNotFoundError, NotADirectoryError):
                if self.source_at_path():
                    raise
            except ThumbError as e:
                write(f'Warning: Skipping thumbnail for {self.path!r}. {e}', err=True, style="warning")
        elif self.is_custom_thumbnail:
            if not isinstance(self._thumbnail, str):
                raise TypeError('Invalid type for thumbnail: {}'.format(type(self._thumbnail)))
            elif not os.path.lexists(self._thumbnail):
                raise TelegramInvalidFile(f'Thumbnail file {self._thumbnail!r} does not exist. Check --thumbnail-file.')
            thumb = self._thumbnail
        return thumb

    @property
    def file_attributes(self):
        if not self.force_file and self.source_at_path():
            try:
                return get_file_attributes(self.path)
            except (FileNotFoundError, NotADirectoryError):
                if self.source_at_path():
                    raise
        return [DocumentAttributeFilename(self.file_name)]


class SplitFile(File, FileIO):
    force_file = True

    def __init__(self, client: 'TelegramManagerClient', file: Union[str, bytes, int], max_read_size: int, name: str,
                 *, caption: Optional[str] = None, part_index: int = 0, part_count: Optional[int] = None,
                 part_group=None):
        super().__init__(client, file, caption=caption)
        self.max_read_size = max_read_size
        self.remaining_size = max_read_size
        self._name = name
        self.part_index = part_index
        self.part_count = part_count
        self.part_group = part_group

    def read(self, size: int = -1) -> bytes:
        if size == -1:
            size = self.remaining_size
        if not self.remaining_size:
            return b''
        size = min(self.remaining_size, size)
        self.remaining_size -= size
        return super().read(size)

    def readall(self) -> bytes:
        return self.read()

    @property
    def file_name(self):
        return self._name

    @property
    def file_size(self):
        return self.max_read_size

    def seek(self, offset: int, whence: int = SEEK_SET, split_seek: bool = False) -> int:
        if not split_seek:
            self.remaining_size += self.tell() - offset
        return super().seek(offset, whence)

    @property
    def short_name(self):
        return self.file_name.split('/')[-1]


class SplitFiles(LargeFilesBase):
    def process_large_file(self, file):
        file_name = os.path.basename(file)
        total_size = os.path.getsize(file)
        parts = math.ceil(total_size / self.client.max_file_size)
        zfill = int(math.log10(10)) + 1
        part_group = object()
        for part in range(parts):
            size = total_size - (part * self.client.max_file_size) if part >= parts - 1 else self.client.max_file_size
            splitted_file = SplitFile(self.client, file, size, '{}.{}'.format(file_name, str(part).zfill(zfill)),
                                      caption=self.caption, part_index=part, part_count=parts, part_group=part_group)
            splitted_file.seek(self.client.max_file_size * part, split_seek=True)
            yield splitted_file
