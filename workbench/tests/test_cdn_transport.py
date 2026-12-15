import io
import http.client
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

import cdn_transport as cdn


def response():
    sock = Mock()
    sock.makefile.return_value = io.BytesIO(
        b'HTTP/1.1 206 Partial Content\r\nContent-Length: 4\r\n\r\ndata')
    result = http.client.HTTPResponse(sock)
    result.begin()
    return result


class TransportTests(unittest.TestCase):
    def setUp(self):
        for pa in [patch.object(cdn, '_idle', []),
                   patch.object(cdn.urllib.request, 'getproxies', return_value={})]:
            pa.start()
            self.addCleanup(pa.stop)
        factory = patch.object(cdn.http.client, 'HTTPSConnection')
        self.create = factory.start()
        self.addCleanup(factory.stop)
        self.create.return_value.getresponse.side_effect = response
        self.request = Request('https://video.bilivideo.com/test', headers={'Range':'bytes=0-3'})

    def test_complete_reuses_same_host(self):
        with cdn.fetch(self.request,4,None) as first:
            self.assertEqual(first.read(),b'data')
        with cdn.fetch(self.request,8,None) as second:
            self.assertTrue(second.reused)
            self.assertEqual(second.read1(32768),b'data')
        self.create.assert_called_once()
        with cdn.fetch(Request('https://other.bilivideo.com/test'),4,None) as other:
            self.assertFalse(other.reused)

    def test_abort_discards_socket(self):
        with cdn.fetch(self.request,4,None) as first:
            first.read(1)
        self.create.return_value.close.assert_called_once()
        self.assertEqual(cdn._idle,[])

    def test_stale_socket_retries_once(self):
        with cdn.fetch(self.request,4,None) as first:
            first.read()
        self.create.return_value.request.side_effect = BrokenPipeError()
        fallback = Mock()
        cdn.fetch(self.request,8,fallback)
        fallback.assert_called_once_with(self.request,timeout=8)
