import getpass
import re
import sys
from typing import Union

import click
import telethon.sync  # noqa: F401 - enables synchronous Telethon calls
from telethon.errors import ApiIdInvalidError, PhoneNumberInvalidError, UpdateAppToLoginError
from telethon.network import ConnectionTcpMTProxyRandomizedIntermediate
from telethon.tl.types import User, InputPeerUser

from telegram_upload.client.proxy import (
    PROXY_ENVIRONMENT_VARIABLE_NAMES as PROXY_ENVIRONMENT_VARIABLE_NAMES,
    get_proxy_environment_variable as get_proxy_environment_variable,
    parse_proxy_string as parse_proxy_string,
)
from telegram_upload.client.telegram_download_client import TelegramDownloadClient
from telegram_upload.client.telegram_upload_client import TelegramUploadClient
from telegram_upload.config import SESSION_FILE, load_config
from telegram_upload.exceptions import InvalidApiFileError, TelegramUploadError
from telegram_upload.terminal import account_prompt
from telegram_upload.transfer.download import get_message_file_attribute as get_message_file_attribute

if sys.version_info < (3, 8):
    cached_property = property
else:
    from functools import cached_property


BOT_USER_MAX_FILE_SIZE = 52428800  # 50MB
# Telegram app configuration allows 4,000 or 8,000 parts of up to 512 KiB each.
USER_MAX_FILE_SIZE = 4_000 * 512 * 1024
PREMIUM_USER_MAX_FILE_SIZE = 8_000 * 512 * 1024
USER_MAX_CAPTION_LENGTH = 1024
PREMIUM_USER_MAX_CAPTION_LENGTH = 2048


def phone_match(value):
    value = value.strip()
    number = re.sub(r'[^0-9]', '', value)
    if not re.fullmatch(r'\+?[0-9.()\[\] \-]+', value) or not re.fullmatch(r'[1-9][0-9]{0,14}', number):
        raise ValueError('Enter an international phone number with its country code (for example, +441234567890).')
    return '+' + number


class TelegramManagerClient(TelegramUploadClient, TelegramDownloadClient):
    def __init__(self, config_file, proxy=None, **kwargs):
        config = load_config(config_file)
        self.config_file = config_file
        proxy = proxy if proxy is not None else get_proxy_environment_variable()
        proxy = parse_proxy_string(proxy)
        if proxy and proxy[0] == 'mtproxy':
            proxy = proxy[1:]
            kwargs['connection'] = ConnectionTcpMTProxyRandomizedIntermediate
        super().__init__(config.get('session', SESSION_FILE), config['api_id'], config['api_hash'],
                         proxy=proxy, **kwargs)

    def start(
            self,
            phone=lambda: click.prompt('Please enter your phone number with its country code', type=phone_match),
            password=lambda: getpass.getpass('Please enter your password: '),
            *,
            bot_token=None, force_sms=False, code_callback=None,
            first_name='New User', last_name='', max_attempts=3):
        if code_callback is None:
            def code_callback():
                return account_prompt("Enter the Telegram verification code", password=True)

        try:
            return super().start(phone=phone, password=password, bot_token=bot_token, force_sms=force_sms,
                                 code_callback=code_callback, first_name=first_name, last_name=last_name,
                                 max_attempts=max_attempts)
        except ApiIdInvalidError:
            raise InvalidApiFileError(self.config_file)
        except PhoneNumberInvalidError as error:
            raise TelegramUploadError('Telegram rejected the phone number. Check the country code and number.') from error
        except UpdateAppToLoginError as error:
            raise TelegramUploadError(
                'Telegram requires a newer login client. Rebuild the Docker image or update your installation.'
            ) from error

    @cached_property
    def me(self) -> Union[User, InputPeerUser]:
        return self.get_me()

    @property
    def max_file_size(self):
        if hasattr(self.me, 'premium') and self.me.premium:
            return PREMIUM_USER_MAX_FILE_SIZE
        elif self.me.bot:
            return BOT_USER_MAX_FILE_SIZE
        else:
            return USER_MAX_FILE_SIZE

    @property
    def max_caption_length(self):
        if hasattr(self.me, 'premium') and self.me.premium:
            return PREMIUM_USER_MAX_CAPTION_LENGTH
        else:
            return USER_MAX_CAPTION_LENGTH
