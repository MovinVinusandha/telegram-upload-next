import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock

import pytest
from telethon.tl.types import DocumentAttributeFilename, User

from ._compat import patch

from click.testing import CliRunner

from telegram_upload.cli.commands import upload, download, get_file_display_name

directory = os.path.dirname(os.path.abspath(__file__))


@pytest.mark.parametrize("command", [upload, download])
@pytest.mark.parametrize("option", ["--retries", "--max-flood-wait"])
def test_invalid_transfer_retry_options_are_rejected_before_login(command, option):
    with patch("telegram_upload.cli.commands.TelegramManagerClient") as client:
        result = CliRunner().invoke(command, [option, "-1"])

    assert result.exit_code == 2
    assert option in result.output
    client.assert_not_called()


@pytest.mark.parametrize("command", [upload, download])
def test_transfer_retry_options_configure_client(command):
    with patch("telegram_upload.cli.commands.TelegramManagerClient") as factory:
        args = ["--config", "test.json", "--retries", "0", "--max-flood-wait", "17"]
        if command is upload:
            factory.return_value.max_file_size = 10**6
            args.append(__file__)
        result = CliRunner().invoke(command, args)

    assert result.exit_code == 0, result.output
    args = factory.return_value.configure_transfer_retries.call_args.args
    assert args[:2] == (0, 17)


class TestGetFileDisplayName(unittest.TestCase):
    def test_get_file_display_name(self):
        mock_message = MagicMock()
        mock_message.document.mime_type = "text/plain"
        mock_message.document.attributes = [DocumentAttributeFilename("test.txt")]
        mock_message.text = "text"
        mock_message.sender = User(
            1000, first_name="first_name", last_name="last_name", username="username",
        )
        mock_message.date = "date"
        display_name = get_file_display_name(mock_message)
        self.assertEqual('text test.txt [text] by first_name last_name @username date', display_name)


class TestUpload(unittest.TestCase):

    @patch('telegram_upload.cli.commands.default_config')
    @patch('telegram_upload.cli.commands.TelegramManagerClient')
    def test_upload(self, mock_client: MagicMock, _: MagicMock):
        mock_client.return_value.max_caption_length = 200
        mock_client.return_value.max_file_size = 1024 * 1024 * 1024
        test_file = os.path.join(directory, 'test_management.py')
        runner = CliRunner()
        result = runner.invoke(upload, [test_file])
        self.assertEqual(result.exit_code, 0)
        mock_client.assert_called_once()
        mock_client.return_value.send_files.assert_called_once()

    @patch('telegram_upload.cli.commands.TelegramManagerClient')
    def test_upload_preserves_multiline_caption(self, mock_client):
        client = mock_client.return_value
        client.max_file_size = 1024 * 1024
        client.max_caption_length = 200
        path = os.path.join(directory, 'test_management.py')
        for line_break in ('\n', '\r\n'):
            with self.subTest(line_break=line_break):
                caption = f'Caption {{file.name}}{line_break}#tags'
                result = CliRunner().invoke(upload, ['--config', 'config.json', '--caption', caption, path])
                self.assertEqual(result.exit_code, 0, result.output)
                file, = client.send_files.call_args.args[1]
                with file:
                    self.assertEqual(file.file_caption, f'Caption test_management.py{line_break}#tags')

    @patch('telegram_upload.cli.commands.TelegramManagerClient')
    def test_upload_expands_quoted_wildcards(self, mock_client):
        uploaded = []

        def send_files(entity, files, *args):
            for file in files:
                with file:
                    uploaded.append(os.path.relpath(file.path))

        mock_client.return_value.max_file_size = 1024
        mock_client.return_value.send_files.side_effect = send_files
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(workspace.name)

        runner = CliRunner()
        Path('mounted').mkdir()
        paths = ['first.mkv', 'second.mkv', 'literal[1].txt', 'literal1.txt',
                 os.path.join('mounted', 'third.mp4')]
        for path in paths:
            Path(path).write_bytes(b'file')

        result = runner.invoke(upload, ['--config', 'config.json', '*.mkv',
                                       str(Path.cwd() / 'mounted' / '*.mp4'),
                                       'literal[1].txt'])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(uploaded, [paths[0], paths[1], paths[4], paths[2]])

    @patch('telegram_upload.cli.commands.default_config')
    @patch('telegram_upload.cli.commands.TelegramManagerClient')
    def test_exclusive(self, m1, m2):
        runner = CliRunner()
        result = runner.invoke(upload, ['missing_file.txt', '--thumbnail-file', 'cara128.png', '--no-thumbnail'])
        self.assertEqual(result.exit_code, 2)
        m1.return_value.send_files.assert_not_called()


class TestDownload(unittest.TestCase):
    @patch('telegram_upload.cli.commands.default_config')
    @patch('telegram_upload.cli.commands.TelegramManagerClient')
    def test_download(self, mock_client, _):
        client = mock_client.return_value
        cases = (([], 'me', False), (['--from', 'chat', '--history'], 'chat', True))
        for args, entity, history in cases:
            with self.subTest(args=args):
                mock_client.reset_mock()
                result = CliRunner().invoke(download, args)
                self.assertEqual(result.exit_code, 0, result.output)
                client.find_files.assert_called_once_with(entity, history=history)
                client.download_files.assert_called_once()

    @patch('telegram_upload.cli.commands.TelegramManagerClient')
    def test_history_and_interactive_are_mutually_exclusive(self, mock_client):
        result = CliRunner().invoke(download, ['--interactive', '--history'])
        self.assertEqual(result.exit_code, 2)
        self.assertIn('mutually exclusive', result.output)
        mock_client.assert_not_called()


def test_upload_rejects_missing_file_before_login(tmp_path):
    existing = tmp_path / "existing.txt"
    existing.write_text("data")
    with patch("telegram_upload.cli.commands.TelegramManagerClient") as factory:
        result = CliRunner().invoke(upload, [str(existing), str(tmp_path / "*.missing")])

    assert result.exit_code == 1
    assert "*.missing" in result.output and "does not exist" in result.output
    factory.assert_not_called()



def test_download_ctrl_c_drains_transfer_and_reports_remaining_files(monkeypatch):
    import asyncio

    from telegram_upload.client.telegram_download_client import TelegramDownloadClient

    def interrupt():
        raise KeyboardInterrupt

    cleaned_up = []

    async def download_media(message, progress_callback):
        if message.document.size == 1:
            return "saved.bin"
        try:
            progress_callback(1, 2)
            asyncio.get_running_loop().call_soon(interrupt)
            await asyncio.Future()
        finally:
            cleaned_up.append(True)

    with patch("telegram_upload.cli.commands.TelegramManagerClient") as factory:
        client = factory.return_value
        client.find_files.return_value = [MagicMock(document=MagicMock(size=size)) for size in (3, 2, 1)]
        client.download_files.side_effect = lambda *args: TelegramDownloadClient.download_files(client, *args)
        monkeypatch.setattr(client, "download_media", download_media)
        result = CliRunner().invoke(download, ["--config", "test-config.json"])

    assert result.exit_code == 1, result.output
    assert cleaned_up == [True], result.output
    assert "3 files | 1 successful, 0 failed, 0 skipped, 1 cancelled, 1 unprocessed" in result.output
    assert "1.0B transferred" in result.output


@pytest.mark.parametrize("mode", [[], ["--album"], ["--concurrent", "3"]])
@pytest.mark.parametrize("broadcast", [True, False])
def test_upload_rejects_read_only_destination_before_sending(tmp_path, mode, broadcast):
    from telethon.tl.types import Channel, ChatBannedRights, ChatPhotoEmpty

    from telegram_upload.client import TelegramManagerClient

    path = tmp_path / "sample.txt"
    path.write_text("data")
    with patch("telegram_upload.cli.commands.TelegramManagerClient") as factory:
        client = factory.return_value
        client.get_entity.return_value = Channel(
            123,
            "Read only",
            ChatPhotoEmpty(),
            None,
            broadcast=broadcast,
            default_banned_rights=ChatBannedRights(None, send_docs=True) if not broadcast else None,
        )
        client.check_upload_destination.side_effect = lambda *a, **kw: (
            TelegramManagerClient.check_upload_destination(client, *a, **kw)
        )
        result = CliRunner().invoke(upload, ["--config", "test.json", "--to", "channel", *mode, str(path)])

    assert result.exit_code == 1
    assert ("need permission to post" if broadcast else "as a document in this chat") in result.output
    client.send_files.assert_not_called()
    client.send_files_as_album.assert_not_called()
    client.send_files_concurrently.assert_not_called()
