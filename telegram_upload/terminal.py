"""Shared terminal styling and Click help rendering."""

import os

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
    message = message.encode(output.encoding, "backslashreplace").decode(output.encoding)
    output.print(Text(message, style=style), soft_wrap=not supports_live(output))


def account_prompt(message, *, password=False):
    output = console(stderr=True)
    if supports_live(output):
        return Prompt.ask(Text(message, style="account"), console=output, password=password)
    return click.prompt(message, hide_input=password)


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
            output = console(stderr=True)
            if supports_live(output):
                with output.capture() as capture:
                    output.print(Text(error.message, style="error"), soft_wrap=True, end="")
                error.message = capture.get()
            raise
