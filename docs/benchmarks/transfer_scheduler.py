"""Measure the bounded scheduler with simulated I/O and optional Rich rendering."""

import asyncio
import os
import time
import tracemalloc

from rich.console import Console

from telegram_upload.cli.transfer_display import TransferDisplay
from telegram_upload.transfer.concurrent import run_transfers


async def measure(count, concurrency, render):
    active = peak = completed = 0
    display = TransferDisplay("Downloading")
    display.total = count
    display.concurrency = concurrency
    with open(os.devnull, "w", encoding="utf-8") as sink:
        display.console = Console(file=sink, width=80, force_terminal=True)
        display.interactive = True

        async def transfer(index):
            nonlocal active, peak, completed
            active += 1
            peak = max(peak, active)
            progress = display.start(f"file-{index}.bin", 1024, announce=False) if render else None
            await asyncio.sleep(0.001)
            if progress:
                progress(1024, 1024)
                if index % 100 == 0:
                    display.console.print(display.dashboard())
                progress.finish("Completed")
            completed += 1
            active -= 1

        tracemalloc.start()
        start = time.perf_counter()
        cpu_start = time.process_time()
        try:
            await run_transfers(range(count), transfer, concurrency)
            elapsed = time.perf_counter() - start
            cpu = time.process_time() - cpu_start
            _, memory = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert completed == count and peak == concurrency
        print(
            f"{count:5d} {concurrency} {str(render):5s} {elapsed:7.3f} "
            f"{count / elapsed:8.1f} {cpu:7.3f} {memory / 1024:8.1f} {peak}"
        )


async def main():
    print("Files Slots Rich   Wall s  Files/s   CPU s  Peak KiB Active")
    for count in (12, 3000):
        for concurrency in (1, 2, 3):
            for render in (False, True):
                await measure(count, concurrency, render)


if __name__ == "__main__":
    asyncio.run(main())
