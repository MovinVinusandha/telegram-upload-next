"""Bounded scheduling for independent file transfers."""

import asyncio

MAX_CONCURRENT = 3


def transfer_limit(requested):
    if requested < 1:
        raise ValueError("Concurrency must be at least 1.")
    return min(requested, MAX_CONCURRENT)


async def run_transfers(files, transfer, concurrent):
    source = (file for file in files)

    stopped = False

    async def worker():
        nonlocal stopped
        try:
            while not stopped:
                file = next(source, None)
                if file is None:
                    return
                await transfer(file)
        except BaseException:
            stopped = True
            raise

    tasks = [asyncio.create_task(worker()) for _ in range(transfer_limit(concurrent))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        source.close()
