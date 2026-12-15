import io
from email.message import Message
from unittest import TestCase
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs,urlsplit
from xml.etree import ElementTree as ET
import bilibili_connector as b

HOST='https://media.bilivideo.com/'
def token(url):
 return parse_qs(urlsplit(url).query)['token'][0]

class PlaybackStartupTests(TestCase):
 def test_source_lookup_does_not_wait_for_subtitles(self):
  query={'id':['BV1xx411c7mD'],'format':['mp4']}
  with patch.object(b,'_request',side_effect=[[{'page':1,'cid':42}],{'format':'mp4','durl':[{'url':HOST+'video.mp4'}]}]) as request:
   self.assertIn('src',b.playback(query))
   self.assertEqual([c.args[0] for c in request.call_args_list],['x/player/pagelist','x/player/playurl'])
 def test_explicit_retry_refreshes_play_url_without_reloading_parts(self):
  query={'id':['BV1xx411c7mD'],'format':['mp4'],'refresh':['1']}
  with patch.object(b,'_request',side_effect=[[{'page':1,'cid':42}],{'format':'mp4','durl':[{'url':HOST+'video.mp4'}]}]) as request:
   self.assertIn('src',b.playback(query))
   self.assertEqual([call.kwargs for call in request.call_args_list],[{}, {'fresh':True}])
 def test_signed_manifest_prefers_480p_and_falls_back(self):
  def track(quality,rate,codec):
   return {'id':quality,'bandwidth':rate,'baseUrl':HOST+str(rate),'codecs':codec,
           'SegmentBase':{'Initialization':'0-2','indexRange':'3-7'}}
  low=track(16,100000,'avc1.64001e')
  preferred=track(32,400000,'avc1.64001e')
  high=track(64,800000,'avc1.64001e')
  incompatible=track(32,200000,'hev1.1.6.L93')
  with patch.object(b,'_SIGNING_KEY',b'unit-test-key'):
   for tracks,expected in [([high,low,preferred,incompatible],[100000,400000]),([high,low,incompatible],[100000]),([preferred],[400000]),([preferred,track(16,500000,"avc1.64001e")],[400000])]:
    with self.subTest(expected=expected):
     dash={'duration':10,'video':tracks,'audio':[track(30216,50000,'mp4a.40.2')]}
     root=ET.fromstring(b.manifest_payload(token(b.dash_manifest({'dash':dash}))))
     video=root.find('.//{*}AdaptationSet[@contentType="video"]')
     self.assertEqual([x.get('bandwidth') for x in video.findall('{*}Representation')],list(map(str,expected)))
     url,end=b._media_target(token(video.find('.//{*}BaseURL').text))
     self.assertEqual((url,end),(HOST+str(expected[0]),7))
 def test_init_and_index_share_download_for_signed_and_local_tokens(self):
  for signing in (b'',b'unit-test-key'):
   with self.subTest(signing=bool(signing)),patch.object(b,'_SIGNING_KEY',signing),patch.object(b,'_prefix',{}):
    response=MagicMock();response.status=206;response.headers=Message()
    response.headers['Content-Type']='video/mp4'
    response.headers['Content-Range']='bytes 0-7/27'
    response.read.return_value=b'01234567'
    media=token(b.media_url(HOST+'video.mp4',7))
    with patch.object(b,'fetch_media') as fetch:
     fetch.return_value.__enter__.return_value=response
     first,err,status=b.open_media(media,'bytes=0-2')
     self.assertEqual((err,status,first.read()),(None,206,b'012'))
     index,err,status=b.open_media(media,'bytes=3-7')
     self.assertEqual((err,status,index.read()),(None,206,b'34567'))
     self.assertEqual(index.headers['Content-Range'],'bytes 3-7/27')
     self.assertIn('prefix_cache',index.headers['Server-Timing'])
     self.assertEqual(fetch.call_args.args[0].get_header('Range'),'bytes=0-7')
     fetch.assert_called_once()
 def test_tampered_token_never_opens_upstream(self):
  with patch.object(b,'_SIGNING_KEY',b'unit-test-key'),patch.object(b,'fetch_media') as fetch:
   media=token(b.media_url(HOST+'video.mp4',7))
   self.assertEqual(b.open_media(media+'f','bytes=0-2')[2],404)
   fetch.assert_not_called()
 def test_stream_bytes_and_close(self):
  response=io.BytesIO(b'test')
  self.assertEqual(list(b.media_chunks(response)),[b'test'])
  self.assertTrue(response.closed)
