"""Rich progress for standalone client calls without a CLI batch display."""

from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn, TransferSpeedColumn

from telegram_upload.terminal import console, supports_live


def get_progress_bar(action, file, length):
    output = console(stderr=True)
    bar = Progress(
        TextColumn("{task.description}", markup=False),
        BarColumn(),
        TaskProgressColumn(),
        TransferSpeedColumn(),
        console=output,
        disable=not supports_live(output),
        transient=True,
        redirect_stdout=False,
        redirect_stderr=False,
    )
    task = bar.add_task(f"{action} {file!r}", total=length)
    bar.start()

    def progress(current, total):
        bar.update(task, completed=current, total=total)

    return progress, bar
