from unittest.mock import patch

from telegram_upload.transfer.progress import get_progress_bar


def test_absolute_rich_progress():
    with patch("telegram_upload.transfer.progress.Progress") as progress_class:
        callback, bar = get_progress_bar("Uploading", "[bold]file", 100)
        bar.add_task.assert_called_once_with("Uploading '[bold]file'", total=100)
        callback(10, 100)
        callback(5, None)
        assert [call.kwargs["completed"] for call in bar.update.call_args_list] == [10, 5]
        progress_class.return_value.start.assert_called_once()
