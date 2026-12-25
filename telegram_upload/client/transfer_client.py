import asyncio
import errno
import random

from telethon import TelegramClient, functions

from telegram_upload.exceptions import FLOOD_WAIT_ERRORS
from telegram_upload.utils import get_environment_integer

DEFAULT_RETRIES = 3
DEFAULT_MAX_FLOOD_WAIT = 60
MAX_RETRY_DELAY = 30

FILE_PART_REQUESTS = (
    functions.upload.SaveFilePartRequest,
    functions.upload.SaveBigFilePartRequest,
    functions.upload.GetFileRequest,
    functions.upload.GetCdnFileRequest,
)
FLOOD_RETRY_REQUESTS = FILE_PART_REQUESTS + (
    functions.messages.GetDialogsRequest,
    functions.messages.GetHistoryRequest,
    functions.messages.GetMessagesRequest,
    functions.channels.GetMessagesRequest,
    functions.messages.UploadMediaRequest,
    functions.messages.SendMediaRequest,
    functions.messages.SendMultiMediaRequest,
)
NETWORK_ERRNOS = {errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT}


class TransferClient(TelegramClient):
    transfer_display = None
    _transfer_retries = None

    def configure_transfer_retries(self, retries=DEFAULT_RETRIES, max_flood_wait=DEFAULT_MAX_FLOOD_WAIT, report=None):
        """Enable transfer retries after login, with Telethon still handling transient RPC errors."""
        if retries < 0 or max_flood_wait < 0:
            raise ValueError("Retry counts and wait limits must be non-negative.")
        self._transfer_retries = retries
        self._max_flood_wait = max_flood_wait
        self._retry_report = report
        self._transfer_retry_delay = get_environment_integer("TELEGRAM_UPLOAD_MIN_RECONNECT_WAIT", 2)
        self._transfer_connect_timeout = get_environment_integer("TELEGRAM_UPLOAD_RECONNECT_TIMEOUT", 5)
        self._transfer_connect_lock = asyncio.Lock()
        self._flood_until = 0
        self._transfer_flood_error = None
        self.flood_sleep_threshold = 0
        self._raise_last_call_error = True

    async def _call(self, sender, request, ordered=False, flood_sleep_threshold=None):
        if self._transfer_retries is None:
            return await super()._call(sender, request, ordered, flood_sleep_threshold)

        loop = asyncio.get_running_loop()
        retries = self._transfer_retries
        remaining_wait = self._max_flood_wait
        retry_connection = False
        for attempt in range(retries + 1):
            delay = self._flood_until - loop.time()
            while delay > 0:
                if not retries or delay > remaining_wait:
                    raise self._transfer_flood_error
                remaining_wait -= delay
                await asyncio.sleep(delay)
                delay = self._flood_until - loop.time()

            try:
                if retry_connection and sender is self._sender and not self.is_connected():
                    async with self._transfer_connect_lock:
                        if not self.is_connected():
                            await asyncio.wait_for(self.connect(), self._transfer_connect_timeout)
                return await super()._call(sender, request, ordered, flood_sleep_threshold=0)
            except FLOOD_WAIT_ERRORS as error:
                delay = max(1, error.seconds)
                until = loop.time() + delay
                if until > self._flood_until:
                    self._flood_until = until
                    self._transfer_flood_error = error
                # Replay only this explicitly rejected request. Message requests retain their random IDs.
                if attempt == retries or delay > remaining_wait or not isinstance(request, FLOOD_RETRY_REQUESTS):
                    raise
                if self._retry_report:
                    self._retry_report(attempt + 1, retries, delay, True)
                retry_connection = False
            except (OSError, asyncio.TimeoutError) as error:
                if (
                    attempt == retries
                    or not isinstance(request, FILE_PART_REQUESTS)
                    or not (
                        isinstance(error, (ConnectionError, asyncio.TimeoutError))
                        or getattr(error, "errno", None) in NETWORK_ERRNOS
                    )
                ):
                    raise
                ceiling = min(MAX_RETRY_DELAY, max(1, self._transfer_retry_delay) * 2 ** min(attempt, 5))
                delay = random.uniform(ceiling / 2, ceiling)
                if self._retry_report:
                    self._retry_report(attempt + 1, retries, delay, False)
                await asyncio.sleep(delay)
                retry_connection = True
