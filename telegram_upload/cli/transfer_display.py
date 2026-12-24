"""Terminal reporting for a batch of transfers."""

import asyncio
import os
import shutil
import sys
import time
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

import click
from prompt_toolkit.utils import get_cwidth

from telegram_upload.exceptions import TelegramInvalidFile
from telegram_upload.utils import sizeof_fmt


def fit_cells(text, width):
    if get_cwidth(text) <= width:
        return text
    text = text[: width - 1]
    while get_cwidth(text) >= width:
        text = text[:-1]
    return text + "…"


class TransferProgress:
    def __init__(self, batch, name, size, index):
        self.batch = batch
        self.name = repr(name)
        self.size = size
        self.index = index
        self.current = 0
        self.started = time.monotonic()
        self.last_update = self.started
        self.first_byte = 0
        self.finished = False

    def __call__(self, current, total):
        if self.finished:
            return
        now = time.monotonic()
        restarted = current < self.current
        if restarted:
            self.started = now
            self.first_byte = current
        self.current = current
        if total is not None:
            self.size = total
        if restarted:
            self.batch.write(self.line("Restarted", now))
        if self.batch.interactive and (restarted or now - self.last_update >= 0.2):
            self.last_update = now
            self.batch.refresh(self, now)

    def line(self, state, now, *, width=None):
        elapsed = now - self.started
        speed = (self.current - self.first_byte) / elapsed if elapsed > 0 else 0
        size = "?" if self.size is None else sizeof_fmt(self.size)
        percent = "?"
        eta = "?"
        if self.size is not None:
            fraction = self.current / self.size if self.size else int(state == "Completed")
            percent = f"{min(1, fraction):.1%}"
            if speed:
                eta = f"{max(0, self.size - self.current) / speed:.0f}s"
        overall = f"{self.index}/{self.batch.total}" if self.batch.total is not None else str(self.index)
        if width is not None:
            count = f"[{overall}] "
            sizes = f" {sizeof_fmt(self.current)}/{size}"
            rate = f" {sizeof_fmt(speed)}/s ETA {eta}"
            for metrics in (count + percent + sizes + rate, count + percent + sizes, count + percent, percent):
                remaining = width - len(metrics) - 1
                if remaining >= min(8, get_cwidth(self.name)):
                    return f"{metrics} {fit_cells(self.name, remaining)}"
            remaining = width - len(percent) - 1
            if remaining > 0:
                return f"{percent} {fit_cells(self.name, remaining)}"
            return fit_cells(percent, width)
        return (
            f"[{overall}] {state} {self.name} | {sizeof_fmt(self.current)}/{size} "
            f"({percent}) | {sizeof_fmt(speed)}/s | ETA {eta}"
        )

    def waiting(self):
        self.batch.write(self.line("Waiting for album confirmation", time.monotonic()))

    def finish(self, state):
        if self.finished:
            return
        self.finished = True
        self.batch.active.remove(self)
        self.batch.counts[state] += 1
        if state == "Completed":
            if self.size is not None:
                self.current = self.size
            self.batch.bytes += self.current
        self.batch.write(self.line(state, time.monotonic()))
        self.batch.status()


class TransferDisplay:
    def __init__(self):
        self.stream = sys.stderr
        self.interactive = self.stream.isatty()
        self.started = time.monotonic()
        self.active = []
        self.counts = Counter()
        self.bytes = 0
        self.total = None
        self.index = 0
        self.live_width = 0
        self.live_rows = 0
        self.concurrency = 1
        self.current_transfer = ContextVar("current_transfer", default=None)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        cancelled = isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError, click.Abort))
        state = "Cancelled" if cancelled else "Failed"
        if isinstance(exc, TelegramInvalidFile) and exc.path is not None:
            self.start(exc.path, None, announce=False).finish("Failed")
        for item in self.active[:]:
            item.finish(state)
        if cancelled and self.concurrency > 1 and self.total is not None:
            self.counts["Cancelled"] += max(0, self.total - sum(self.counts.values()))
        counts = ", ".join(
            f"{self.counts[outcome]} {label}"
            for outcome, label in (
                ("Completed", "successful"),
                ("Failed", "failed"),
                ("Skipped", "skipped"),
                ("Cancelled", "cancelled"),
            )
        )
        processed = sum(self.counts.values())
        total = self.total if self.total is not None else processed
        if total > processed:
            counts += f", {total - processed} unprocessed"
        label = "file" if total == 1 else "files"
        interruption = " | interrupted" if cancelled else ""
        self.write(
            f"Transfer summary: {total} {label}"
            f" | {counts} | {sizeof_fmt(self.bytes)} transferred | {time.monotonic() - self.started:.1f}s{interruption}"
        )

    def terminal_width(self):
        try:
            columns = os.get_terminal_size(self.stream.fileno()).columns
        except (OSError, ValueError):
            columns = shutil.get_terminal_size().columns
        return max(1, columns - 1)

    @property
    def uses_live_rows(self):
        return self.interactive and self.concurrency > 1 and os.environ.get("TERM") != "dumb"

    def clear_live_rows(self):
        if self.live_rows:
            click.echo("\x1b[1A\r\x1b[2K" * self.live_rows, file=self.stream, nl=False, color=True)
            self.live_rows = 0

    def draw_live_rows(self, now):
        if self.uses_live_rows and self.active:
            width = self.terminal_width()
            rows = [item.line("Transferring", now, width=width) for item in self.active]
            click.echo("\n".join(rows), file=self.stream)
            self.live_rows = len(rows)

    @contextmanager
    def pause_live_rows(self):
        self.clear_live_rows()
        try:
            yield
        finally:
            self.draw_live_rows(time.monotonic())

    def refresh(self, item, now):
        if self.uses_live_rows:
            self.clear_live_rows()
            self.draw_live_rows(now)
        else:
            width = self.terminal_width()
            self.write(item.line("Transferring", now, width=width), live_width=width)

    def write(self, message, *, live_width=None):
        self.clear_live_rows()
        if self.live_width:
            width = live_width if live_width is not None else self.terminal_width()
            click.echo("\r" + " " * min(width, self.live_width) + "\r", file=self.stream, nl=False)
            self.live_width = 0
        if live_width is not None:
            self.live_width = get_cwidth(message)
        click.echo(message, file=self.stream, nl=live_width is None)
        self.draw_live_rows(time.monotonic())

    def start(self, name, size, *, announce=True):
        self.index += 1
        item = TransferProgress(self, name, size, self.index)
        self.active.append(item)
        if announce:
            if self.concurrency > 1:
                self.current_transfer.set(item)
            self.write(item.line("Starting", time.monotonic()))
            self.status()
        return item

    def status(self):
        if self.concurrency == 1 or self.total is None:
            return
        processed = sum(self.counts.values())
        self.write(
            f"Concurrency {self.concurrency} | {len(self.active)} active | "
            f"{max(0, self.total - self.index)} waiting | {self.counts['Completed']} completed | "
            f"{self.counts['Failed']} failed | {processed}/{self.total} processed"
        )

    def retry(self, attempt, retries, delay, flood_wait):
        reason = "Waiting for Telegram rate limit" if flood_wait else "Retrying after connection failure"
        item = self.current_transfer.get()
        name = f" for {item.name}" if item and not item.finished else ""
        self.write(f"{reason}{name}. Retry {attempt}/{retries} in {delay:g}s.")
