import sys
from unittest.mock import Mock, call

import pytest
from click.testing import CliRunner
from telethon.errors import FloodWaitError, SessionRevokedError

from telegram_upload.cli import commands


@pytest.fixture
def client_factory(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(commands, "TelegramManagerClient", factory)
    monkeypatch.setattr(commands, "default_config", Mock(return_value="default.json"))
    return factory


def test_sends_plain_text_in_order_to_saved_messages(client_factory):
    result = CliRunner().invoke(commands.message, ["<b>Literal</b>", "Second\nline"])

    assert result.exit_code == 0, result.output
    client_factory.assert_called_once_with("default.json", proxy=None)
    client = client_factory.return_value
    assert client.mock_calls == [
        call.start(),
        call.send_message("me", "<b>Literal</b>", parse_mode=None),
        call.send_message("me", "Second\nline", parse_mode=None),
        call.disconnect(),
    ]


@pytest.mark.parametrize(
    ("target", "destination", "formatting", "mode"),
    [
        ("-1001234567890", -1001234567890, "HTML", "html"),
        ("123456789", 123456789, "markdown", "markdown"),
        ("+441234567890", "+441234567890", "text", None),
        ("https://t.me/example", "https://t.me/example", "text", None),
    ],
)
def test_resolves_destination_and_forwards_confirmed_message(client_factory, target, destination, formatting, mode):
    client = client_factory.return_value
    sent = client.send_message.return_value
    result = CliRunner().invoke(
        commands.message,
        [
            "--to",
            target,
            "-pm",
            formatting,
            "--config",
            "custom.json",
            "--proxy",
            "socks5://localhost:1080",
            "-f",
            "@example",
            "--forward=-123",
            "Hello!",
        ],
    )

    assert result.exit_code == 0, result.output
    client_factory.assert_called_once_with("custom.json", proxy="socks5://localhost:1080")
    assert client.mock_calls == [
        call.start(),
        call.send_message(destination, "Hello!", parse_mode=mode),
        call.forward_messages("@example", sent),
        call.forward_messages(-123, sent),
        call.disconnect(),
    ]


@pytest.mark.parametrize("chosen", [-1001234567890, None])
def test_interactive_selection_and_cancellation(client_factory, monkeypatch, chosen):
    client = client_factory.return_value

    async def select_dialog(connected_client):
        assert connected_client is client
        client.start.assert_called_once_with()
        return chosen

    monkeypatch.setattr(commands, "interactive_select_dialog", select_dialog)
    result = CliRunner().invoke(commands.message, ["--interactive", "Hello!"])

    assert result.exit_code == 0, result.output
    if chosen is None:
        client.send_message.assert_not_called()
    else:
        client.send_message.assert_called_once_with(chosen, "Hello!", parse_mode=None)


@pytest.mark.parametrize("args", [[], ["First", "  "], ["--parse-mode", "xml", "Hello"]])
def test_rejects_invalid_input_before_login(client_factory, args):
    result = CliRunner().invoke(commands.message, args)

    assert result.exit_code == 2
    client_factory.assert_not_called()
    commands.default_config.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "detail"),
    [
        (None, "did not confirm delivery of message 2"),
        (ValueError("private text"), "Could not send message 2"),
        (FloodWaitError(request=None, capture=42), "wait of 42 seconds"),
    ],
)
def test_send_failure_stops_without_logging_message_text(client_factory, failure, detail):
    client = client_factory.return_value
    sent = Mock()
    client.send_message.side_effect = [sent, failure]
    result = CliRunner().invoke(commands.message, ["--forward", "@example", "First", "private text", "Third"])

    assert result.exit_code == 1
    assert detail in result.output
    assert "private text" not in result.output
    assert client.send_message.call_args_list == [
        call("me", "First", parse_mode=None),
        call("me", "private text", parse_mode=None),
    ]
    client.forward_messages.assert_called_once_with("@example", sent)


@pytest.mark.parametrize("failure", [None, OSError("private text")])
def test_partial_forward_failure_reports_original_delivery(client_factory, failure):
    client = client_factory.return_value
    sent = client.send_message.return_value
    client.forward_messages.side_effect = [Mock(), failure]
    result = CliRunner().invoke(
        commands.message, ["--forward", "first", "--forward", "second", "private text", "Later"]
    )

    assert result.exit_code == 1
    assert "Message 1 was sent" in result.output
    assert "private text" not in result.output
    client.send_message.assert_called_once_with("me", "private text", parse_mode=None)
    assert client.forward_messages.call_args_list == [call("first", sent), call("second", sent)]


def test_shared_cli_wrapper_preserves_session_error_guidance(client_factory, capsys):
    client_factory.return_value.send_message.side_effect = SessionRevokedError(request=None)
    with pytest.raises(SystemExit) as result:
        commands.message_cli(args=["Hello!"])

    assert result.value.code == 1
    assert "new session" in capsys.readouterr().err


def test_module_dispatches_message_command(client_factory, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["management", "message", "Hello!"])

    with pytest.raises(SystemExit) as result:
        commands.main()

    assert result.value.code == 0
    client_factory.return_value.send_message.assert_called_once_with("me", "Hello!", parse_mode=None)
