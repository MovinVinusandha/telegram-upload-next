import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch, Mock

from telegram_upload.utils import async_to_sync, sizeof_fmt, scantree


class TestSizeOfFmt(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(sizeof_fmt(1023), '1023.0B')

    def test_kibibytes(self):
        self.assertEqual(sizeof_fmt(2400), '2.3KiB')

    def test_exact_mebibytes(self):
        self.assertEqual(sizeof_fmt((1024 ** 2) * 3), '3.0MiB')


class TestScanTree(unittest.TestCase):
    @patch('telegram_upload.utils.scandir', return_value=[])
    def test_empty_directory(self, m):
        self.assertEqual(list(scantree('foo')), [])

    @patch('telegram_upload.utils.scandir')
    def test_files(self, m):
        file = Mock()
        file.is_dir.return_value = False
        m.return_value = [file] * 3
        self.assertEqual(list(scantree('foo')), m.return_value)

    @patch('telegram_upload.utils.scandir')
    def test_directory(self, m):
        directory = Mock()
        directory.is_dir.side_effect = [True, False]
        file = Mock()
        file.is_dir.return_value = False
        side_effect = [[directory], [file] * 3]
        m.side_effect = side_effect
        self.assertEqual(list(scantree('foo')), side_effect[-1])


class TestAsyncToSync(unittest.TestCase):
    def test_creates_and_reuses_current_loop_in_thread(self):
        async def running_loop():
            return asyncio.get_running_loop()

        def run_without_loop():
            loop = async_to_sync(running_loop())
            try:
                self.assertIs(asyncio.get_event_loop(), loop)
                self.assertIs(async_to_sync(running_loop()), loop)
            finally:
                asyncio.set_event_loop(None)
                loop.close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(run_without_loop).result()
