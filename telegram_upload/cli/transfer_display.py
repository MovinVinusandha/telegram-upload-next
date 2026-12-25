"""Terminal reporting for a batch of transfers."""

import asyncio
import re
import sys
import time
from collections import Counter, deque
from contextlib import contextmanager
from contextvars import ContextVar

import click
from rich import box
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

from telegram_upload import __version__
from telegram_upload.terminal import console, redact, supports_live

from telegram_upload.exceptions import TelegramInvalidFile, failure_reason
from telegram_upload.utils import sizeof_fmt


STATE_STYLES = {
    "Completed": "success",
    "Failed": "error",
    "Skipped": "warning",
    "Cancelled": "warning",
    "Retrying": "warning",
    "FloodWait": "warning",
    "Waiting": "warning",
}


SPEED_WINDOW = 2


class TransferProgress:
    def __init__(self, batch, name, size, index):
        self.batch = batch
        self.name = repr(name)
        self.size = size
        self.index = index
        self.current = 0
        self.samples = deque([(time.monotonic(), 0)])
        self.finished = False
        self.state = "Preparing"
        self.wait_until = None

    def __call__(self, current, total):
        if self.finished:
            return
        now = time.monotonic()
        restarted = current < self.current
        if restarted:
            self.samples.clear()
        if restarted or current != self.current:
            self.samples.append((now, current))
            cutoff = now - SPEED_WINDOW
            while len(self.samples) > 1 and self.samples[1][0] <= cutoff:
                self.samples.popleft()
        self.current = current
        self.state = self.batch.action
        self.wait_until = None
        if total is not None:
            self.size = total
        if restarted:
            self.batch.write(self.line("Restarted", now))

    @property
    def position(self):
        total = self.batch.total
        return f"[{self.index}/{total}]" if total is not None else f"[{self.index}]"

    def rate(self, now):
        samples = self.samples.copy()
        if len(samples) < 2 or now - samples[-1][0] >= SPEED_WINDOW or self.wait_until is not None or self.state == "Waiting":
            return 0
        while len(samples) > 1 and samples[1][0] <= now - SPEED_WINDOW:
            samples.popleft()
        start, baseline = samples[0]
        elapsed = min(now - start, SPEED_WINDOW)
        return (samples[-1][1] - baseline) / elapsed if elapsed > 0 else 0

    def line(self, state, now):
        speed = self.rate(now)
        size = "?" if self.size is None else sizeof_fmt(self.size)
        percent = "?"
        eta = "?"
        if self.size is not None:
            fraction = self.current / self.size if self.size else int(state == "Completed")
            percent = f"{min(1, fraction):.1%}"
            if speed:
                eta = f"{max(0, self.size - self.current) / speed:.0f}s"
        return (
            f"{self.position} {state} {self.name} | {sizeof_fmt(self.current)}/{size} "
            f"({percent}) | {sizeof_fmt(speed)}/s | ETA {eta}"
        )

    def waiting(self):
        self.state = "Waiting"
        self.batch.write(self.line("Waiting for album confirmation", time.monotonic()), style="warning")

    def finish(self, state, reason=None):
        if self.finished:
            return
        self.finished = True
        self.batch.active.remove(self)
        self.batch.counts[state] += 1
        if state == "Failed":
            self.batch.failures.append((self.name, reason))
        if state == "Completed":
            if self.size is not None:
                self.current = self.size
            self.batch.bytes += self.current
        message = self.line(state, time.monotonic())
        if reason:
            message += f" | {reason}"
        self.batch.write(message, style=STATE_STYLES[state])
        self.batch.status()


class TransferDisplay:
    def __init__(self, action="Transferring"):
        self.action = action
        self.stream = sys.stderr
        self.console = console(file=self.stream)
        self.interactive = supports_live(self.console)
        self.live = None
        self.total_size = None
        self.started = time.monotonic()
        self.active = []
        self.counts = Counter()
        self.failures = []
        self.bytes = 0
        self.total = None
        self.index = 0
        self.concurrency = 1
        self.current_transfer = ContextVar("current_transfer", default=None)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self.live is not None:
            self.live.stop()
            self.live = None
        cancelled = isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError, click.Abort))
        state = "Cancelled" if cancelled else "Failed"
        if cancelled:
            self.write("Cancellation requested.", style="warning")
        if isinstance(exc, TelegramInvalidFile) and exc.path is not None:
            self.start(exc.path, None, announce=False).finish("Failed", failure_reason(exc))
        for item in self.active[:]:
            item.finish(state, failure_reason(exc) if not cancelled else None)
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
        elapsed = time.monotonic() - self.started
        average = sizeof_fmt(self.bytes / elapsed if elapsed else 0)
        if cancelled:
            outcome, style = "Cancelled", "warning"
        elif self.counts["Failed"] or exc:
            outcome, style = ("Partial success", "warning") if self.counts["Completed"] else ("Failed", "error")
        elif self.counts["Skipped"] or self.counts["Cancelled"] or processed < total:
            outcome, style = "Completed with skips", "warning"
        else:
            outcome, style = "Completed", "success"
        metrics = (
            f"{total} {label} | {counts} | {sizeof_fmt(self.bytes)} transferred"
            f" | {elapsed:.1f}s{interruption} | {average}/s average"
        )
        if self.interactive:
            failures = [self.text(f"{name} | {reason}" if reason else name, "error") for name, reason in self.failures]
            self.console.print(
                Panel(
                    Group(Text(metrics), *failures),
                    title=f"Transfer summary · {outcome}" if self.unicode else f"Transfer summary - {outcome}",
                    box=self.box,
                    border_style=style,
                )
            )
        else:
            self.write(f"Transfer summary: {metrics} | {outcome}", style=style)

    def header(self, chat, *, total_size=None, enabled=True):
        self.total_size = total_size
        if not self.interactive or not enabled:
            return
        # Phone-number destinations may include spaces, dashes, or parentheses.
        label = redact(str(chat))
        if not re.fullmatch(r"(?:me|@[a-zA-Z0-9_]+|[a-zA-Z][a-zA-Z0-9_]*|-[0-9]+)", label):
            label = "Selected chat"
        label_count = "file" if self.total == 1 else "files"
        count = "Unknown file count" if self.total is None else f"{self.total} {label_count}"
        size = "" if total_size is None else f" | {sizeof_fmt(total_size)}"
        self.console.print(
            Panel(
                Text(f"{self.action} | {label}\n{count}{size} | Concurrency {self.concurrency}"),
                title=Text(f"telegram-upload-next {__version__}"),
                border_style="info",
                box=self.box,
            )
        )

    @property
    def box(self):
        return box.ROUNDED if self.unicode else box.ASCII

    @property
    def unicode(self):
        return self.console.encoding.lower().startswith("utf")

    def dashboard(self):
        now = time.monotonic()
        wide = self.console.width >= 76
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(no_wrap=True)
        table.add_column(ratio=1, overflow="ellipsis" if self.unicode else "crop", no_wrap=True)
        if wide:
            table.add_column(width=12)
        table.add_column()
        speed = 0
        for item in tuple(self.active):
            state = item.state
            wait_until = item.wait_until
            if wait_until is not None:
                remaining = wait_until - now
                state = f"{state} {remaining:.0f}s" if remaining > 0 else self.action
            rate = item.rate(now)
            if wait_until is None or wait_until <= now:
                speed += rate
            percent = "?" if item.size is None else f"{min(1, item.current / (item.size or 1)):.1%}"
            name = self.text(item.name, STATE_STYLES.get(item.state, "info"))
            position = Text(item.position, style="secondary")
            if wide:
                size = "?" if item.size is None else sizeof_fmt(item.size)
                eta = f"{max(0, item.size - item.current) / rate:.0f}s" if item.size is not None and rate else "?"
                bar = ProgressBar(total=item.size, completed=item.current, pulse=False, complete_style="cyan")
                if not self.unicode:
                    fill = min(12, 12 * item.current // (item.size or 1)) if item.size is not None else 0
                    bar = Text("=" * fill + "-" * (12 - fill), style="info")
                details = f"{percent} {sizeof_fmt(item.current)}/{size} {sizeof_fmt(rate)}/s ETA {eta} | {state}"
                table.add_row(position, name, bar, Text(details))
            else:
                details = f"{percent} {state}" if self.console.width >= 30 or state != self.action else percent
                table.add_row(position, name, Text(details))
        current = self.bytes + sum(item.current for item in self.active)
        overall = sizeof_fmt(current)
        if self.total_size is not None:
            fraction = min(1, current / self.total_size) if self.total_size else 0
            overall += f"/{sizeof_fmt(self.total_size)} ({fraction:.1%})"
        return Group(
            table,
            Text(f"{overall} | {sizeof_fmt(speed)}/s | {now - self.started:.1f}s", style="info"),
            Text(self.status_line(), style="secondary"),
        )

    @contextmanager
    def pause_live_rows(self):
        live = self.live
        if live is not None:
            live.stop()
            self.live = None
        try:
            yield
        finally:
            if live is not None:
                self.live = live
                live.start(refresh=True)

    def start_live(self):
        if not self.interactive:
            return
        if self.live is None:
            if not self.active:
                return
            self.live = Live(
                console=self.console,
                get_renderable=self.dashboard,
                transient=True,
                refresh_per_second=4,
                redirect_stdout=False,
                redirect_stderr=True,
            )
            self.live.start(refresh=True)

    def text(self, message, style=""):
        message = redact(message).encode(self.console.encoding, "backslashreplace").decode(self.console.encoding)
        return Text(message, style=style)

    def write(self, message, *, style="info"):
        self.console.print(self.text(message, style), soft_wrap=not self.interactive)

    def start(self, name, size, *, announce=True):
        self.index += 1
        item = TransferProgress(self, redact(str(name)), size, self.index)
        self.active.append(item)
        if announce:
            self.current_transfer.set(item)
            self.write(item.line("Starting", time.monotonic()))
            self.status()
            self.start_live()
        return item

    def status_line(self):
        processed = sum(self.counts.values())
        waiting = "?" if self.total is None else max(0, self.total - self.index)
        total = "?" if self.total is None else self.total
        return (
            f"Concurrency {self.concurrency} | {len(self.active)} active | {waiting} waiting | "
            f"{self.counts['Completed']} completed | {self.counts['Failed']} failed | "
            f"{self.counts['Cancelled']} cancelled | {processed}/{total} processed"
        )

    def status(self):
        if self.concurrency > 1 and self.total is not None and not self.interactive:
            self.write(self.status_line())

    def retry(self, attempt, retries, delay, flood_wait):
        reason = "Waiting for Telegram rate limit" if flood_wait else "Retrying after connection failure"
        item = self.current_transfer.get()
        name = ""
        if item and not item.finished:
            name = f" for {item.name}"
            item.state = "FloodWait" if flood_wait else "Retrying"
            now = time.monotonic()
            item.samples.clear()
            item.samples.append((now, item.current))
            item.wait_until = now + delay
        self.write(f"{reason}{name}. Retry {attempt}/{retries} in {delay:g}s.", style="warning")
