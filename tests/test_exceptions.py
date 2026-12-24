import errno
from inspect import signature

import pytest
from click.testing import CliRunner
from telethon.errors import ChatWriteForbiddenError, SessionRevokedError

from telegram_upload.cli import commands
import unittest
from ._compat import patch

from telegram_upload.exceptions import TelegramUploadError, catch


class TestTelegramUploadError(unittest.TestCase):
    def test_exception(self):
        self.assertEqual(str(TelegramUploadError()), 'TelegramUploadError')

    def test_body(self):
        error = TelegramUploadError()
        error.body = 'body'
        self.assertEqual(str(error), 'TelegramUploadError: body')

    def test_extra_body(self):
        self.assertEqual(str(TelegramUploadError('extra_body')), 'TelegramUploadError: extra_body')

    def test_all(self):
        error = TelegramUploadError('extra_body')
        error.body = 'body'
        self.assertEqual(str(error), 'TelegramUploadError: body. extra_body')


class TestCatch(unittest.TestCase):
    def test_call(self):
        self.assertEqual(catch(lambda: 'foo')(), 'foo')

    @patch('telegram_upload.exceptions.sys.stderr.write')
    def test_raise(self, m):
        def raise_error():
            raise TelegramUploadError('Error')
        with self.assertRaises(SystemExit):
            catch(raise_error)()
        m.assert_called_once()


@pytest.mark.parametrize(
    ("failure", "message", "code"),
    [
        (ChatWriteForbiddenError(request=None), "Check your chat membership and permissions", 1),
        (SessionRevokedError(request=None), "sign in again", 1),
        (ConnectionResetError("private proxy credentials"), "Check your network", 1),
        (FileNotFoundError(errno.ENOENT, "private detail", "missing.bin"), "missing.bin", 1),
        (PermissionError(errno.EACCES, "private detail", "input.bin"), "Check local filesystem permissions", 1),
        (OSError(errno.ENOSPC, "private detail", "output.bin"), "Free disk space", 28),
        (RuntimeError("private detail"), "Unexpected error", 1),
    ],
)
def test_cli_safe_diagnostics(monkeypatch, failure, message, code):
    def create_client(*args, **kwargs):
        raise failure

    monkeypatch.setattr(commands, "TelegramManagerClient", create_client)
    runner = CliRunner(mix_stderr=False) if "mix_stderr" in signature(CliRunner).parameters else CliRunner()
    for debug in (False, True):
        args = ["--config", "example.json", "input.bin"]
        result = runner.invoke(commands.upload, (["--debug"] if debug else []) + args, color=False)
        assert result.exit_code == code
        assert result.stdout == ""
        assert "Error: Upload failed." in result.stderr
        assert message in result.stderr
        assert "private" not in result.stderr
        assert "\x1b[" not in result.stderr
        assert "create_client" in result.stderr if debug else "DEBUG" not in result.stderr


def test_invalid_proxy_and_chained_error_do_not_reveal_credentials(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"api_id": 123, "api_hash": "secret-api-hash"}')
    result = CliRunner().invoke(
        commands.download,
        ["--debug", "--config", str(config), "--proxy", "socks5://user:secret-password@localhost:bad"],
    )
    assert result.exit_code == 30
    assert "Malformed proxy URL" in result.output
    assert "ValueError" in result.output
    assert "secret-" not in result.output


def test_config_validation_does_not_echo_invalid_json(tmp_path):
    config = tmp_path / "config.json"
    config.write_text('{"api_hash": "secret",')
    result = CliRunner().invoke(commands.upload, ["--debug", "--config", str(config), "input.bin"])
    assert result.exit_code == 1
    assert "Invalid config file" in result.output
    assert "JSONDecodeError" in result.output
    assert "secret" not in result.output


def test_interrupt_keeps_click_abort_status(monkeypatch):
    def create_client(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(commands, "TelegramManagerClient", create_client)
    result = CliRunner().invoke(commands.download, ["--debug", "--config", "example.json"])
    assert result.exit_code == 1
    assert "Aborted!" in result.output
    assert "DEBUG" not in result.output


def test_invalid_upload_chunk_setting_is_reported(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text('{"api_id": 123, "api_hash": "fake-hash"}')
    monkeypatch.setenv("TELEGRAM_UPLOAD_PARALLEL_UPLOAD_BLOCKS", "0")
    result = CliRunner().invoke(commands.upload, ["--config", str(config), "input.bin"])
    assert result.exit_code == 31
    assert "TELEGRAM_UPLOAD_PARALLEL_UPLOAD_BLOCKS must be at least 1" in result.output
