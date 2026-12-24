"""Terminal reporting for a batch of transfers."""

import asyncio
import shutil
import sys
import time
from collections import Counter

import click
from prompt_toolkit.utils import get_cwidth

from telegram_upload.utils import sizeof_fmt


class TransferProgress:
    def __init__(self, batch, name, size, index):
        self.batch = batch
        self.name = repr(name)
        self.size = size
        self.index = index
        self.current = 0
        self.started = time.monotonic()
        self.last_update = self.started

    def __call__(self, current, total):
        now = time.monotonic()
        if current < self.current:
            self.started = now
        self.current = current
        if total is not None:
            self.size = total
        if self.batch.interactive and now - self.last_update >= 0.2:
            self.last_update = now
            self.batch.write(self.line("Transferring", now, compact=True), live=True)

    def line(self, state, now, *, compact=False):
        elapsed = now - self.started
        speed = self.current / elapsed if elapsed > 0 else 0
        size = "?" if self.size is None else sizeof_fmt(self.size)
        percent = "?"
        eta = "?"
        if self.size is not None:
            fraction = self.current / self.size if self.size else int(state == "Completed")
            percent = f"{min(1, fraction):.1%}"
            if speed:
                eta = f"{max(0, self.size - self.current) / speed:.0f}s"
        overall = f"{self.index}/{self.batch.total}" if self.batch.total is not None else str(self.index)
        if compact:
            return (
                f"[{overall}] {percent} {sizeof_fmt(self.current)}/{size} {sizeof_fmt(speed)}/s ETA {eta} {self.name}"
            )
        return (
            f"[{overall}] {state} {self.name} | {sizeof_fmt(self.current)}/{size} "
            f"({percent}) | {sizeof_fmt(speed)}/s | ETA {eta}"
        )

    def waiting(self):
        self.batch.write(self.line("Waiting for album confirmation", time.monotonic()))

    def finish(self, state):
        self.batch.active.remove(self)
        self.batch.counts[state] += 1
        if state == "Completed":
            if self.size is not None:
                self.current = self.size
            self.batch.bytes += self.current
        self.batch.write(self.line(state, time.monotonic()))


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

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        state = "Cancelled" if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError, click.Abort)) else "Failed"
        for item in self.active[:]:
            item.finish(state)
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
        self.write(
            f"Transfer summary: {total} files"
            f" | {counts} | {sizeof_fmt(self.bytes)} transferred | {time.monotonic() - self.started:.1f}s"
        )

    def write(self, message, *, live=False):
        if self.live_width:
            click.echo("\r" + " " * self.live_width + "\r", file=self.stream, nl=False)
            self.live_width = 0
        if live:
            width = max(1, shutil.get_terminal_size().columns - 1)
            if get_cwidth(message) > width:
                message = message[: width - 1]
                while get_cwidth(message) >= width:
                    message = message[:-1]
                message += "…"
            self.live_width = get_cwidth(message)
        click.echo(message, file=self.stream, nl=not live)

    def start(self, name, size):
        self.index += 1
        item = TransferProgress(self, name, size, self.index)
        self.active.append(item)
        self.write(item.line("Starting", time.monotonic()))
        return item

    def retry(self, attempt, retries, delay, flood_wait):
        reason = "Waiting for Telegram rate limit" if flood_wait else "Retrying after connection failure"
        self.write(f"{reason}. Retry {attempt}/{retries} in {delay:g}s.")
