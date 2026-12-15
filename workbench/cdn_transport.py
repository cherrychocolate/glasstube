"""Bounded HTTPS reuse for validated, anonymous media GETs only."""
import http.client
import threading
import time
import urllib.parse
import urllib.request

_idle = []
_lock = threading.Lock()


def _take(key):
    now = time.monotonic()
    with _lock:
        while _idle and _idle[0][0] <= now:
            _idle.pop(0)[2].close()
        for index in reversed(range(len(_idle))):
            if _idle[index][1] == key:
                return _idle.pop(index)[2]
    return None


class MediaResponse:
    def __init__(self, response, connection, key, reused):
        self.response = response
        self.connection = connection
        self.key = key
        self.status = response.status
        self.headers = response.headers
        self.reused = reused
        self.read = response.read
        self.read1 = response.read1

    def close(self):
        connection, self.connection = self.connection, None
        if connection is None:
            return
        complete = self.response.length == 0 and self.response.isclosed()
        self.response.close()
        if complete and connection.sock and self.status in (200, 206):
            with _lock:
                if len(_idle) >= 4:
                    _idle.pop(0)[2].close()
                _idle.append((time.monotonic() + 15, self.key, connection))
        else:
            connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def fetch(request, timeout, fallback):
    url = urllib.parse.urlsplit(request.full_url)
    proxy = urllib.request.getproxies().get('https')
    if proxy and urllib.request.proxy_bypass(url.hostname):
        proxy = None
    if proxy:
        tunnel = urllib.parse.urlsplit(proxy)
        if tunnel.scheme != 'http' or tunnel.username or not tunnel.hostname:
            return fallback(request, timeout=timeout)
    key = (url.hostname, proxy)
    connection = _take(key)
    reused = connection is not None
    path = urllib.parse.urlunsplit(('', '', url.path or '/', url.query, ''))
    try:
        if reused:
            connection.sock.settimeout(timeout)
        elif proxy:
            connection = http.client.HTTPSConnection(tunnel.hostname, tunnel.port or 80, timeout=timeout)
            connection.set_tunnel(url.hostname, 443)
        else:
            connection = http.client.HTTPSConnection(url.hostname, timeout=timeout)
        connection.request('GET', path, headers=dict(request.header_items()))
        return MediaResponse(connection.getresponse(), connection, key, reused)
    except (OSError, http.client.HTTPException) as exc:
        if connection:
            connection.close()
        if reused:
            return fallback(request, timeout=timeout)
        raise OSError('CDN connection failed') from exc
