#!/usr/bin/env python
import asyncio
import json
import os
import time
from itertools import groupby
from pathlib import Path
from statistics import mean, median
from tempfile import NamedTemporaryFile
from typing import Callable, Optional, TypedDict, List, cast

import click
from tabulate import tabulate
from telethon.tl.patched import Message

from telegram_upload.transfer.captions import FileSize
from telegram_upload.client import TelegramManagerClient
from telegram_upload.config import default_config
from telegram_upload.transfer.upload import NoLargeFiles

CHUNK = 1024 * 4
REPEATS = 5
BENCHMARKS = {
    "small": (1024 * 512, 3, 10),
    "medium": (1024 * 1024 * 20, 10, 10),
    "large": (1024 * 1024 * 200, 30, 5),
    "full": (1024 * 1024 * 1024 * 2, 90, 5),
}
PARALLELS = range(1, 11)
DEFAULT_PARALLEL = 4
RESULTS_FILE = 'upload_benchmark.json'
REPORT_FILE = 'upload_benchmark.rst'
RESULTS_MARKER = '.. benchmark-results-start\n'


class BenchmarkResultBreakdown(TypedDict):
    """Benchmark result breakdown dict"""
    minimum: float
    maximum: float
    average: float
    median: float
    times: List[float]


class BenchmarkResult(TypedDict):
    """Benchmark result dict"""
    size: int
    parallel: int
    benchmark: BenchmarkResultBreakdown


def create_file(size: int) -> str:
    """Create a file with the specified size"""
    file = NamedTemporaryFile(delete=False)
    with file:
        for i in range(0, size, CHUNK):
            file.write(b"\x00" * CHUNK)
    return file.name


def upload_file(client: TelegramManagerClient, path) -> Message:
    """Upload a file to Telegram"""
    messages = client.send_files("me", NoLargeFiles(client, [path]))
    if messages:
        return messages[0]


class Benchmark:
    """Benchmark a function."""
    def __init__(self, callback: Callable, repeats: int = REPEATS, wait: int = 0):
        """Initialize the benchmark"""
        self.callback = callback
        self.repeats = repeats
        self.times = []
        self.results = []
        self.wait = wait

    def __call__(self):
        for i in range(self.repeats):
            start = time.time()
            output = self.callback()
            end = time.time()
            self.results.append(output)
            self.times.append(end - start)
            if self.wait:
                time.sleep(self.wait)

    @property
    def average(self) -> float:
        """Return the average time"""
        if not self.times:
            return .0
        return mean(self.times)

    @property
    def median(self) -> float:
        """Return the median time"""
        if not self.times:
            return .0
        return median(self.times)

    @property
    def minimum(self) -> float:
        """Return the minimum time"""
        return min(self.times)

    @property
    def maximum(self) -> float:
        """Return the maximum time"""
        return max(self.times)


def benchmark_file_size(client: TelegramManagerClient, size: int, repeats: int = REPEATS, wait: int = 0,
                        parallel: Optional[int] = None) -> BenchmarkResult:
    """Benchmark the upload of a file of the specified size"""
    # reset parallel upload blocks
    parallel = cast(int, parallel or DEFAULT_PARALLEL)
    client.parallel_upload_blocks = parallel
    client.reconnecting_lock = asyncio.Lock()
    client.upload_semaphore = asyncio.Semaphore(parallel)
    # create file
    path = create_file(size)
    # benchmark upload
    benchmark = Benchmark(lambda: upload_file(client, path), repeats, wait)
    benchmark()
    click.echo(f"Size: {size} bytes  -  Parallel: {parallel}")
    click.echo(f"Median: {benchmark.median} seconds")
    click.echo(f"Average: {benchmark.average} seconds")
    click.echo(f"Minimum: {benchmark.minimum} seconds")
    click.echo(f"Maximum: {benchmark.maximum} seconds")
    click.echo("=" * 80 + "\n")
    os.remove(path)
    for message in benchmark.results:
        message.delete()
    return {
        "size": size,
        "parallel": parallel,
        "benchmark": {
            "minimum": benchmark.minimum,
            "maximum": benchmark.maximum,
            "average": benchmark.average,
            "median": benchmark.median,
            "times": benchmark.times,
        }
    }


def format_rst_size_table(key: int, grouped: List[BenchmarkResult]) -> str:
    """Format the benchmark results for one file size."""
    maximum = max([x["benchmark"]["maximum"] for x in grouped])
    minimum = min([x["benchmark"]["minimum"] for x in grouped])
    average = mean([x["benchmark"]["average"] for x in grouped])
    median_ = median([x["benchmark"]["median"] for x in grouped])
    table = tabulate(
        [
            [
                str(x["parallel"]) + (" chunks" if x["parallel"] > 1 else " chunk"),
                f"{x['benchmark']['minimum']:.2f} sec.",
                f"{x['benchmark']['maximum']:.2f} sec.",
                f"{x['benchmark']['average']:.2f} sec.",
                f"{x['benchmark']['median']:.2f} sec.",
                f"{FileSize(key / x['benchmark']['median']).for_humans}/s",
            ] for x in grouped
        ],
        headers=["Parallel", "Minimum", "Maximum", "Average", "Median", "Speed"],
        tablefmt="rst", floatfmt=".3f"
    )
    return (
        f"{table}\n\n"
        f"* **Minimum time:** {minimum:.2f} sec. ({FileSize(key / minimum).for_humans}/s)\n"
        f"* **Maximum time:** {maximum:.2f} sec. ({FileSize(key / maximum).for_humans}/s)\n"
        f"* **Average time:** {average:.2f} sec. ({FileSize(key / average).for_humans}/s)\n"
        f"* **Median time:** {median_:.2f} sec. ({FileSize(key / median_).for_humans}/s)\n"
    )


def format_rst_runs(results: List[BenchmarkResult]) -> str:
    """Format every recorded upload attempt."""
    return tabulate(
        [
            [
                FileSize(result["size"]).for_humans,
                str(result["parallel"]) + (" chunks" if result["parallel"] > 1 else " chunk"),
                f"{duration:.2f} sec.",
                f"{FileSize(result['size'] / duration).for_humans}/s",
            ]
            for result in results
            for duration in result["benchmark"]["times"]
        ],
        headers=["Filesize", "Parallel", "Time", "Speed"],
        tablefmt="rst", floatfmt=".3f"
    )


@click.group()
def cli():
    """Console script for requirements-rating."""
    pass


@cli.command()
@click.option('--repeats', '-r', default=None, type=int, help='Number of repeats')
@click.option('--benchmark', '-b', default=None, type=click.Choice(list(BENCHMARKS.keys())), help='Benchmark name')
@click.option('--parallel', '-p', default=None, type=int, help='Parallel parts uploaded')
@click.option('--results-file', '-f', default=RESULTS_FILE, type=str, help='JSON results file')
def benchmark(repeats, benchmark, parallel, results_file):
    client = TelegramManagerClient(default_config())
    client.start()
    if benchmark:
        benchmarks = [BENCHMARKS[benchmark]]
    else:
        benchmarks = list(BENCHMARKS.values())
    if parallel:
        parallels = [parallel]
    else:
        parallels = PARALLELS
    results = []
    for size, wait, def_repeats in benchmarks:
        for parallel in parallels:
            benchmark_result = benchmark_file_size(client, size, repeats or def_repeats, wait, parallel)
            results.append(benchmark_result)
    with open(results_file, 'w') as file:
        json.dump(results, file, indent=4)


@cli.command()
@click.option('--results-file', '-f', default=RESULTS_FILE, type=click.Path(exists=True, dir_okay=False),
              help='JSON results file')
def graphs(results_file):
    import matplotlib.pyplot as plt

    with open(results_file, 'r') as file:
        results: List[BenchmarkResult] = json.load(file)
    results_grouped = groupby(results, lambda x: x["size"])
    for key, grouped in results_grouped:
        grouped = list(grouped)
        fig, ax = plt.subplots()
        filesize = FileSize(key)
        ax.errorbar(
            [x["parallel"] for x in grouped],
            [x["benchmark"]["median"] for x in grouped],
            capsize=4,
            yerr=[[x["benchmark"]["median"] - x["benchmark"]["minimum"] for x in grouped],
                  [x["benchmark"]["maximum"] - x["benchmark"]["median"] for x in grouped]],
            marker='.',
            label=filesize.for_humans)
        plt.legend()
        plt.xlabel("Parallel parts")
        plt.ylabel("Time (seconds)")
        plt.grid()
        plt.title(f"Upload time for {filesize.for_humans} file (less time is better)")
        plt.savefig(f"benchmark_{filesize.for_humans.replace(' ', '_')}.png", dpi=150)


@cli.command()
@click.option('--results-file', '-f', default=RESULTS_FILE, type=click.Path(exists=True, dir_okay=False),
              help='JSON results file')
def rst(results_file):
    with open(results_file, 'r') as file:
        results: List[BenchmarkResult] = json.load(file)
    report = Path(__file__).with_name(REPORT_FILE).read_text(encoding="utf-8")
    introduction, marker, _ = report.partition(RESULTS_MARKER)
    if not marker:
        raise click.ClickException(f"Missing results marker in {REPORT_FILE}")

    sections = []
    results.sort(key=lambda result: (result["size"], result["parallel"]))
    for size, grouped in groupby(results, key=lambda result: result["size"]):
        label = FileSize(size).for_humans
        title = f"{label} results"
        chart = f"benchmark_{label.replace(' ', '_')}.png"
        table = format_rst_size_table(size, list(grouped))
        sections.append(
            f"{title}\n{'-' * len(title)}\n\n{table}\n"
            f".. image:: {chart}\n    :width: 100%\n    :alt: Upload timing chart for {label}\n"
        )

    sections.append(f"Individual runs\n---------------\n\n{format_rst_runs(results)}\n")
    Path(REPORT_FILE).write_text(f"{introduction}{marker}\n" + "\n".join(sections), encoding="utf-8")


if __name__ == '__main__':
    cli()
