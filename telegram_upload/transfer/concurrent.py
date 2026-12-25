"""Bounded scheduling for independent file transfers."""

import asyncio

from telegram_upload.exceptions import report_secondary_failure

MAX_CONCURRENT = 3


def transfer_limit(requested):
    if requested < 1:
        raise ValueError("Concurrency must be at least 1.")
    return min(requested, MAX_CONCURRENT)


async def cancel_and_report(tasks, primary):
    for task in tasks:
        task.cancel()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, Exception) and result is not primary:
            report_secondary_failure(result)


async def run_transfers(files, transfer, concurrent):
    source = iter(files)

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
    primary = None
    try:
        await asyncio.gather(*tasks)
    except BaseException as error:
        primary = error
        raise
    finally:
        await cancel_and_report(tasks, primary)
        close = getattr(source, "close", None)
        if close is not None:
            try:
                close()
            except Exception as error:
                if primary is None:
                    raise
                report_secondary_failure(error)
