"""Download a small file from the internet, and never from the local network.

An assistant that was misled could ask for an address inside the home, such as
the router's. So only https addresses on the normal port are used, every
redirect goes through the same checks, and the addresses a name leads to are
checked in the resolver, which is what the connection then uses. Checking the
name beforehand isn't enough, because it can lead elsewhere a moment later.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.resolver import ThreadedResolver
from yarl import URL

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.ssl import client_context

_MAX_REDIRECTS = 5
_TIMEOUT = 30


class _NotPublicError(HomeAssistantError):
    """The address isn't on the internet."""

    def __init__(self) -> None:
        super().__init__(
            "That address leads to a private or local network, so it wasn't used."
        )


def is_public(address: str) -> bool:
    """Return if an IP address is an ordinary address on the internet."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    # is_global alone allows multicast, old local addresses and IPv6 addresses
    # that translate to any IPv4 address
    return (
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not getattr(ip, "is_site_local", False)
    )


class PublicResolver(AbstractResolver):
    """Look up names, and refuse one that leads to anything but public addresses."""

    def __init__(self) -> None:
        """Initialize."""
        self._resolver = ThreadedResolver()

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        """Look up a name."""
        found = await self._resolver.resolve(host, port, family)
        if not all(is_public(result["host"]) for result in found):
            raise _NotPublicError
        return found

    async def close(self) -> None:
        """Close."""
        await self._resolver.close()


def _check(url: URL) -> None:
    if url.scheme != "https" or not url.host:
        raise HomeAssistantError("Only complete https:// addresses can be used.")
    if url.user is not None or url.password is not None:
        raise HomeAssistantError("The address must not contain a user name or password.")
    if url.port != 443:
        raise HomeAssistantError("The address must not have a port number.")
    try:
        ipaddress.ip_address(url.host)
    except ValueError:
        return
    # The connection wouldn't use the resolver for these
    raise HomeAssistantError("Use an address with a name, not an IP address.")


def _ssl_context() -> ssl.SSLContext:
    return client_context()


async def _fetch(address: str, limit: int) -> bytes:
    try:
        url = URL(address)
        _check(url)
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=PublicResolver(), ssl=_ssl_context()),
            cookie_jar=aiohttp.DummyCookieJar(),
            # A compressed answer could unpack to far more than the limit
            auto_decompress=False,
            headers={"Accept-Encoding": "identity", "User-Agent": "HomeAssistant"},
            trust_env=False,
        ) as session:
            for _ in range(_MAX_REDIRECTS + 1):
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in (301, 302, 303, 307, 308):
                        url = url.join(URL(response.headers.get("Location", "")))
                        _check(url)
                        continue
                    if response.status != 200:
                        raise HomeAssistantError(
                            f"The website answered with status {response.status}."
                        )
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        data += chunk
                        if len(data) > limit:
                            raise HomeAssistantError(
                                f"The file is larger than {limit // 1024 // 1024} MB."
                            )
                    return bytes(data)
    except ValueError as err:  # also aiohttp.InvalidURL
        raise HomeAssistantError("That isn't a valid address.") from err
    raise HomeAssistantError("The address redirects too many times.")


async def async_download(address: str, limit: int) -> bytes:
    """Return the contents of a file on the internet, up to limit bytes."""
    try:
        async with asyncio.timeout(_TIMEOUT):
            return await _fetch(address, limit)
    except TimeoutError as err:
        raise HomeAssistantError("The download took too long.") from err
    except (aiohttp.ClientError, OSError) as err:
        # The name of the error only: its text can hold what the website sent
        raise HomeAssistantError(f"The download failed ({type(err).__name__}).") from err
