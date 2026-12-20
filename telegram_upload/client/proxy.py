"""Translate proxy settings into Telethon connection arguments."""

import os
from typing import Optional
from urllib.parse import urlparse

from telegram_upload.exceptions import TelegramProxyError

PROXY_ENVIRONMENT_VARIABLE_NAMES = [
    "TELEGRAM_UPLOAD_PROXY",
    "HTTPS_PROXY",
    "HTTP_PROXY",
]


def get_proxy_environment_variable():
    for env_name in PROXY_ENVIRONMENT_VARIABLE_NAMES:
        if env_name in os.environ:
            return os.environ[env_name]


def parse_proxy_string(proxy: Optional[str]):
    if not proxy:
        return None
    proxy_parsed = urlparse(proxy)
    if not proxy_parsed.scheme or not proxy_parsed.hostname or not proxy_parsed.port:
        raise TelegramProxyError("Malformed proxy address: {}".format(proxy))
    if proxy_parsed.scheme == "mtproxy":
        return ("mtproxy", proxy_parsed.hostname, proxy_parsed.port, proxy_parsed.username)
    try:
        import socks
    except ImportError:
        raise TelegramProxyError(
            "pysocks module is required for use HTTP/socks proxies. "
            "Reinstall the package with its runtime dependencies."
        )
    proxy_type = {
        "http": socks.HTTP,
        "socks4": socks.SOCKS4,
        "socks5": socks.SOCKS5,
    }.get(proxy_parsed.scheme)
    if proxy_type is None:
        raise TelegramProxyError("Unsupported proxy type: {}".format(proxy_parsed.scheme))
    return (proxy_type, proxy_parsed.hostname, proxy_parsed.port, True, proxy_parsed.username, proxy_parsed.password)
