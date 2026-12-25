"""Shared terminal styling and Click help rendering."""

import getpass
import os
import re
import warnings
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import unquote

import click
from rich.console import Console
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

THEME = Theme(
    {
        "info": "cyan",
        "success": "green",
        "warning": "yellow",
        "error": "red",
        "account": "magenta",
        "secondary": "dim",
    }
)


_credentials = ContextVar("terminal_credentials", default=None)
_PROXY_USERINFO = re.compile(r"(?i)(\b(?:https?|socks[45]|mtproxy)://)[^\s/]+@")
_BOT_TOKEN = re.compile(r"(?<![\w:])\d{5,}:[A-Za-z0-9_-]{20,}")


@contextmanager
def protect_credentials():
    token = _credentials.set(set())
    try:
        yield
    finally:
        _credentials.reset(token)


def register_credentials(*values):
    credentials = _credentials.get()
    if credentials is not None:
        for value in values:
            if isinstance(value, str) and value:
                credentials.update((value, repr(value)[1:-1], ascii(value)[1:-1]))


def register_proxy(proxy):
    if proxy:
        register_credentials(proxy)
        match = _PROXY_USERINFO.search(proxy)
        if match:
            userinfo = match.group()[len(match.group(1)) : -1]
            parts = userinfo.split(":", 1)
            register_credentials(*parts, *(unquote(part) for part in parts))


def redact(message):
    credentials = _credentials.get()
    if credentials:
        pattern = "|".join(re.escape(value) for value in sorted(credentials, key=len, reverse=True))
        message = re.sub(pattern, "[redacted]", message)
    message = _PROXY_USERINFO.sub(r"\1[redacted]@", message)
    return _BOT_TOKEN.sub("[redacted]", message)


def console(*, stderr=False, file=None):
    return Console(
        stderr=stderr,
        file=file,
        theme=THEME,
        no_color="NO_COLOR" in os.environ,
        color_system=None if os.environ.get("TERM") == "dumb" else "auto",
        highlight=False,
        safe_box=True,
    )


def supports_live(output):
    return output.is_terminal and not output.is_dumb_terminal and not output.is_jupyter


def write(message, *, style="info", err=False):
    output = console(stderr=err)
    message = redact(message).encode(output.encoding, "backslashreplace").decode(output.encoding)
    output.print(Text(message, style=style), soft_wrap=not supports_live(output))


def account_prompt(message, *, password=False):
    output = console(stderr=True)
    with warnings.catch_warnings():
        # getpass may otherwise fall back to echoed input when a terminal cannot hide it.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            if supports_live(output):
                value = Prompt.ask(Text(message, style="account"), console=output, password=password)
            else:
                value = click.prompt(message, hide_input=password, err=True)
        except getpass.GetPassWarning:
            write(
                "Unable to hide credential input. Sign in from a terminal with secure input.", err=True, style="error"
            )
            raise click.Abort() from None
    if password:
        register_credentials(value)
    return value


class HelpFormatter(click.HelpFormatter):
    def write_heading(self, heading):
        output = console()
        if supports_live(output):
            with output.capture() as capture:
                output.print(Text(f"{heading}:", style="bold info"))
            self.write(capture.get())
        else:
            super().write_heading(heading)

    def write_dl(self, rows, col_max=30, col_spacing=2):
        # Keep Click's plain output for pipes and documentation generators.
        output = console()
        if not supports_live(output):
            return super().write_dl(rows, col_max, col_spacing)
        table = Table.grid(padding=(0, col_spacing))
        table.add_column(style="info", max_width=col_max)
        table.add_column()
        for option, description in rows:
            table.add_row(Text(option), Text(description))
        with output.capture() as capture:
            output.print(table, width=self.width)
        self.write(capture.get())


class Command(click.Command):
    class context_class(click.Context):
        formatter_class = HelpFormatter

    def make_context(self, info_name, args, parent=None, **extra):
        try:
            return super().make_context(info_name, args, parent, **extra)
        except click.UsageError as error:
            if isinstance(error, click.NoSuchOption):
                error = click.UsageError("Unknown option. See --help for available options.", ctx=error.ctx)
            elif isinstance(error, click.BadParameter) and error.param is not None:
                error = click.BadParameter(
                    "Value is outside the accepted options. See --help.", ctx=error.ctx, param=error.param
                )
            elif error.message.startswith("Got unexpected extra argument"):
                error = click.UsageError("Unexpected arguments. See --help for command usage.", ctx=error.ctx)
            else:
                error.message = redact(error.message)
            output = console(stderr=True)
            if supports_live(output):
                with output.capture() as capture:
                    output.print(Text(error.message, style="error"), soft_wrap=True, end="")
                error.message = capture.get()
            raise error from None
