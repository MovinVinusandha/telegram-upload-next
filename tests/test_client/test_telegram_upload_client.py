import asyncio
import builtins
import json
import os
from contextlib import redirect_stderr
from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from unittest.mock import patch, mock_open, Mock, MagicMock, call

from hachoir.metadata.metadata import MultipleMetadata, RootMetadata
from telethon import types
from telethon.errors import AuthKeyUnregisteredError, FloodPremiumWaitError, RPCError, \
    SessionRevokedError

from telegram_upload.client.telegram_upload_client import TelegramUploadClient
from telegram_upload.exceptions import TelegramUploadDataLoss, MissingFileError, catch
from telegram_upload.transfer.upload import File, SplitFiles


try:
    from unittest.mock import AsyncMock
    from unittest import IsolatedAsyncioTestCase
except ImportError:
    from asyncmock import AsyncMock
    from async_case import IsolatedAsyncioTestCase

CONFIG_DATA = {'api_hash': '', 'api_id': ''}

real_open = builtins.open


class AnyArg(object):
    """https://stackoverflow.com/questions/20428750/pythons-assert-called-with-is-there-a-wildcard-character"""
    def __eq__(a, b):
        return True


class TestTelegramUploadClient(IsolatedAsyncioTestCase):
    @patch('builtins.open', mock_open(read_data=json.dumps(CONFIG_DATA)))
    @patch('telegram_upload.client.telegram_upload_client.TelegramClient.__init__', return_value=None)
    def setUp(self, m1) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.upload_file_path = os.path.join(directory.name, 'sample.txt')
        with real_open(self.upload_file_path, 'wb') as upload_file:
            upload_file.write(b'test upload contents')
        self.client = TelegramUploadClient(Mock(), Mock(), Mock())
        self.client.send_file = Mock()
        self.client.send_file.return_value.media.document.size = os.path.getsize(self.upload_file_path)

    @patch("telegram_upload.client.telegram_upload_client.TelegramUploadClient.forward_messages")
    def test_forward_to(self, mock_forward_messages: MagicMock):
        mock_message = MagicMock()
        mock_destinations = [MagicMock(), MagicMock()]
        self.client.forward_to(mock_message, mock_destinations)
        mock_forward_messages.assert_has_calls([
            call(mock_destinations[0], [mock_message]),
            call(mock_destinations[1], [mock_message]),
        ])

    async def test_failed_upload_part_releases_slot(self):
        self.client.parallel_upload_blocks = 1
        self.client.upload_semaphore = asyncio.Semaphore(1)
        self.client._log = MagicMock()
        self.client._sender = Mock()
        self.client._call = AsyncMock(side_effect=[FloodPremiumWaitError(None, 3), True, True])
        data = b'x' * 2048

        with self.assertRaises(FloodPremiumWaitError):
            await asyncio.wait_for(self.client.upload_file(data, part_size_kb=1), timeout=1)
        self.assertEqual(self.client._call.await_count, 1)

        result = await asyncio.wait_for(self.client.upload_file(data, part_size_kb=1), timeout=1)
        self.assertEqual(result.parts, 2)

    async def test_progress_counts_acknowledged_bytes_out_of_order(self):
        self.client.parallel_upload_blocks = 2
        self.client.upload_semaphore = asyncio.Semaphore(2)
        self.client._log = MagicMock()
        self.client._sender = Mock()
        tail_reported = asyncio.Event()
        progress = Mock(side_effect=lambda current, total: tail_reported.set())

        async def acknowledge(sender, request, *args, **kwargs):
            if request.file_part == 0:
                await tail_reported.wait()
            return True

        self.client._call = AsyncMock(side_effect=acknowledge)
        data = b"x" * 1025
        await asyncio.wait_for(self.client.upload_file(data, part_size_kb=1, progress_callback=progress), timeout=2)
        self.assertEqual(progress.call_args_list, [call(1, 1025), call(1025, 1025)])

    async def test_send_album_media(self):
        self.client.get_input_entity = AsyncMock()
        self.client._call = AsyncMock()
        self.client._sender = MagicMock()
        self.client._get_response_message = MagicMock()
        entity = "entity"
        mock_media = [MagicMock(), MagicMock()]
        response_message = await self.client._send_album_media(entity, mock_media)
        self.assertEqual(self.client._get_response_message.return_value, response_message)
        self.client._get_response_message.assert_called_once_with(
            [m.random_id for m in mock_media], self.client._call.return_value,
            self.client.get_input_entity.return_value,
        )

    def test_send_files_as_album(self):
        file = File(Mock(max_caption_length=200), self.upload_file_path, thumbnail=False)
        prepared = Mock()
        message = Mock()
        self.client.send_one_file = Mock(return_value=prepared)
        self.client.forward_to = Mock()

        async def confirm_album(entity, media):
            self.assertEqual(entity, 'me')
            self.assertEqual(media, [prepared])
            self.assertTrue(file.closed)
            self.assertTrue(os.path.exists(self.upload_file_path))
            self.client.forward_to.assert_not_called()
            return [message]

        self.client._send_album_media = confirm_album
        with patch('telegram_upload.client.telegram_upload_client.pack_bot_file_id') as pack_id:
            self.client.send_files_as_album('me', [file], delete_on_success=True, print_file_id=True,
                                            forward=('destination',))
        pack_id.assert_called_once_with(message.media)
        self.client.forward_to.assert_called_once_with(message, ('destination',))
        self.assertFalse(os.path.exists(self.upload_file_path))

    def test_album_failure_preserves_source(self):
        for result in (RuntimeError('send failed'), [None]):
            with self.subTest(result=result):
                file = File(Mock(), self.upload_file_path, thumbnail=False)
                self.client.send_one_file = Mock(return_value=Mock())
                self.client.forward_to = Mock()
                if isinstance(result, Exception):
                    self.client._send_album_media = AsyncMock(side_effect=result)
                else:
                    self.client._send_album_media = AsyncMock(return_value=result)
                with self.assertRaises((RuntimeError, TelegramUploadDataLoss)):
                    self.client.send_files_as_album('me', [file], delete_on_success=True, forward=('destination',))
                self.assertTrue(file.closed)
                self.assertTrue(os.path.exists(self.upload_file_path))
                self.client.forward_to.assert_not_called()

    def test_split_source_is_deleted_only_after_all_album_groups_confirm(self):
        for fail_first_part in (True, False):
            with self.subTest(fail_first_part=fail_first_part):
                Path(self.upload_file_path).write_bytes(b'12345678901')
                files = SplitFiles(Mock(max_file_size=1), [self.upload_file_path], thumbnail=False)
                self.client.send_one_file = Mock(side_effect=[None if fail_first_part else Mock()] + [Mock()] * 10)

                async def confirm_album(entity, media):
                    self.assertTrue(os.path.exists(self.upload_file_path))
                    return [Mock() for _ in media]

                self.client._send_album_media = AsyncMock(side_effect=confirm_album)
                self.client.send_files_as_album('me', files, delete_on_success=True)
                self.assertEqual(self.client._send_album_media.await_count, 2)
                self.assertEqual(os.path.exists(self.upload_file_path), fail_first_part)

    @patch('telegram_upload.cli.commands.default_config')
    def test_missing_file(self, m1):
        with self.assertRaises(MissingFileError):
            self.client.send_files('foo', [])

    def test_one_file(self):
        with self.subTest("Test send one file"):
            entity = 'foo'
            file = File(MagicMock(max_caption_length=200), self.upload_file_path)
            self.client.send_one_file(entity, file, False, None)
            self.client.send_file.assert_called_once_with(
                entity, file, thumb=None, file_size=file.file_size, caption="sample", force_document=False,
                progress_callback=AnyArg(), attributes=[]
            )
    def test_send_one_file_does_not_replay_ambiguous_or_permanent_failures(self):
        for error in (ConnectionResetError(), RPCError(None, "permanent")):
            with self.subTest(error=error), File(Mock(max_caption_length=200), self.upload_file_path) as file:
                self.client.send_file.reset_mock()
                self.client.send_file.side_effect = error
                with self.assertRaises(type(error)) as result:
                    self.client.send_one_file("foo", file)
                self.assertIs(result.exception, error)
                self.client.send_file.assert_called_once()

    def test_unconfirmed_upload_keeps_source_and_is_not_resent(self):
        self.client.send_file.return_value = None
        file = File(Mock(max_caption_length=200), self.upload_file_path, thumbnail=False)
        with self.assertRaisesRegex(TelegramUploadDataLoss, "did not confirm"):
            self.client.send_files("me", [file], delete_on_success=True)
        self.client.send_file.assert_called_once()
        self.assertTrue(file.closed)
        self.assertTrue(Path(self.upload_file_path).exists())

    def test_send_files(self):
        with self.subTest("Test send files"):
            entity = 'foo'
            file = File(MagicMock(max_caption_length=200), self.upload_file_path)
            self.client.send_files(entity, [file])
            self.client.send_file.assert_called_once_with(
                entity, file, thumb=None, file_size=file.file_size,
                caption=os.path.basename(self.upload_file_path).split('.')[0], force_document=False,
                progress_callback=AnyArg(), attributes=[],
            )
        with self.subTest("Test send files with thumb"), \
                patch.object(File, "get_thumbnail", return_value="thumb.jpg"), \
                patch('telegram_upload.client.telegram_upload_client.os') as mock_os:
            mock_os.path.lexists.return_value = True
            entity = 'foo'
            file = File(MagicMock(max_caption_length=200), self.upload_file_path)
            self.client.send_files(entity, [file])
            self.client.send_file.assert_called_with(
                entity, file, thumb="thumb.jpg", file_size=file.file_size,
                caption=os.path.basename(self.upload_file_path).split('.')[0], force_document=False,
                progress_callback=AnyArg(), attributes=[],
            )
            mock_os.remove.assert_called_once_with("thumb.jpg")
        with self.subTest("Test send files with delete mode"), patch('os.remove') as mock_remove:
            file = File(MagicMock(max_caption_length=200), self.upload_file_path)
            self.client.send_files(entity, [file], delete_on_success=True)
            self.client.send_file.assert_called_with(
                entity, file, thumb=None, file_size=file.file_size,
                caption=os.path.basename(self.upload_file_path).split('.')[0], force_document=False,
                progress_callback=AnyArg(), attributes=[],
            )
            mock_remove.assert_called_once_with(self.upload_file_path)

    def test_upload_confirms_open_source_after_rename_and_keeps_replacement(self):
        original = Path(self.upload_file_path)
        moved = original.with_name("moved.txt")
        contents = original.read_bytes()
        file = File(Mock(max_caption_length=200), str(original), thumbnail=False)
        message = self.client.send_file.return_value

        def send(entity, stream, *, file_size, **kwargs):
            self.assertEqual(stream.read(4), contents[:4])
            original.rename(moved)
            original.write_bytes(b"replacement at the old path")
            self.assertEqual(file_size, len(contents))
            self.assertEqual(stream.read(), contents[4:])
            return message

        self.client.send_file.side_effect = send
        self.assertEqual(self.client.send_files("me", [file], delete_on_success=True), [message])
        self.assertEqual(moved.read_bytes(), contents)
        self.assertEqual(original.read_bytes(), b"replacement at the old path")

    def test_session_errors_stop_upload_with_login_guidance(self):
        for error, reason in ((SessionRevokedError, 'revoked'), (AuthKeyUnregisteredError, 'unregistered')):
            with self.subTest(error=error.__name__):
                self.client.send_file.reset_mock()
                self.client.send_file.side_effect = error(request=None)
                file = File(Mock(max_caption_length=200), self.upload_file_path, thumbnail=False)

                with redirect_stderr(StringIO()) as output, self.assertRaises(SystemExit) as result:
                    catch(self.client.send_files)('me', [file], delete_on_success=True)

                self.assertEqual(result.exception.code, 1)
                self.assertIn(reason, output.getvalue())
                self.assertIn('new session', output.getvalue())
                self.client.send_file.assert_called_once()
                self.assertTrue(os.path.exists(self.upload_file_path))

    @patch('telegram_upload.transfer.upload.video_metadata')
    def test_upload_with_incomplete_video_metadata(self, mock_metadata):
        path = Path(self.upload_file_path).with_suffix('.mp4')
        path.write_bytes(Path(self.upload_file_path).read_bytes())
        fields = {'width': 1920, 'height': 1080, 'duration': timedelta(seconds=1)}

        for missing in fields:
            with self.subTest(missing=missing):
                self.client.send_file.reset_mock()
                metadata = MultipleMetadata()
                audio = RootMetadata()
                audio.duration = fields['duration']
                metadata.addGroup('audio[]', audio)
                for name, value in fields.items():
                    if name != missing:
                        setattr(metadata, name, value)
                mock_metadata.return_value = metadata

                video = File(Mock(max_caption_length=200), str(path), thumbnail=False)
                self.client.send_files('me', [video])

                self.client.send_file.assert_called_once_with(
                    'me', video, thumb=None, file_size=path.stat().st_size, caption='sample',
                    force_document=True, progress_callback=AnyArg(), attributes=[],
                )

    def test_send_files_data_loss(self):
        mock_client = MagicMock(max_caption_length=200)
        file = File(mock_client, self.upload_file_path)
        self.client.send_file.return_value.media.document.size = 200
        with self.assertRaises(TelegramUploadDataLoss):
            self.client.send_files('foo', [file])

    def test_album_uses_file_options(self):
        thumbnail = Path(self.upload_file_path).with_name('preview.jpg')
        thumbnail.write_bytes(b'preview')
        self.client.get_input_entity = AsyncMock(return_value=types.InputPeerSelf())
        self.client.parse_mode = 'md'
        self.client.upload_file = AsyncMock(return_value=types.InputFile(1, 1, 'file', ''))
        self.client._sender = Mock()
        self.client._get_response_message = Mock(return_value=[Mock()])

        cases = (
            ('photo.jpg', False, False, '**{file.name}**', 'photo.jpg', types.InputMediaUploadedPhoto),
            ('video.mp4', False, str(thumbnail), 'Video', 'Video', types.InputMediaUploadedDocument),
            ('photo.jpg', True, False, '', '', types.InputMediaUploadedDocument),
        )
        for name, force_file, thumb, caption, expected_caption, media_type in cases:
            with self.subTest(name=name, force_file=force_file):
                path = Path(self.upload_file_path).with_name(name)
                path.write_bytes(b'media')
                self.client.upload_file.reset_mock()
                self.client._call = AsyncMock(side_effect=[
                    Mock(photo=types.InputPhoto(1, 2, b''), document=types.InputDocument(1, 2, b'')),
                    Mock(),
                ])
                file = File(Mock(max_caption_length=200), str(path), force_file=force_file,
                            thumbnail=thumb, caption=caption)
                with patch('telethon.utils._get_metadata', return_value=None):
                    self.client.send_files_as_album('me', [file])

                upload_request, album_request = [args.args[1] for args in self.client._call.await_args_list]
                self.assertIsInstance(upload_request.media, media_type)
                item, = album_request.multi_media
                input_type = (types.InputMediaPhoto if media_type is types.InputMediaUploadedPhoto
                              else types.InputMediaDocument)
                self.assertIsInstance(item.media, input_type)
                self.assertEqual(item.message, expected_caption)
                if caption.startswith('**'):
                    self.assertEqual(item.entities, [types.MessageEntityBold(0, len(expected_caption))])
                if thumb:
                    self.assertEqual(upload_request.media.thumb, self.client.upload_file.return_value)
                    self.assertEqual(self.client.upload_file.await_args.args[0], str(thumbnail))
                    self.assertTrue(thumbnail.exists())
                else:
                    self.client.upload_file.assert_awaited_once()
