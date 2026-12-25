import asyncio
import json
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, mock_open, Mock, MagicMock, call, AsyncMock

from telethon.tl.types import DocumentAttributeFilename

from telegram_upload.client.telegram_download_client import TelegramDownloadClient
from telegram_upload.transfer.download import JoinDownloadSplitFiles
from telegram_upload.exceptions import TelegramUploadNoSpaceError, TelegramUploadDataLoss

@asynccontextmanager
async def closing_chunks(chunks, *args, **kwargs):
    iterator = chunks(*args, **kwargs)
    try:
        yield iterator
    finally:
        await iterator.aclose()


CONFIG_DATA = {'api_hash': '', 'api_id': ''}


class TestTelegramDownloadClient(unittest.TestCase):
    @patch('builtins.open', mock_open(read_data=json.dumps(CONFIG_DATA)))
    @patch('telegram_upload.client.telegram_download_client.TelegramClient.__init__', return_value=None)
    def setUp(self, m1) -> None:
        self.client = TelegramDownloadClient(Mock(), Mock(), Mock())

    def test_find_files(self):
        entity = "entity"
        mock_iter_messages = MagicMock()
        mock_iter_messages.return_value = [
            MagicMock(**{"document": MagicMock()}),
            MagicMock(**{"document": MagicMock()}),
            MagicMock(document=None),
            MagicMock(document=MagicMock()),
        ]
        self.client.iter_messages = mock_iter_messages
        newest, newer, text_message, older = mock_iter_messages.return_value
        self.assertEqual(list(self.client.find_files(entity)), [newest, newer])
        self.assertEqual(list(self.client.find_files(entity, history=True)), [newest, newer, older])

        mock_iter_messages.return_value = [text_message, older]
        self.assertEqual(list(self.client.find_files(entity)), [])
        self.assertEqual(list(self.client.find_files(entity, history=True)), [older])

    def test_download_files(self):
        m = Mock()
        m.document.attributes = [DocumentAttributeFilename('download.png')]
        m.size = 0
        with self.assertRaises(TelegramUploadDataLoss):
            self.client.download_files('foo', [m])

    def test_delete_joined_parts_only_after_output_is_published(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for collision in (False, True):
            with self.subTest(collision=collision):
                folder = Path(directory.name) / str(collision)
                folder.mkdir()
                output = folder / 'sample'
                if collision:
                    output.write_bytes(b'original')
                messages = [Mock(document=Mock(size=1, attributes=[DocumentAttributeFilename(name)]))
                            for name in ('sample.00', 'sample.01')]

                def download(message, progress_callback):
                    path = folder / message.document.attributes[0].file_name
                    path.write_bytes(b'x')
                    return str(path)

                def delete(entity, downloaded_messages):
                    self.assertEqual(output.read_bytes(), b'xx')
                    self.assertEqual(downloaded_messages, messages)

                self.client.download_media = Mock(side_effect=download)
                self.client.delete_messages = Mock(side_effect=delete)
                files = JoinDownloadSplitFiles(messages)
                with patch('telegram_upload.transfer.download.os.getcwd', return_value=str(folder)):
                    if collision:
                        with self.assertRaises(TelegramUploadDataLoss):
                            self.client.download_files('me', files, delete_on_success=True)
                        self.client.delete_messages.assert_not_called()
                        self.assertEqual(output.read_bytes(), b'original')
                    else:
                        self.client.download_files('me', files, delete_on_success=True)
                        self.client.delete_messages.assert_called_once()

    def test_no_space_error(self):
        m = Mock()
        m.document.attributes = [DocumentAttributeFilename('download.png')]
        m.size = 1000
        with patch('telegram_upload.client.telegram_download_client.free_disk_usage', return_value=0), \
            self.assertRaises(TelegramUploadNoSpaceError):
            self.client.download_files('foo', [m])

    @patch("telegram_upload.client.telegram_download_client.TelegramDownloadClient._iter_download_chunk_tasks")
    @patch("telegram_upload.client.telegram_download_client.asyncio.gather", new_callable=AsyncMock)
    @unittest.skipIf(sys.version_info < (3, 8), "object MagicMock can't be used in 'await' expression")
    def test_download_file(self, mock_gather: MagicMock, mock_iter_download_chunk_tasks: MagicMock):
        mock_iter_download_chunk_tasks.return_value = [
            MagicMock(**{"result.return_value": f"foo{i}".encode("utf-8")}) for i in range(2)
        ]
        mock_gather.return_value = [b"foo0", b"foo1"]
        mock_input_location = MagicMock()
        mock_file = MagicMock()
        mock_progress_callback = MagicMock()
        file_size = 2048
        part_size = 4
        self.client.download_file(
            mock_input_location, mock_file, file_size=file_size, part_size_kb=part_size,
            progress_callback=mock_progress_callback,
        )
        mock_file.write.assert_called_once_with(b"foo0foo1")
        mock_iter_download_chunk_tasks.assert_called_once_with(
            mock_input_location, part_size * 1024, None, None, file_size,
        )
        mock_gather.assert_awaited_once_with(*mock_iter_download_chunk_tasks.return_value)

    @patch('telegram_upload.client.telegram_download_client.PARALLEL_DOWNLOAD_BLOCKS', 2)
    def test_publish_only_complete_download(self):
        for outcome, existing in (('error', None), ('error', b'original'),
                                  ('short', None), ('success', b'original')):
            with self.subTest(outcome=outcome, existing=existing), TemporaryDirectory() as directory:
                output = Path(directory) / 'download.bin'
                if existing is not None:
                    output.write_bytes(existing)

                async def download_chunk(location, *, offset, **kwargs):
                    if offset == 8192 and outcome == 'error':
                        raise OSError('final chunk failed')
                    yield b'x' * (1 if offset == 8192 and outcome == 'short' else 4096)

                self.client._iter_download = lambda *args, **kwargs: closing_chunks(download_chunk, *args, **kwargs)
                download = self.client._download_file(None, output, file_size=12288, part_size_kb=4)
                if outcome == 'error':
                    with self.assertRaisesRegex(OSError, 'final chunk failed'):
                        asyncio.run(download)
                elif outcome == 'short':
                    with self.assertRaises(TelegramUploadDataLoss):
                        asyncio.run(download)
                else:
                    asyncio.run(download)

                expected = b'x' * 12288 if outcome == 'success' else existing
                if expected is None:
                    self.assertEqual(list(Path(directory).iterdir()), [])
                else:
                    self.assertEqual(list(Path(directory).iterdir()), [output])
                    self.assertEqual(output.read_bytes(), expected)

    @patch('telegram_upload.client.telegram_download_client.PARALLEL_DOWNLOAD_BLOCKS', 2)
    def test_failed_download_cancels_sibling_and_preserves_output(self):
        async def download(output):
            started = asyncio.Event()
            cancelled = asyncio.Event()
            failure = ConnectionResetError('first chunk failed')

            async def chunk(location, *, offset, **kwargs):
                if offset == 0:
                    await started.wait()
                    raise failure
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
                yield b'unreachable'

            self.client._iter_download = lambda *args, **kwargs: closing_chunks(chunk, *args, **kwargs)
            with self.assertRaises(ConnectionResetError) as result:
                await self.client._download_file(None, output, file_size=8192, part_size_kb=4)
            self.assertIs(result.exception, failure)
            self.assertTrue(cancelled.is_set())

        with TemporaryDirectory() as directory:
            output = Path(directory) / 'download.bin'
            output.write_bytes(b'existing')
            asyncio.run(download(output))
            self.assertEqual(list(Path(directory).iterdir()), [output])
            self.assertEqual(output.read_bytes(), b'existing')

    def test_unknown_size_download_reports_bytes_and_publishes_file(self):
        async def download(output):
            iterator = MagicMock()
            iterator.__aenter__ = AsyncMock(return_value=iterator)
            iterator.__aexit__ = AsyncMock(return_value=None)
            iterator.__aiter__.return_value = [b"first", b"second"]
            self.client._iter_download = Mock(return_value=iterator)
            progress = Mock()

            await self.client._download_file(None, output, progress_callback=progress)

            self.assertEqual(progress.call_args_list, [call(5, None), call(11, None)])
            self.assertEqual(output.read_bytes(), b"firstsecond")
            iterator.__aexit__.assert_awaited_once()

        with TemporaryDirectory() as directory:
            asyncio.run(download(Path(directory) / "download.bin"))

    def test_chunk_iterators_close_after_one_read_or_cancellation(self):
        async def download():
            first_closed = asyncio.Event()
            first = MagicMock()
            second = MagicMock()
            first.__aenter__.return_value = first
            second.__aenter__.return_value = second
            first.__anext__.return_value = b"x" * 4096
            first.__aexit__.side_effect = lambda *args: first_closed.set()

            async def wait_for_cancellation():
                await asyncio.Future()

            second.__anext__.side_effect = wait_for_cancellation
            self.client._iter_download = Mock(side_effect=[first, second])
            tasks = list(self.client._iter_download_chunk_tasks(None, 4096, 1, None, 8192))
            await asyncio.wait_for(first_closed.wait(), timeout=2)
            tasks[1].cancel()
            self.assertEqual(await tasks[0], b"x" * 4096)
            with self.assertRaises(asyncio.CancelledError):
                await tasks[1]
            second.__aexit__.assert_awaited_once()
            self.client._iter_download.assert_has_calls([
                call(None, offset=0, request_size=4096, dc_id=1, msg_data=None),
                call(None, offset=4096, request_size=4096, dc_id=1, msg_data=None),
            ])

        asyncio.run(download())
