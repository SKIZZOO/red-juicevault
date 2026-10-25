"""Public-network-only HTTP connections for untrusted media URLs."""
import ipaddress
import socket
from urllib.parse import urlsplit

import aiohttp

MAX_MEDIA_BYTES = 128 * 1024 * 1024
MEDIA_TIMEOUT_SECONDS = 180


def public_address(address):
    ip = ipaddress.ip_address(address.split('%')[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def validate_media_url(url):
    parsed = urlsplit(str(url))
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Media requires an HTTP or HTTPS URL')
    if parsed.username is not None or parsed.password is not None:
        raise ValueError('Credentials in media URLs are not allowed')
    if parsed.port not in (None, 80, 443):
        raise ValueError('Media URLs must use port 80 or 443')
    host = parsed.hostname.rstrip('.').lower()
    if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal')):
        raise ValueError('Private media destinations are not allowed')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not public_address(host):
            raise ValueError('Private media destinations are not allowed')
    return str(url)


class PublicResolver(aiohttp.abc.AbstractResolver):
    """Validate the exact resolved addresses passed to the HTTP connector."""
    def __init__(self):
        self._resolver = aiohttp.resolver.ThreadedResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        records = await self._resolver.resolve(host, port, family)
        if not records or any(not public_address(r['host']) for r in records):
            raise OSError('Private media destinations are not allowed')
        return records

    async def close(self):
        await self._resolver.close()


class PublicConnector(aiohttp.TCPConnector):
    # aiohttp bypasses the resolver for literal IPs; check those too, including redirects.
    async def _resolve_host(self, host, port, traces=None):
        records = await super()._resolve_host(host, port, traces=traces)
        if not records or any(not public_address(r['host']) for r in records):
            raise OSError('Private media destinations are not allowed')
        return records


def public_session(**kwargs):
    return aiohttp.ClientSession(
        connector=PublicConnector(resolver=PublicResolver(), limit=8),
        trust_env=False,
        **kwargs,
    )


def validate_external_url(url):
    """External extraction is limited to explicitly supported public providers."""
    validate_media_url(url)
    host = urlsplit(url).hostname.rstrip('.').lower()
    providers = ('youtube.com', 'youtu.be', 'soundcloud.com', 'bandcamp.com')
    if not any(host == p or host.endswith('.' + p) for p in providers):
        raise ValueError('Supported external URLs: YouTube, SoundCloud and Bandcamp')
    return url
