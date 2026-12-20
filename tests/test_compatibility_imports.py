from importlib import import_module

import pytest


@pytest.mark.parametrize(
    ("old_module", "new_module"),
    [
        ("management", "cli.commands"),
        ("upload_files", "transfer.upload"),
        ("download_files", "transfer.download"),
        ("caption_formatter", "transfer.captions"),
        ("client.progress_bar", "transfer.progress"),
        ("video", "media.processing"),
    ],
)
def test_moved_modules_reuse_the_same_module(old_module, new_module):
    assert import_module(f"telegram_upload.{old_module}") is import_module(f"telegram_upload.{new_module}")


def test_interactive_cli_keeps_legacy_exports():
    legacy = import_module("telegram_upload.cli")
    interactive = import_module("telegram_upload.cli.interactive")

    for name in (
        "PAGE_SIZE",
        "IterableCheckboxList",
        "IterableDialogList",
        "IterableRadioList",
        "show_checkboxlist",
        "show_cli_widget",
        "show_radiolist",
    ):
        assert getattr(legacy, name) is getattr(interactive, name)
