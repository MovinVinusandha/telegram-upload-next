import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from telegram_upload.cli.interactive import show_checkboxlist, show_radiolist
from telegram_upload.utils import async_to_sync


class TestShowCheckboxList(unittest.TestCase):
    @unittest.skipIf(sys.version_info < (3, 8), "Python 3.8 is required")
    @patch('prompt_toolkit.application.application.Application.run_async')
    def test_show_checkbox_list(self, m):
        async def aiterator():
            iterator = iter([(x, x) for x in map(str, range(10))])
            for item in iterator:
                yield item

        async_to_sync(show_checkboxlist(aiterator()))

    @patch('telegram_upload.cli.interactive.write')
    def test_empty(self, m):
        async def aiterator():
            for item in []:
                yield item

        async_to_sync(show_checkboxlist(aiterator()))
        m.assert_called_once()


class TestShowRadioList(unittest.TestCase):
    @unittest.skipIf(sys.version_info < (3, 8), "Python 3.8 is required")
    @patch('prompt_toolkit.application.application.Application.run_async')
    def test_show_radio_list(self, m):
        async def aiterator():
            iterator = iter([(x, x) for x in map(str, range(10))])
            for item in iterator:
                yield item

        async_to_sync(show_radiolist(aiterator()))

    @patch('telegram_upload.cli.interactive.write')
    def test_empty(self, m):
        async def aiterator():
            for item in []:
                yield item

        async_to_sync(show_radiolist(aiterator()))
        m.assert_called_once()


class TestInteractiveListRendering(unittest.IsolatedAsyncioTestCase):
    async def test_download_paging_keeps_large_files_selectable(self):
        from prompt_toolkit.keys import Keys
        from telethon.tl.types import Document, DocumentAttributeFilename

        from telegram_upload.cli.interactive import PAGE_SIZE
        from telegram_upload.client.telegram_download_client import TelegramDownloadClient
        from telegram_upload.cli.commands import interactive_select_files

        large_index = PAGE_SIZE + 1
        messages = [
            SimpleNamespace(
                document=Document(index, 0, b'', None, 'application/octet-stream',
                                  4 * 1024 ** 3 if index == large_index else 1024, 1,
                                  [DocumentAttributeFilename(f'file-{index}.rar')]),
                text=None, sender=None, date=None,
            )
            for index in range(2 * PAGE_SIZE + 3)
        ]

        async def iter_messages(entity):
            self.assertEqual(entity, 'me')
            for message in messages:
                await asyncio.sleep(0)
                yield message

        client = TelegramDownloadClient(None, 1, 'test')
        client.iter_messages = iter_messages

        async def select_large_file(widget):
            self.assertEqual([value for value, _ in widget.values], messages[:PAGE_SIZE])
            widget._selected_index = PAGE_SIZE - 1
            event = Mock()
            event.app.layout.current_window.render_info.displayed_lines = range(PAGE_SIZE)
            tasks = []
            loop = asyncio.get_running_loop()

            def start_task(coro):
                tasks.append(loop.create_task(coro))

            bindings = widget.control.key_bindings
            with patch('telegram_upload.cli.interactive.asyncio.create_task', side_effect=start_task):
                for key in (Keys.Down, Keys.PageDown):
                    binding, = bindings.get_bindings_for_keys((key,))
                    binding.handler(event)
            await asyncio.gather(*tasks)
            self.assertEqual([value for value, _ in widget.values], messages)
            self.assertIn(f'file-{large_index}.rar', widget.values[large_index][1])

            widget._selected_index = large_index
            select, = bindings.get_bindings_for_keys((' ',))
            select.handler(event)
            submit, = bindings.get_bindings_for_keys((Keys.Enter,))
            submit.handler(event)
            return event.app.exit.call_args.kwargs['result']

        with patch('telegram_upload.cli.interactive.show_cli_widget', side_effect=select_large_file):
            self.assertEqual(await interactive_select_files(client, 'me'), [messages[large_index]])

    async def test_render_and_select_radio_and_checkbox(self):
        from prompt_toolkit import Application
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.layout import Layout
        from prompt_toolkit.output import DummyOutput

        from telegram_upload.cli.interactive import IterableCheckboxList, IterableRadioList

        async def items():
            yield "first", "First item"
            yield "second", "Second item"

        for widget_class, expected in ((IterableRadioList, "first"), (IterableCheckboxList, ["first"])):
            with self.subTest(widget=widget_class.__name__), create_pipe_input() as terminal_input:
                values = items()
                widget = widget_class(values)
                await widget._init(values)
                app = Application(layout=Layout(widget), input=terminal_input, output=DummyOutput())
                terminal_input.send_text(" \r")
                self.assertEqual(await app.run_async(), expected)


def test_rich_commands_keep_redirected_help_plain():
    from click.testing import CliRunner

    from telegram_upload.cli.commands import download, message, upload

    for command in (upload, download, message):
        result = CliRunner().invoke(command, ["--help"], env={"NO_COLOR": "1"})
        assert result.exit_code == 0
        assert "Usage:" in result.output and "Options:" in result.output
        assert "Example:" in result.output and "\x1b" not in result.output
