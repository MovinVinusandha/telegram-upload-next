import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from telethon import TelegramClient, errors, functions, types
from telethon.sessions import MemorySession

from telegram_upload.client.transfer_client import TransferClient


@pytest.fixture
def transfer_loop():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        yield loop
    finally:
        loop.close()
        asyncio.set_event_loop(None)


@pytest.fixture
def transport(monkeypatch, transfer_loop):
    request_call = AsyncMock(return_value=True)
    report = Mock()
    client = TransferClient(MemorySession(), 12345, "test")
    monkeypatch.setattr(TelegramClient, "_call", request_call)
    monkeypatch.setattr(client, "is_connected", Mock(return_value=True))
    monkeypatch.setenv("TELEGRAM_UPLOAD_MIN_RECONNECT_WAIT", "2")
    client.configure_transfer_retries(report=report)
    return client, request_call, report


def upload_part():
    return functions.upload.SaveFilePartRequest(1, 0, b"file")


def download_part():
    return functions.upload.GetFileRequest(types.InputDocumentFileLocation(1, 2, b"", ""), 0, 4096)


def send_media():
    return functions.messages.SendMediaRequest(types.InputPeerSelf(), types.InputMediaEmpty(), "", random_id=123)


@pytest.mark.parametrize("request_factory", [upload_part, download_part])
def test_successful_part_does_not_retry(transport, request_factory):
    client, request_call, report = transport
    request = request_factory()
    assert client.loop.run_until_complete(client._call(client._sender, request)) is True
    request_call.assert_awaited_once_with(client._sender, request, False, flood_sleep_threshold=0)
    report.assert_not_called()


@pytest.mark.parametrize("request_factory", [upload_part, download_part])
def test_transient_connection_error_retries_same_part(transport, monkeypatch, request_factory):
    client, request_call, report = transport
    request = request_factory()
    request_call.side_effect = [ConnectionResetError(), True]
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr("telegram_upload.client.transfer_client.random.uniform", lambda low, high: high)

    assert client.loop.run_until_complete(client._call(client._sender, request)) is True
    assert all(attempt.args[1] is request for attempt in request_call.await_args_list)
    sleep.assert_awaited_once_with(2)
    report.assert_called_once_with(1, 3, 2, False)


def test_backoff_exhaustion_preserves_last_error(transport, monkeypatch):
    client, request_call, report = transport
    client.configure_transfer_retries(6, report=report)
    failure = ConnectionResetError("final failure")
    request_call.side_effect = [ConnectionResetError()] * 6 + [failure]
    sleep = AsyncMock()
    jitter = Mock(side_effect=lambda low, high: high)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr("telegram_upload.client.transfer_client.random.uniform", jitter)

    with pytest.raises(ConnectionResetError) as raised:
        client.loop.run_until_complete(client._call(client._sender, upload_part()))

    assert raised.value is failure
    assert request_call.await_count == 7
    assert [call.args[0] for call in sleep.await_args_list] == [2, 4, 8, 16, 30, 30]
    assert [call.args for call in jitter.call_args_list] == [(1, 2), (2, 4), (4, 8), (8, 16), (15, 30), (15, 30)]


@pytest.mark.parametrize(
    "failure",
    [
        FileNotFoundError(),
        PermissionError(),
        ValueError("invalid input"),
        errors.ChatWriteForbiddenError(None),
        errors.AuthKeyUnregisteredError(None),
        errors.ServerError(None, "already retried by Telethon"),
    ],
)
def test_permanent_or_telethon_handled_errors_are_not_retried(transport, failure):
    client, request_call, report = transport
    request_call.side_effect = failure
    with pytest.raises(type(failure)) as raised:
        client.loop.run_until_complete(client._call(client._sender, upload_part()))
    assert raised.value is failure
    assert request_call.await_count == 1
    report.assert_not_called()


@pytest.mark.parametrize(
    ("retries", "max_wait", "failure"),
    [
        (0, 60, ConnectionResetError()),
        (0, 60, errors.FloodWaitError(None, 3)),
        (3, 0, errors.FloodWaitError(None, 3)),
        (3, 5, errors.FloodWaitError(None, 6)),
    ],
)
def test_disabled_retries_and_excess_flood_wait_raise_without_sleep(
    transport, monkeypatch, retries, max_wait, failure
):
    client, request_call, report = transport
    client.configure_transfer_retries(retries, max_wait, report)
    request_call.side_effect = failure
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(type(failure)) as raised:
        client.loop.run_until_complete(client._call(client._sender, upload_part()))
    assert raised.value is failure
    assert request_call.await_count == 1
    sleep.assert_not_awaited()
    report.assert_not_called()


def test_flood_wait_reuses_message_id_and_counts_toward_the_budget(transport, monkeypatch):
    client, request_call, report = transport
    request = send_media()
    request_call.side_effect = [errors.FloodWaitError(request, 3), True]

    async def transfer():
        clock = Mock(return_value=100)
        monkeypatch.setattr(asyncio.get_running_loop(), "time", clock)

        async def sleep(delay):
            assert delay == 3
            assert request_call.await_count == 1
            clock.return_value += delay

        monkeypatch.setattr(asyncio, "sleep", sleep)
        await client(request)

    client.loop.run_until_complete(transfer())
    assert [attempt.args[1] for attempt in request_call.await_args_list] == [request, request]
    assert request.random_id == 123
    report.assert_called_once_with(1, 3, 3, True)


def test_no_application_replay_after_ambiguous_message_send(transport):
    client, request_call, report = transport
    failure = ConnectionResetError()
    request_call.side_effect = failure
    with pytest.raises(ConnectionResetError) as raised:
        client.loop.run_until_complete(client._call(client._sender, send_media()))
    assert raised.value is failure
    assert request_call.await_count == 1
    report.assert_not_called()


def test_cancellation_during_retry_delay_stops_transfer(transport, monkeypatch):
    client, request_call, _ = transport
    request_call.side_effect = ConnectionResetError()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        client.loop.run_until_complete(client._call(client._sender, download_part()))
    assert request_call.await_count == 1


def test_repeated_flood_waits_share_a_budget(transport, monkeypatch):
    client, request_call, report = transport
    client.configure_transfer_retries(3, 5, report)
    first, second = errors.FloodWaitError(None, 3), errors.FloodWaitError(None, 3)
    request_call.side_effect = [first, second, True]

    async def transfer():
        clock = Mock(return_value=100)
        monkeypatch.setattr(asyncio.get_running_loop(), "time", clock)

        async def sleep(delay):
            clock.return_value += delay

        monkeypatch.setattr(asyncio, "sleep", sleep)
        await client(download_part())

    with pytest.raises(errors.FloodWaitError) as raised:
        client.loop.run_until_complete(transfer())
    assert raised.value is second
    assert request_call.await_count == 2
    report.assert_called_once_with(1, 3, 3, True)


def test_telethon_retries_transient_rpc_error_without_application_retry(monkeypatch, transfer_loop):
    client = TransferClient(MemorySession(), 12345, "test", request_retries=1)
    report = Mock()
    client.configure_transfer_retries(report=report)
    request = upload_part()
    reply = AsyncMock(side_effect=[errors.ServerError(request, "temporary"), True])
    sender = Mock(send=reply)
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)

    assert client.loop.run_until_complete(client._call(sender, request)) is True
    assert reply.await_count == 2
    sleep.assert_awaited_once_with(2)
    report.assert_not_called()
