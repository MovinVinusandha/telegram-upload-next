# -*- coding: utf-8 -*-

"""Exceptions for telegram-upload."""
import asyncio
import sys

from telegram_upload.terminal import write
from telethon.errors import (
    AuthKeyUnregisteredError,
    FloodPremiumWaitError,
    FloodWaitError,
    RPCError,
    SessionRevokedError,
    SlowModeWaitError,
)

from telegram_upload.config import prompt_config


SESSION_ERRORS = (AuthKeyUnregisteredError, SessionRevokedError)
FLOOD_WAIT_ERRORS = (FloodWaitError, FloodPremiumWaitError, SlowModeWaitError)


class ThumbError(Exception):
    pass


class ThumbVideoError(ThumbError):
    pass


class TelegramUploadError(Exception):
    body = ''
    error_code = 1

    def __init__(self, extra_body=''):
        self.extra_body = extra_body

    def __str__(self):
        msg = self.__class__.__name__
        if self.body:
            msg += ': {}'.format(self.body)
        if self.extra_body:
            msg += ('. {}' if self.body else ': {}').format(self.extra_body)
        return msg


class MissingFileError(TelegramUploadError):
    pass


class InvalidApiFileError(TelegramUploadError):
    def __init__(self, config_file, extra_body=''):
        self.config_file = config_file
        super().__init__(extra_body)


class TelegramInvalidFile(TelegramUploadError):
    error_code = 3

    def __init__(self, extra_body='', *, path=None):
        super().__init__(extra_body)
        self.path = path


class TelegramUploadNoSpaceError(TelegramUploadError):
    error_code = 28


class TelegramUploadDataLoss(TelegramUploadError):
    error_code = 29


class TelegramProxyError(TelegramUploadError):
    error_code = 30


class TelegramEnvironmentError(TelegramUploadError):
    error_code = 31


def catch(fn):
    def wrap(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except InvalidApiFileError as e:
            write('The api_id/api_hash combination is invalid. Re-enter both values.')
            prompt_config(e.config_file)
            return catch(fn)(*args, **kwargs)
        except SESSION_ERRORS as error:
            reason = ('Telegram revoked this session.' if isinstance(error, SessionRevokedError)
                      else 'Telegram reports an unregistered authorization key for this session.')
            write(f'Error: {reason} Set a new session path in your config and sign in again.', err=True, style="error")
            sys.exit(1)
        except FLOOD_WAIT_ERRORS as error:
            write(
                f"Error: Telegram requested a wait of {error.seconds} seconds. Automatic waiting stopped.",
                err=True, style="error",
            )
            sys.exit(1)
        except TelegramUploadError as e:
            write(f'Error: {e}', err=True, style='error')
            exit(e.error_code)
        except (RPCError, ConnectionError, asyncio.TimeoutError) as error:
            write(f"Error: Telegram operation failed ({type(error).__name__}).", err=True, style="error")
            sys.exit(1)
    return wrap
