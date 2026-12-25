from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from telegram_upload.cli.transfer_display import TransferDisplay
from telegram_upload.terminal import console
from telegram_upload.exceptions import TelegramUploadDataLoss
from telegram_upload.client.telegram_download_client import TelegramDownloadClient
from telegram_upload.client.telegram_upload_client import TelegramUploadClient


def test_progress_metrics_reset_and_unknown_size(monkeypatch, capsys):
    now = 0
    monkeypatch.setattr("telegram_upload.cli.transfer_display.time.monotonic", lambda: now)
    with TransferDisplay() as display:
        item = display.start("sample", 100)
        now = 2
        item(40, None)
        assert "(40.0%) | 20.0B/s | ETA 3s" in item.line("Transferring", now)
        item(0, None)
        now = 3
        item(10, None)
        assert "(10.0%) | 10.0B/s | ETA 9s" in item.line("Transferring", now)
        item.finish("Failed")
        unknown = display.start("unknown", None)
        unknown(12, None)
        assert "/? (?)" in unknown.line("Transferring", now)
        unknown.finish("Completed")
        display.start("empty", 0).finish("Completed")

    captured = capsys.readouterr()
    assert not captured.out
    assert "\r" not in captured.err
    assert "\x1b" not in captured.err
    assert "0.0B/0.0B (100.0%)" in captured.err
    assert "3 files | 2 successful, 1 failed" in captured.err
    assert "12.0B transferred" in captured.err


def test_cancelled_batch(capsys):
    with pytest.raises(KeyboardInterrupt), TransferDisplay() as display:
        display.total = 3
        display.start("skipped", None).finish("Skipped")
        item = display.start("partial", 100)
        item(100, 100)
        display.retry(1, 2, 5, True)
        raise KeyboardInterrupt

    output = capsys.readouterr().err
    assert "[2/3] Cancelled 'partial'" in output
    assert "Waiting for Telegram rate limit for 'partial'. Retry 1/2 in 5s." in output
    assert "1 skipped, 1 cancelled, 1 unprocessed | 0.0B transferred" in output


def test_download_callback_and_confirmation(capsys):
    def download(message, progress_callback):
        progress_callback(10, 10)
        return "saved.bin" if message == 1 else None

    with pytest.raises(TelegramUploadDataLoss), TransferDisplay() as display:
        display.total = 2
        client = SimpleNamespace(transfer_display=display, download_media=download)
        files = [
            SimpleNamespace(message=i, file_name=f"sample-{i}", size=10, set_download_file_name=Mock()) for i in (1, 2)
        ]
        TelegramDownloadClient.download_files(client, "me", files)
    output = capsys.readouterr().err
    assert "[1/2] Completed 'sample-1'" in output
    assert "[2/2] Failed 'sample-2'" in output
    assert "2 files | 1 successful, 1 failed" in output
    assert "10.0B transferred" in output


def test_upload_callback_preserves_file_id_stdout(monkeypatch, capsys):
    monkeypatch.setattr("telegram_upload.client.telegram_upload_client.pack_bot_file_id", lambda media: "file-id")
    with TransferDisplay() as display:
        file = SimpleNamespace(file_name="sample.bin", file_size=10)
        message = SimpleNamespace(media=object())

        def prepare(entity, file, send_as_media, progress):
            progress(10, 10)
            assert "Completed" not in capsys.readouterr().err
            return message

        client = SimpleNamespace(
            transfer_display=display,
            _start_upload_progress=lambda file: display.start(file.file_name, file.file_size),
            _prepare_file=prepare,
        )
        client._complete_upload = TelegramUploadClient._complete_upload.__get__(client)
        TelegramUploadClient.send_files(client, "me", [file], print_file_id=True)
    captured = capsys.readouterr()
    assert captured.out == 'Uploaded successfully "sample.bin" (file_id file-id)\n'
    assert "Completed 'sample.bin'" in captured.err
    assert "10.0B transferred" in captured.err


def test_narrow_tty_keeps_unicode_filename_and_progress(monkeypatch):
    import io

    from prompt_toolkit.utils import get_cwidth

    class Terminal(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setenv("TERM", "xterm")
    now = 0
    stream = Terminal()
    monkeypatch.setattr("telegram_upload.cli.transfer_display.sys.stderr", stream)
    monkeypatch.setattr("telegram_upload.cli.transfer_display.time.monotonic", lambda: now)
    with TransferDisplay() as display:
        display.console.width = 23
        display.total = 3
        display.start("first", 10).finish("Completed")
        item = display.start("資料-report-with-a-long-name.pdf", 100)
        now = 1
        item(50, 100)
        frame_console = console()
        frame_console.width = display.console.width
        with frame_console.capture() as capture:
            frame_console.print(display.dashboard())
        live = capture.get().splitlines()[0]
        assert "[2/3]" in live and "50.0%" in live and "資料" in live
        assert get_cwidth(live) <= 23

        # A request retry and FloodWait keep acknowledged bytes.
        display.retry(1, 2, 2, False)
        display.retry(1, 2, 5, True)
        assert item.current == 50
        item(10, 100)
        assert "Restarted" in stream.getvalue()
        now = 2
        item(30, 100)
        assert "20.0B/s | ETA 4s" in item.line("Transferring", now)
        item.finish("Completed")
    assert display.live is None


def test_album_interruption_before_confirmation(capsys):
    with pytest.raises(KeyboardInterrupt), TransferDisplay() as display:
        display.total = 3
        files = [SimpleNamespace(file_name=f"sample-{i}", file_size=10, closed=False, close=Mock()) for i in range(2)]

        def prepare(entity, file, send_as_media, progress):
            progress(10, 10)
            return file.file_name

        async def send_album(entity, media):
            assert len(media) == 2
            raise KeyboardInterrupt

        client = SimpleNamespace(
            _start_upload_progress=lambda file: display.start(file.file_name, file.file_size),
            _prepare_file=prepare,
            _send_album_media=send_album,
        )
        TelegramUploadClient.send_files_as_album(client, "me", files)

    output = capsys.readouterr().err
    assert output.count("Waiting for album confirmation") == 2
    assert "0 successful, 0 failed, 0 skipped, 2 cancelled, 1 unprocessed" in output
    assert "0.0B transferred" in output


def test_concurrent_tty_keeps_a_live_row_per_file(monkeypatch):
    import io

    class Terminal(io.StringIO):
        def isatty(self):
            return True

    now = 0
    terminal = Terminal()
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr("telegram_upload.cli.transfer_display.sys.stderr", terminal)
    monkeypatch.setattr("telegram_upload.cli.transfer_display.time.monotonic", lambda: now)
    with pytest.raises(KeyboardInterrupt), TransferDisplay("Uploading") as display:
        display.concurrency = 3
        display.total = 5
        display.console.width = 100
        display.header("@example", total_size=500)
        first, second, third = [display.start(name, 100) for name in ("first", "second", "[red]third")]
        now = 1
        first(20, 100)
        second(40, 100)
        third(60, 100)
        frame_console = console()
        frame_console.width = display.console.width
        with frame_console.capture() as capture:
            frame_console.print(display.dashboard())
        frame = capture.get()
        rows = frame.splitlines()
        for row, position, percent in zip(rows, ("[1/5]", "[2/5]", "[3/5]"), ("20.0%", "40.0%", "60.0%")):
            assert position in row and percent in row
        for value in ("[red]third", "2 waiting", "120.0B/500.0B (24.0%)"):
            assert value in frame
        second.finish("Completed")
        with display.pause_live_rows():
            assert display.live is None
        assert display.live.is_started
        raise KeyboardInterrupt

    assert display.live is None
    output = terminal.getvalue()
    assert "telegram-upload-next" in output and "@example" in output
    assert "1 successful, 0 failed, 0 skipped, 4 cancelled" in output


def test_no_color_and_dumb_terminal(monkeypatch, capsys):
    from telegram_upload.terminal import console

    monkeypatch.setenv("NO_COLOR", "")
    monkeypatch.setenv("TERM", "dumb")
    assert console().no_color
    with TransferDisplay("Downloading") as display:
        display.header("+441234567890")
        item = display.start("[bold]file", 10)
        item(5, 10)
        item.finish("Failed", "No file was returned")
    output = capsys.readouterr()
    assert not output.out
    assert "[bold]file" in output.err and "No file was returned" in output.err
    assert "441234567890" not in output.err and "\x1b" not in output.err


def test_live_speed_drops_to_zero_on_stall_and_recovers(monkeypatch):
    now = 0
    monkeypatch.setattr("telegram_upload.cli.transfer_display.time.monotonic", lambda: now)
    with TransferDisplay() as display:
        item = display.start("stall.bin", 1000)
        now = 1
        item(100, 1000)
        assert "100.0B/s" in item.line("Downloading", now)
        now = 3
        item(100, 1000)  # A callback without new bytes is still a stall.
        assert "0.0B/s | ETA ?" in item.line("Downloading", now)
        assert any("0.0B/s" in str(row) for row in display.dashboard().renderables[1:])
        now = 4
        item(200, 1000)
        assert item.rate(now) > 0
