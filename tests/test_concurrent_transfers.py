import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from telethon import TelegramClient, errors, functions, types

from telegram_upload.cli.commands import download, upload
from telegram_upload.cli.transfer_display import TransferDisplay
from telegram_upload.client.telegram_download_client import TelegramDownloadClient
from telegram_upload.client.telegram_upload_client import TelegramUploadClient
from telegram_upload.client.transfer_client import TransferClient
from telegram_upload.transfer.concurrent import run_transfers
from telegram_upload.transfer.download import DownloadFile
from telegram_upload.transfer.upload import File
from telegram_upload.utils import async_to_sync


@pytest.mark.parametrize("command", [upload, download])
@pytest.mark.parametrize(("requested", "expected"), [(None, 1), ("1", 1), ("2", 2), ("3", 3), ("10", 3)])
def test_cli_concurrency(command, requested, expected, tmp_path):
    args = ["--config", "config.json"]
    if requested is not None:
        args.extend(["--concurrent", requested])
    if command is upload:
        path = tmp_path / "payload"
        path.write_bytes(b"file")
        args.append(str(path))
        method = "send_files"
    else:
        method = "download_files"

    with patch("telegram_upload.cli.commands.TelegramManagerClient") as factory:
        client = factory.return_value
        client.max_file_size = 1024
        result = CliRunner().invoke(command, args)

    assert result.exit_code == 0, result.output
    if expected == 1:
        getattr(client, method).assert_called_once()
    else:
        assert getattr(client, method + "_concurrently").call_args.args[2] == expected
        assert f"Concurrency {expected}" in result.output
    assert ("Requested 10; using 3 instead." in result.output) == (requested == "10")
    client.disconnect.assert_called_once()


@pytest.mark.parametrize("command", [upload, download])
@pytest.mark.parametrize("invalid", ["0", "-1", "1.5", "banana"])
def test_cli_rejects_invalid_concurrency(command, invalid):
    result = CliRunner().invoke(command, ["--concurrent", invalid])
    assert result.exit_code == 2
    assert "Invalid value for '--concurrent'" in result.output


@pytest.mark.parametrize(("requested", "expected"), [(1, 1), (2, 2), (3, 3), (100, 3)])
def test_bounded_queue(requested, expected):
    active = set()
    started = []
    finished = []
    peak = 0

    async def transfer(index):
        nonlocal peak
        active.add(index)
        peak = max(peak, len(active))
        started.append(index)
        await asyncio.sleep(0)
        active.remove(index)
        finished.append(index)

    async_to_sync(run_transfers(range(1000), transfer, requested))
    assert started == finished == list(range(1000))
    assert peak == expected


@pytest.mark.parametrize("cancel", [False, True])
def test_worker_cleanup_and_stop_scheduling(cancel):
    async def scenario():
        ready = asyncio.Event()
        started = []
        cleaned = []

        async def transfer(index):
            started.append(index)
            try:
                if len(started) == 2:
                    ready.set()
                await ready.wait()
                if index == 0 and not cancel:
                    raise RuntimeError("transfer failed")
                await asyncio.Future()
            finally:
                cleaned.append(index)

        task = asyncio.create_task(run_transfers(range(100), transfer, 2))
        await ready.wait()
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else RuntimeError):
            await task
        assert started == sorted(cleaned) == [0, 1]

    async_to_sync(scenario())


def test_upload_overlap_and_completion_order(tmp_path, capsys):
    client = TelegramUploadClient(None, 1, "test")
    client.max_caption_length = 1024
    paths = [tmp_path / f"{index}.txt" for index in range(3)]
    for path in paths:
        path.write_bytes(b"test")

    order = []

    async def send_file(entity, file, progress_callback, **kwargs):
        order.append(file.file_name)
        progress_callback(2, 4)
        if file.file_name == "0.txt":
            while len(order) < 3:
                await asyncio.sleep(0)
        return SimpleNamespace(media=None, name=file.file_name)

    client.send_file = send_file
    files = [File(client, str(path), force_file=True, thumbnail=False) for path in paths]
    with TransferDisplay() as display:
        display.total = 3
        display.concurrency = 2
        client.transfer_display = display
        messages = client.send_files_concurrently("me", files, 2)
    assert [message.name for message in messages] == ["1.txt", "2.txt", "0.txt"]
    assert all(file.closed for file in files)
    assert "2 active | 1 waiting" in capsys.readouterr().err
    assert display.bytes == 12
    assert display.counts == {"Completed": 3}


@pytest.mark.parametrize("fail", [False, True])
def test_download_collision_and_temporary_cleanup(tmp_path, monkeypatch, fail):
    monkeypatch.chdir(tmp_path)
    Path("report.txt").write_bytes(b"existing")
    client = TelegramDownloadClient(None, 1, "test")
    files = [
        DownloadFile(
            SimpleNamespace(
                document=types.Document(
                    index, 1, b"", None, "text/plain", 1, 1, [types.DocumentAttributeFilename("report.txt")]
                )
            )
        )
        for index in (1, 2)
    ]
    awaiting = []

    async def chunks(location, *args):
        awaiting.append(location.id)
        await asyncio.sleep(0)
        assert awaiting == [1, 2]
        if fail and location.id == 1:
            raise RuntimeError("download failed")
        yield bytes([location.id])

    async def download_media(message, progress_callback):
        return await client._download_document(message.document, None, None, None, progress_callback, None)

    monkeypatch.setattr(client, "download_media", download_media)
    monkeypatch.setattr(client, "_iter_download_chunks", chunks)
    if fail:
        with pytest.raises(RuntimeError, match="download failed"):
            client.download_files_concurrently("me", files, 2)
        assert not Path("report (1).txt").exists()
    else:
        client.download_files_concurrently("me", files, 2)
        assert Path("report (1).txt").read_bytes() == b"\x01"
    assert Path("report (2).txt").read_bytes() == b"\x02"
    assert Path("report.txt").read_bytes() == b"existing"
    assert len(list(tmp_path.iterdir())) == (2 if fail else 3)


@pytest.mark.parametrize("flood", [False, True])
def test_concurrent_requests_share_retry_policy(monkeypatch, flood):
    client = TransferClient(None, 1, "test")
    monkeypatch.setenv("TELEGRAM_UPLOAD_MIN_RECONNECT_WAIT", "2")
    client.configure_transfer_retries()
    requests = []
    waits = []

    async def call(self, sender, request, *args, **kwargs):
        requests.append(request)
        if len(requests) == 1:
            if flood:
                raise errors.FloodWaitError(request, 3)
            raise ConnectionResetError()
        return True

    monkeypatch.setattr(TelegramClient, "_call", call)
    monkeypatch.setattr(client, "is_connected", lambda: True)
    monkeypatch.setattr("telegram_upload.client.transfer_client.random.uniform", lambda low, high: high)

    async def scenario():
        loop = asyncio.get_running_loop()
        now = 100
        real_sleep = asyncio.sleep
        monkeypatch.setattr(loop, "time", lambda: now)

        async def sleep(delay):
            nonlocal now
            waits.append(delay)
            await real_sleep(0)
            now = max(now, 100 + delay)

        monkeypatch.setattr(asyncio, "sleep", sleep)

        async def transfer(index):
            await client(functions.upload.SaveFilePartRequest(index, 0, b"file"))

        await run_transfers(range(2), transfer, 2)

    async_to_sync(scenario())
    assert requests.count(requests[0]) == 2
    assert len(requests) == 3
    assert waits == ([3, 3] if flood else [2])


@pytest.mark.parametrize(
    ("command", "options"),
    [
        (upload, ["--album"]),
        (upload, ["--sort"]),
        (upload, ["--large-files", "split"]),
        (upload, ["--forward", "me"]),
        (upload, ["--delete-on-success"]),
        (download, ["--split-files", "join"]),
    ],
)
def test_ordered_operations_fall_back_to_one(command, options, tmp_path):
    path = tmp_path / "payload"
    path.write_bytes(b"file")
    args = ["--config", "config.json", "--concurrent", "2", *options]
    if command is upload:
        args.append(str(path))

    with patch("telegram_upload.cli.commands.TelegramManagerClient") as factory:
        client = factory.return_value
        client.max_file_size = 1024
        result = CliRunner().invoke(command, args)

    assert result.exit_code == 0, result.output
    assert "require sequential transfers; using 1." in result.output
    client.send_files_concurrently.assert_not_called()
    client.download_files_concurrently.assert_not_called()


def test_upload_interrupt_cleans_thumbnails_and_marks_queued_files(tmp_path, monkeypatch, capsys):
    client = TelegramUploadClient(None, 1, "test")
    client.max_caption_length = 1024
    opened = []

    def source():
        for index in range(5):
            path = tmp_path / f"{index}.bin"
            path.write_bytes(b"file")
            file = File(client, str(path), force_file=True)
            opened.append(file)
            yield file

    def thumbnail(file):
        path = Path(file.path).with_suffix(".jpg")
        path.write_bytes(b"thumbnail")
        return str(path)

    def interrupt():
        raise KeyboardInterrupt

    async def send_file(entity, file, progress_callback, **kwargs):
        if file.file_name == "1.bin":
            asyncio.get_running_loop().call_soon(interrupt)
        await asyncio.Future()

    monkeypatch.setattr(File, "get_thumbnail", thumbnail)
    monkeypatch.setattr(client, "send_file", send_file)
    with pytest.raises(KeyboardInterrupt), TransferDisplay() as display:
        display.total = 5
        display.concurrency = 2
        client.transfer_display = display
        client.send_files_concurrently("me", source(), 2)

    assert len(opened) == 2
    assert all(file.closed for file in opened)
    assert not list(tmp_path.glob("*.jpg"))
    assert "5 files | 0 successful, 0 failed, 0 skipped, 5 cancelled" in capsys.readouterr().err


def test_cli_reports_peer_cleanup_error_and_retains_first_failure(monkeypatch):
    from telegram_upload.cli import commands
    from telegram_upload.exceptions import TelegramUploadDataLoss, TelegramProxyError

    completed = []
    source_closed = []

    def files():
        try:
            yield from range(20)
        finally:
            source_closed.append(True)

    async def scenario():
        peer_started = asyncio.Event()

        async def transfer(index):
            if index == 0:
                completed.append(index)
            elif index == 1:
                await peer_started.wait()
                raise TelegramUploadDataLoss("First transfer failed.")
            else:
                peer_started.set()
                try:
                    await asyncio.Future()
                finally:
                    raise TelegramProxyError("Peer cleanup failed.")

        await run_transfers(files(), transfer, 2)

    def disconnect():
        raise PermissionError("Disconnect detail")

    client = SimpleNamespace(
        start=lambda: None,
        disconnect=disconnect,
        configure_transfer_retries=lambda *args: None,
        find_files=lambda *args, **kwargs: [],
        download_files_concurrently=lambda *args: async_to_sync(scenario()),
    )
    monkeypatch.setattr(commands, "TelegramManagerClient", lambda *args, **kwargs: client)
    result = CliRunner().invoke(download, ["--debug", "--config", "unused.json", "--concurrent", "2"])
    assert result.exit_code == 29
    assert completed == [0]
    assert source_closed == [True]
    assert "Error: Download failed. First transfer failed." in result.output
    assert "Warning: Additional transfer error. Peer cleanup failed." in result.output
    assert "Download: PermissionError" in result.output
    assert "Disconnect detail" not in result.output
    assert result.output.count("First transfer failed.") == 1
    assert " | Failed" in result.output
    assert result.output.index("Transfer summary") < result.output.index("Warning: Additional transfer error")
