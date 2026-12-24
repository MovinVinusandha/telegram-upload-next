# -*- coding: utf-8 -*-

"""Exceptions for telegram-upload."""
import asyncio
import errno
import logging
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from traceback import walk_tb

import click
from rich.logging import RichHandler

from telegram_upload.terminal import console, protect_credentials, redact, register_proxy, write
from telethon.errors import (
    AuthKeyDuplicatedError,
    AuthKeyUnregisteredError,
    ChannelInvalidError,
    ChannelPrivateError,
    ChatIdInvalidError,
    PeerIdInvalidError,
    UsernameInvalidError,
    UsernameNotOccupiedError,
    ForbiddenError,
    UnauthorizedError,
    FloodPremiumWaitError,
    FloodWaitError,
    RPCError,
    SessionRevokedError,
    SlowModeWaitError,
)


SESSION_ERRORS = (AuthKeyDuplicatedError, AuthKeyUnregisteredError, SessionRevokedError)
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


class InvalidConfigError(TelegramUploadError):
    """A configuration file could not be decoded or validated."""


def failure_reason(error):
    if isinstance(error, InvalidApiFileError):
        return "Telegram rejected the API credentials. Check api_id and api_hash in your config."
    if isinstance(error, SESSION_ERRORS):
        if isinstance(error, SessionRevokedError):
            reason = "Telegram revoked this session."
        elif isinstance(error, AuthKeyDuplicatedError):
            reason = "Telegram rejected an authorization key used from multiple locations."
        else:
            reason = "Telegram reports an unregistered authorization key for this session."
        return f"{reason} Set a new session path in your config and sign in again."
    if isinstance(error, FLOOD_WAIT_ERRORS):
        return f"Telegram requested a wait of {error.seconds} seconds. Try again after the wait."
    if isinstance(error, TelegramUploadError):
        return error.extra_body or type(error).__name__
    if isinstance(error, UnauthorizedError):
        return f"Telegram authorization failed ({type(error).__name__}). Check your login or session."
    if isinstance(error, (ChannelInvalidError, ChannelPrivateError, ChatIdInvalidError,
                          PeerIdInvalidError, UsernameInvalidError, UsernameNotOccupiedError)):
        return f"Telegram could not access the chat ({type(error).__name__}). Check its identifier and your access."
    if isinstance(error, ForbiddenError):
        return f"Telegram denied access ({type(error).__name__}). Check your chat membership and permissions."
    if isinstance(error, RPCError):
        return f"Telegram rejected the request ({type(error).__name__})."
    if isinstance(error, asyncio.TimeoutError):
        return "The connection timed out. Check your connection and try again."
    if isinstance(error, ConnectionError):
        return "The connection failed. Check your network and proxy settings before trying again."
    if isinstance(error, ValueError):
        return "A value was rejected. Check the chat identifier and command settings. Use --debug for details."
    if isinstance(error, OSError):
        reason = {
            errno.ENOSPC: "Free disk space and try again.",
            errno.EACCES: "Check local filesystem permissions.",
            errno.EPERM: "Check local filesystem permissions.",
            errno.ENOENT: "Check that the local path exists.",
            errno.ENETUNREACH: "Check your network and proxy settings before trying again.",
            errno.ENETDOWN: "Check your network connection.",
            errno.EHOSTUNREACH: "Check your network and proxy settings before trying again.",
        }.get(error.errno, "A filesystem or connection operation failed.")
        path = f" Path: {error.filename!r}." if error.filename else ""
        return reason + path
    return "Unexpected error. Run again with --debug for diagnostic details."


_secondary_failures = ContextVar("secondary_transfer_failures", default=None)


def report_secondary_failure(error):
    failures = _secondary_failures.get()
    if failures is None:
        write(f"Warning: Additional transfer error. {failure_reason(error)}", err=True, style="warning")
    else:
        failures.append(error)


@contextmanager
def preserve_failure(cleanup):
    try:
        yield
    except BaseException:
        try:
            cleanup()
        except Exception as error:
            report_secondary_failure(error)
        raise
    else:
        cleanup()

def log_failure(operation, error):
    # RPC messages and exception arguments can contain credentials or request data.
    # Record only exception types and frame locations, including chained causes.
    logger = logging.Logger("telegram_upload", logging.DEBUG)
    handler = RichHandler(console=console(stderr=True), show_time=False, show_path=False)
    logger.addHandler(handler)
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        logger.debug("%s", redact(f"{operation}: {type(error).__name__}"))
        for frame, line in walk_tb(error.__traceback__):
            logger.debug("%s", redact(f"  {frame.f_globals.get('__name__', '?')}:{line} in {frame.f_code.co_name}"))
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)


def catch(fn, *, operation=None, debug=False):
    @wraps(fn)
    def wrap(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except asyncio.CancelledError:
            raise click.Abort() from None
        except (click.ClickException, click.Abort, click.exceptions.Exit):
            raise
        except Exception as error:
            reason = failure_reason(error)
            prefix = f"{operation} failed. " if operation else ""
            write(f"Error: {prefix}{reason}", err=True, style="error")
            if debug:
                log_failure(operation, error)
            code = error.error_code if isinstance(error, TelegramUploadError) else 1
            if isinstance(error, OSError) and error.errno == errno.ENOSPC:
                code = TelegramUploadNoSpaceError.error_code
            sys.exit(code)

    return wrap


def diagnostics(operation):
    def decorate(callback):
        @click.option("--debug", is_flag=True, help="Show diagnostic exception types and stack locations on stderr.")
        @wraps(callback)
        def invoke(*args, debug=False, **kwargs):
            with protect_credentials():
                register_proxy(kwargs.get("proxy"))
                failures = []
                token = _secondary_failures.set(failures)
                try:
                    return catch(callback, operation=operation, debug=debug)(*args, **kwargs)
                finally:
                    _secondary_failures.reset(token)
                    for error in failures:
                        write(f"Warning: Additional transfer error. {failure_reason(error)}", err=True, style="warning")
                        if debug:
                            log_failure(operation, error)

        return invoke

    return decorate
