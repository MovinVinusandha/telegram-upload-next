import logging
import json
import re
import sqlite3
import sys
from typing import Union

import click
from telethon import utils
import telethon.sync  # noqa: F401 - enables synchronous Telethon calls
from telethon.errors import ApiIdInvalidError, PasswordHashInvalidError, PhoneNumberInvalidError, UpdateAppToLoginError
from telethon.network import ConnectionTcpMTProxyRandomizedIntermediate
from telethon.tl.types import Channel, ChannelForbidden, Chat, ChatForbidden, InputPeerUser, User

from telegram_upload.client.proxy import (
    PROXY_ENVIRONMENT_VARIABLE_NAMES as PROXY_ENVIRONMENT_VARIABLE_NAMES,
    get_proxy_environment_variable as get_proxy_environment_variable,
    parse_proxy_string as parse_proxy_string,
)
from telegram_upload.client.telegram_download_client import TelegramDownloadClient
from telegram_upload.client.telegram_upload_client import TelegramUploadClient
from telegram_upload.config import SESSION_FILE, load_config
from telegram_upload.exceptions import InvalidApiFileError, InvalidConfigError, TelegramUploadError
from telegram_upload.terminal import account_prompt, register_credentials, register_proxy
from telegram_upload.transfer.download import get_message_file_attribute as get_message_file_attribute

if sys.version_info < (3, 8):
    cached_property = property
else:
    from functools import cached_property


# Telethon can log complete request objects even at ERROR level.
_transport_logger = logging.getLogger("telegram_upload.transport")
_transport_logger.setLevel(logging.CRITICAL + 1)
_transport_logger.propagate = False
_transport_logger.addHandler(logging.NullHandler())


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
        try:
            config = load_config(config_file)
        except (json.JSONDecodeError, UnicodeError) as error:
            raise InvalidConfigError("Invalid config file. Check that it contains valid UTF-8 JSON.") from error
        api_id = config.get("api_id") if isinstance(config, dict) else None
        if isinstance(api_id, str) and re.fullmatch(r"[0-9]{1,10}", api_id):
            api_id = int(api_id)
        if (
            not isinstance(config, dict)
            or type(api_id) is not int
            or not 0 < api_id < 2**31
            or not isinstance(config.get("api_hash"), str)
            or not config["api_hash"].strip()
            or ("session" in config and not isinstance(config["session"], str))
        ):
            raise InvalidConfigError("Check api_id, api_hash, and the optional session path in your config file.")
        register_credentials(config["api_hash"], config.get("session"))
        self.config_file = config_file
        proxy = proxy if proxy is not None else get_proxy_environment_variable()
        register_proxy(proxy)
        proxy = parse_proxy_string(proxy)
        kwargs.setdefault("base_logger", _transport_logger)
        if proxy and proxy[0] == 'mtproxy':
            proxy = proxy[1:]
            kwargs['connection'] = ConnectionTcpMTProxyRandomizedIntermediate
        try:
            super().__init__(config.get("session", SESSION_FILE), api_id, config["api_hash"], proxy=proxy, **kwargs)
        except sqlite3.DatabaseError as error:
            raise TelegramUploadError(
                "Could not open the Telegram session database. Check its path and permissions, and close other "
                "processes using it. If it is damaged, configure a new session path and sign in again."
            ) from error

    def start(
            self,
            phone=lambda: click.prompt('Please enter your phone number with its country code', type=phone_match, err=True),
            password=lambda: account_prompt('Please enter your password', password=True),
            *,
            bot_token=None, force_sms=False, code_callback=None,
            first_name='New User', last_name='', max_attempts=3):
        register_credentials(bot_token)
        if code_callback is None:
            def code_callback():
                return account_prompt("Enter the Telegram verification code", password=True)

        try:
            return super().start(phone=phone, password=password, bot_token=bot_token, force_sms=force_sms,
                                 code_callback=code_callback, first_name=first_name, last_name=last_name,
                                 max_attempts=max_attempts)
        except ApiIdInvalidError as error:
            raise InvalidApiFileError(self.config_file) from error
        except PhoneNumberInvalidError as error:
            raise TelegramUploadError('Telegram rejected the phone number. Check the country code and number.') from error
        except PasswordHashInvalidError as error:
            raise TelegramUploadError("Telegram rejected the two-step verification password.") from error
        except RuntimeError as error:
            if str(error) != f"{max_attempts} consecutive sign-in attempts failed. Aborting":
                raise
            raise TelegramUploadError("Telegram sign-in attempts exhausted. Request a fresh verification code.") from error
        except UpdateAppToLoginError as error:
            raise TelegramUploadError(
                'Telegram requires a newer login client. Rebuild the Docker image or update your installation.'
            ) from error

    def check_upload_destination(self, destination, paths, *, force_file=False):
        """Reject restrictions Telegram reports before any file data is uploaded."""
        if destination == "me":
            return
        try:
            chat = self.get_entity(destination)
        except ValueError as error:
            raise TelegramUploadError("Could not find the destination chat. Check its identifier and your access.") from error
        if isinstance(chat, (ChatForbidden, ChannelForbidden)) or (
            isinstance(chat, Chat) and (chat.left or chat.deactivated)
        ) or (isinstance(chat, Channel) and chat.left and chat.join_to_send):
            raise TelegramUploadError("The destination chat is inaccessible. Check your chat membership.")
        if not isinstance(chat, (Chat, Channel)) or chat.creator:
            return

        admin = chat.admin_rights
        if isinstance(chat, Channel) and chat.broadcast:
            if not admin or not admin.post_messages:
                raise TelegramUploadError("You need permission to post in the destination channel.")
            return
        restrictions = [getattr(chat, "banned_rights", None)]
        if not admin:
            restrictions.append(chat.default_banned_rights)
        def denied(permission):
            return any(getattr(rights, permission, False) for rights in restrictions)

        media = ("send_docs", "send_photos", "send_videos", "send_audios", "send_voices", "send_roundvideos")
        if denied("send_messages") or denied("send_media") or all(map(denied, media)):
            raise TelegramUploadError("You do not have permission to send files in the destination chat.")
        documents_denied = denied("send_docs")
        photos_denied = denied("send_photos")
        if documents_denied or photos_denied:
            for path in paths:
                if not force_file and utils.is_image(path):
                    if photos_denied:
                        raise TelegramUploadError(f"You do not have permission to send {path!r} as a photo in this chat.")
                elif documents_denied and (
                    force_file or not any(kind(path) for kind in (utils.is_audio, utils.is_video, utils.is_gif))
                ):
                    raise TelegramUploadError(f"You do not have permission to send {path!r} as a document in this chat.")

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
