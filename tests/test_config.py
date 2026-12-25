import unittest
from unittest.mock import patch, mock_open

from telegram_upload.config import default_config, CONFIG_FILE


class TestDefaultConfig(unittest.TestCase):
    @patch('telegram_upload.config.os.path.lexists', return_value=True)
    def test_exists(self, m):
        self.assertEqual(default_config(), CONFIG_FILE)
        self.assertEqual(m.call_count, 1)

    @patch('builtins.open', mock_open())
    @patch('telegram_upload.config.os')
    @patch('telegram_upload.config.click')
    @patch('telegram_upload.config.json')
    @patch('telegram_upload.config.account_prompt', return_value='api_hash')
    def test_create(self, m_prompt, m_json, m_click, m_os):
        m_os.path.lexists.return_value = False
        m_click.prompt.return_value = 'api_id'
        self.assertEqual(default_config(), CONFIG_FILE)
        m_prompt.assert_called_once_with('Enter your api_hash', password=True)
        self.assertEqual(m_json.dump.call_count, 1)
        self.assertEqual(m_json.dump.call_args[0][0], {'api_id': 'api_id', 'api_hash': 'api_hash'})
