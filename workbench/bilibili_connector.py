"""Read-only Bilibili adapter for public videos and explicitly connected accounts."""
import html,json,re,time,threading,urllib.request,urllib.parse,urllib.error
import base64, hmac, os, secrets, io, unicodedata, zlib
from concurrent.futures import ThreadPoolExecutor, Future
import xml.etree.ElementTree as ET
from email.message import Message
import bilibili_session
_CACHE={};_LOCK=threading.Lock()
class BiliUnavailable(Exception):
 def __init__(self, message, reason='upstream-unavailable', status=502, retry_after=None):
  super().__init__(message)
  self.reason = reason
  self.status = status
  self.retry_after = retry_after

 def response(self):
  body = {'error':str(self),'reason':self.reason}
  if self.retry_after is not None:
   body['retryAfter'] = self.retry_after
  return body


def upstream_error(code, retry_after=None):
 if code in (429,-799,-509):
  delay = int(retry_after) if isinstance(retry_after,str) and re.fullmatch(r'[0-9]{1,5}',retry_after) else 30
  return BiliUnavailable('B 站请求过于频繁，请稍后重试。','rate-limited',429,delay)
 if code in (412,-412,-352,403,-403):
  return BiliUnavailable('B 站拒绝了当前请求，请稍后再试。','upstream-restricted')
 if code in (404,-404,62002,62004,62012):
  return BiliUnavailable('该视频或分集暂不可用。','not-found',404)
 return BiliUnavailable('B 站接口暂不可用，请稍后重试。')

_inflight={}
_first_cids={}

def _request(resource,params,*,fresh=False):
 cacheable = resource not in ('x/web-interface/popular','x/web-interface/newlist')
 key=(resource,urllib.parse.urlencode(params))
 with _LOCK:
  hit=_CACHE.get(key)
  if cacheable and not fresh and hit and time.monotonic()-hit[0]<120:return hit[1]
  flight=(key,fresh)
  pending=_inflight.get(flight)
  if pending is None:_inflight[flight]=Future()
  owner=_inflight[flight]
 if pending is not None:return pending.result()
 try:
  result=_fetch_api(resource,key,cacheable)
  owner.set_result(result)
  return result
 except BaseException as error:
  owner.set_exception(error)
  raise
 finally:
  with _LOCK:_inflight.pop(flight,None)

def _fetch_api(resource,key,cacheable):
 req=urllib.request.Request('https://api.bilibili.com/'+resource+'?'+key[1],headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.bilibili.com/','Accept':'application/json'})
 try:
  with urllib.request.urlopen(req,timeout=6) as response:d=json.loads(response.read(3_000_000))
 except urllib.error.HTTPError as exc:
  raise upstream_error(exc.code,exc.headers.get('Retry-After') if exc.headers else None) from exc
 except (OSError,ValueError) as exc:
  raise BiliUnavailable('B 站接口连接失败，请稍后重试。') from exc
 if not isinstance(d,dict):
  raise BiliUnavailable('B 站接口返回格式异常，请稍后重试。')
 if d.get('code')!=0:
  raise upstream_error(d.get('code'))
 if cacheable:
  with _LOCK:_CACHE[key]=(time.monotonic(),d['data'])
 return d['data']
def cover_url(value):
 if not isinstance(value, str):
  return ''
 url = urllib.parse.urlsplit('https:'+value if value.startswith('//') else value)
 if url.scheme in ('http','https') and re.fullmatch(r'i[0-9]+\.hdslb\.com',url.netloc):
  return url._replace(scheme='https',fragment='').geturl()
 return ''

def normalize(v):
 bvid=v.get('bvid','')
 if not re.fullmatch(r'BV[A-Za-z0-9]{10}',bvid):return None
 # Trust only upstream single-part records, never a CID from the client.
 cid=v.get('cid')
 if v.get('videos')==1 and type(cid) is int and cid>0:
  with _LOCK:
   if len(_first_cids)>=512:_first_cids.pop(next(iter(_first_cids)))
   _first_cids[bvid]=(time.monotonic(),cid)
 owner=v.get('owner') or {}
 return {'id':bvid,'cover':cover_url(v.get('pic')),'title':html.unescape(re.sub('<[^>]*>','',v.get('title',''))),'author':owner.get('name') or v.get('author',''),'creatorId':str(owner.get('mid') or v.get('mid') or ''),'description':v.get('desc') or v.get('description',''),'duration':v.get('duration',0),'topic':v.get('tname') or v.get('typename',''),'mode':'official','url':'https://www.bilibili.com/video/'+bvid,'parts':[{'page':p.get('page',1),'title':p.get('part',''),'cid':p.get('cid'),'cover':cover_url(p.get('first_frame'))} for p in v.get('pages',[])],'rights':{'mirror':False,'rate':False,'subtitle':False,'offline':False},'source':'Bilibili 游客接口（非开放平台稳定契约）','cid':v.get('cid')}
CATEGORY_START = 5
CATEGORY_LAST = 12


def popular_page(page):
 return _request('x/web-interface/popular', {'pn':page,'ps':50})


def popular_items(pages, topic=None):
 items = {}
 for page in pages:
  for raw in page.get('list', []):
   video = normalize(raw)
   if video and (topic is None or (video['topic'] or '其他') == topic):
    items.setdefault(video['id'], video)
 return list(items.values())


def home_feed():
 first = popular_page(1)
 with ThreadPoolExecutor(max_workers=3) as pool:
  jobs = [pool.submit(popular_page, page) for page in range(2, CATEGORY_START)]
  pages = [first]
  next_page = 2
  for job in jobs:
   try:
    pages.append(job.result())
    next_page += 1
   except BiliUnavailable:
    break
 return {'items':popular_items([first]), 'categoryItems':popular_items(pages), 'categoryPage':next_page}


def category_feed(query):
 topic = query.get('topic', [''])[0].strip()
 page_text = query.get('page', [''])[0]
 if not topic or len(topic)>80 or not re.fullmatch(r'[1-9][0-9]?',page_text):
  raise ValueError('无效分类或页码')
 page = int(page_text)
 if page > CATEGORY_LAST:
  raise ValueError('无效页码')
 end = min(page+2, CATEGORY_LAST+1)
 with ThreadPoolExecutor(max_workers=2) as pool:
  pages = list(pool.map(popular_page,range(page,end)))
 return {'items':popular_items(pages,topic), 'nextPage':None if end>CATEGORY_LAST or pages[-1].get('no_more') else end}


SHORT_DURATION = 180
SHORT_REGIONS = (160, 211, 4)


def portrait_short(video):
 dimension = video.get('dimension') or {}
 width, height = dimension.get('width'), dimension.get('height')
 duration = video.get('duration')
 return (isinstance(width,int) and isinstance(height,int) and 0 < width < height
         and not dimension.get('rotate') and isinstance(duration,int) and 0 < duration <= SHORT_DURATION
         and video.get('videos',1)==1)


def shorts_feed(query):
 page_text = query.get('page',['1'])[0]
 if not re.fullmatch(r'[1-9][0-9]?',page_text) or int(page_text)>20:
  raise ValueError('无效页码')
 page = int(page_text)
 def partition(rid):
  return _request('x/web-interface/newlist',{'rid':rid,'pn':page,'ps':30}).get('archives') or []
 with ThreadPoolExecutor(max_workers=len(SHORT_REGIONS)) as pool:
  jobs = [pool.submit(partition,rid) for rid in SHORT_REGIONS]
  regions = []
  for job in jobs:
   try:
    regions.append(job.result())
   except BiliUnavailable:
    continue
 if not regions:
  raise BiliUnavailable('暂时无法读取短视频。')
 candidates = sorted((v for region in regions for v in region if portrait_short(v)),
                     key=lambda v:v.get('pubdate') or 0,reverse=True)
 return {'items':popular_items([{'list':candidates}]),
         'nextPage':page+1 if page<20 and any(len(region)==30 for region in regions) else None}


def region_feed(query):
 rid = query.get('id',[''])[0]
 page = query.get('page',['1'])[0]
 if not re.fullmatch(r'[1-9][0-9]{0,3}',rid) or not re.fullmatch(r'[1-9][0-9]{0,3}',page):
  raise ValueError('无效分区或页码')
 data = _request('x/web-interface/newlist',{'rid':int(rid),'pn':int(page),'ps':10})
 archives = data.get('archives') or []
 return {'items':popular_items([{'list':archives}]),'nextPage':int(page)+1 if len(archives)==10 and int(page)<9999 else None}


def bvid_from_aid(aid):
 alphabet = 'FcwAPNKTMug3GV5Lj7EJnHpWsx4tb8haYeviqBz6rkCy12mUSDQX9RdoZf'
 value = ((1 << 51) | aid) ^ 23442827791579
 encoded = list('BV1000000000')
 for index in range(11,2,-1):
  value, digit = divmod(value,58)
  encoded[index] = alphabet[digit]
 encoded[3], encoded[9] = encoded[9], encoded[3]
 encoded[4], encoded[7] = encoded[7], encoded[4]
 return ''.join(encoded)


def video_number(query):
 url = urllib.parse.urlsplit(query)
 if url.scheme in ('https','http') and url.hostname in ('www.bilibili.com','bilibili.com') and url.path.startswith('/video/'):
  query = url.path.strip('/').split('/')[-1]
 if re.fullmatch(r'(?i:BV)[A-Za-z0-9]{10}',query):
  return 'BV'+query[2:]
 if re.fullmatch(r'(?i:av)[1-9][0-9]{0,15}',query) and int(query[2:]) < 1 << 51:
  return bvid_from_aid(int(query[2:]))
 return None


def search_video_id(ident):
 try:
  item = normalize(_request('x/web-interface/view',{'bvid':ident}))
  if item:
   return item
 except BiliUnavailable:
  pass
 parts = _request('x/player/pagelist',{'bvid':ident})
 if not parts:
  raise ValueError('没有找到该视频')
 first = parts[0]
 return normalize({'bvid':ident,'title':first.get('part') or ident,
                   'duration':first.get('duration',0),'cid':first.get('cid'),'pages':parts})


def search_feed(raw_query):
 q = unicodedata.normalize('NFKC',raw_query.strip())
 if not q or len(q)>256:
  raise ValueError('请输入关键词')
 ident = video_number(q)
 if ident:
  return {'kind':'id','items':[search_video_id(ident)],'creators':[]}

 response = _request('x/web-interface/search/all/v2',{'keyword':q.lstrip('@').strip()[:80]})
 if not isinstance(response,dict) or not isinstance(response.get('result'),list):
  raise BiliUnavailable('B 站搜索暂不可用，请稍后重试。')
 groups = {entry.get('result_type'):entry.get('data') or [] for entry in response['result']}
 videos = [v for v in groups.get('video',[]) if v.get('bvid')]
 items = popular_items([{'list':videos}])
 creators = []
 for user in groups.get('bili_user',[])[:6]:
  uid = user.get('mid')
  name = user.get('uname')
  if not isinstance(uid,int) or not name:
   continue
  matches = [v for v in videos if str(v.get('mid'))==str(uid)]
  name = html.unescape(re.sub('<[^>]*>','',name))
  picks = [{**v,'author':name} for v in user.get('res') or []]
  creators.append({'id':str(uid),'name':name,
                   'avatar':cover_url(user.get('upic')),'items':popular_items([{'list':picks+matches}])[:12]})

 term = q.lstrip('@').casefold()
 exact = next((u for u in creators if u['name'].casefold()==term),None)
 suffix = next((u for u in creators if len(term)>=3 and u['name'].casefold().endswith(term)),None)
 preferred = exact or suffix or (creators[0] if q.startswith('@') and creators else None)
 return {'kind':'creator' if preferred else 'keyword','items':items[:20],
         'creators':creators,'preferredCreator':preferred['id'] if preferred else None}


def route(path,query):
 if path=='/api/bilibili/capabilities':return {'provider':'guest-readonly','accountConnected':False,'discovery':True,'search':True,'detail':True,'playback':'public-dash-mp4-with-embed-fallback','nativeControls':False,'offline':False,'reason':'官方嵌入的跨域媒体控制未获可用协议；本地样片可验证焦点、镜像、倍速、字幕和离线。'}
 if path=='/api/bilibili/play':return playback(query)
 if path=='/api/bilibili/captions':return {'captionCues':caption_cues(part_params(query))}
 if path=='/api/bilibili/danmaku':return danmaku(query)
 if path=='/api/bilibili/parts':
  ident=video_id(query)
  return {'parts':[{'page':p.get('page'), 'cid':p.get('cid'), 'title':p.get('part', ''), 'cover':cover_url(p.get('first_frame'))} for p in _request('x/player/pagelist',{'bvid':ident})]}
 if path=='/api/bilibili/home':
  if query.get('first') == ['1']:
   page = popular_page(1)
   return {'items':popular_items([page]), 'categoryPage':None if page.get('no_more') else 2}
  return home_feed()
 if path=='/api/bilibili/category':return category_feed(query)
 if path=='/api/bilibili/region':return region_feed(query)
 if path=='/api/bilibili/shorts':return shorts_feed(query)
 if path=='/api/bilibili/related':
  ident=video_id(query)
  vs=[v for v in _request('x/web-interface/archive/related',{'bvid':ident}) if v.get('bvid')!=ident][:20]
 elif path=='/api/bilibili/search':return search_feed(query.get('q',[''])[0])
 elif path=='/api/bilibili/video':
  ident=query.get('id',[''])[0]
  if not re.fullmatch(r'BV[A-Za-z0-9]{10}',ident):raise ValueError('无效 BV 号')
  return {'item':normalize(_request('x/web-interface/view',{'bvid':ident})),'mode':'live'}
 else:raise ValueError('未知 Bilibili 接口')
 return {'items':[n for n in map(normalize,vs) if n],'mode':'live','personalized':False,'source':'Bilibili 公开内容 · 游客读取'}

# Only video URLs returned by Bilibili for the requested public video are eligible.
_media = {}
_prefix = {}
_prefix_locks = tuple(threading.Lock() for _ in range(16))
_media_lock = threading.Lock()
_SIGNING_KEY = os.environ.get('GLASSTUBE_PLAYBACK_SECRET', '').encode()


def _playback_token(namespace, payload):
 encoded = base64.urlsafe_b64encode(zlib.compress(payload)).decode().rstrip('=')
 expires = int(time.time())+1800
 if namespace=='init':
  expires=(int(time.time())//300+2)*300
 body = f'{expires}.{encoded}'
 signature = hmac.digest(_SIGNING_KEY, (namespace+':'+body).encode(), 'sha256').hex()
 return body+'.'+signature


def _playback_payload(namespace, token):
 if not _SIGNING_KEY or len(token)>16384:
  return None
 try:
  body, signature = token.rsplit('.',1)
  expected = hmac.digest(_SIGNING_KEY,(namespace+':'+body).encode(),'sha256').hex()
  if not hmac.compare_digest(signature, expected):
   return None
  expires, encoded = body.split('.',1)
  if int(expires)<=time.time():
   return None
  return zlib.decompress(base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4)))
 except (ValueError, zlib.error):
  return None



def video_id(query):
 ident = query.get('id', [''])[0]
 if not re.fullmatch(r'BV[A-Za-z0-9]{10}', ident):
  raise ValueError('无效 BV 号')
 return ident


def approved_url(url, subtitle=False):
 try:
  parsed = urllib.parse.urlsplit(url)
  host = parsed.hostname or ''
  allowed = (host == 'aisubtitle.hdslb.com' if subtitle else
             host == 'upos-hz-mirrorakam.akamaized.net' or host.endswith(('.bilivideo.com', '.bilivideo.cn')))
  return parsed.scheme == 'https' and parsed.port in (None, 443) and not parsed.username and allowed
 except (TypeError, ValueError):
  return False


def media_url(url, prefix_end=-1):
 if not approved_url(url):
  raise BiliUnavailable('此视频的媒体地址暂不受支持。')
 if _SIGNING_KEY:
  return '/api/bilibili/media?token='+_playback_token('media',json.dumps([url,prefix_end],separators=(',',':')).encode())
 token = secrets.token_urlsafe(24)
 with _media_lock:
  now = time.monotonic()
  for old in [key for key, (expiry, _, _) in _media.items() if expiry < now]:
   del _media[old]
  if len(_media) >= 100:
   _media.pop(next(iter(_media)))
  _media[token] = (now + 1800, url, prefix_end)
 return '/api/bilibili/media?token=' + token


_mpd = {}


DEFAULT_VIDEO_QUALITY = 32  # Bilibili 480p


def dash_manifest(info):
 from xml.etree.ElementTree import Element, SubElement, tostring
 dash = info.get('dash') or {}
 duration = float(dash.get('duration') or 0)
 if not 0 < duration < 86400 or info.get('is_preview') or info.get('is_drm'):
  return None
 mpd = Element('MPD', xmlns='urn:mpeg:dash:schema:mpd:2011', type='static',
               profiles='urn:mpeg:dash:profile:isoff-on-demand:2011',
               mediaPresentationDuration=f'PT{duration}S', minBufferTime='PT0.5S')
 period = SubElement(mpd, 'Period', start='PT0S')
 for kind, codec in [('video','avc1.'), ('audio','mp4a.')]:
  tracks = {}
  for track in dash.get(kind) or []:
   url = track.get('baseUrl') or track.get('base_url')
   code = str(track.get('codecs',''))
   if not isinstance(url,str) or not approved_url(url) or not code.startswith(codec):
    continue
   segment = track.get('SegmentBase') or {}
   init, index = segment.get('Initialization',''), segment.get('indexRange','')
   if not all(isinstance(x,str) and re.fullmatch(r'[0-9]{1,12}-[0-9]{1,12}',x) for x in (init,index)):
    continue
   bw = int(track.get('bandwidth') or 128000)
   quality = track.get('id')
   if kind == 'video' and (not isinstance(quality, int) or not 0 < quality <= DEFAULT_VIDEO_QUALITY):
    continue
   if bw > 0:
    tracks.setdefault((quality if kind == 'video' else 0, bw), (url,code,init,index))
  if not tracks:
   return None
  adaptation = SubElement(period,'AdaptationSet',contentType=kind,mimeType=kind+'/mp4')
  # Only offer a lower startup rung if it actually saves bandwidth.
  top = min(tracks, key=lambda key: (-key[0], key[1]))
  lower = [key for key in tracks if key[0] == 16 and key[1] < top[1]]
  ladder = [min(lower), top] if lower else [top]
  for quality, bw in ladder:
   url,code,init,index=tracks[quality,bw]
   rep=SubElement(adaptation,'Representation',id=kind+str(quality),codecs=code,bandwidth=str(bw))
   prefix_end=max(int(init.split('-')[1]),int(index.split('-')[1]))
   SubElement(rep,'BaseURL').text=media_url(url,prefix_end)
   base=SubElement(rep,'SegmentBase',indexRange=index)
   start,end=map(int,init.split('-'))
   if _SIGNING_KEY and start==0 and end<=prefix_end<16384:
    payload=json.dumps([url,prefix_end,init],separators=(',',':')).encode()
    SubElement(base,'Initialization',sourceURL='/api/bilibili/init?token='+_playback_token('init',payload))
   else:
    SubElement(base,'Initialization',range=init)
 payload = tostring(mpd, encoding='utf-8')
 if _SIGNING_KEY:
  return '/api/bilibili/manifest?token='+_playback_token('manifest',payload)
 token = secrets.token_urlsafe(24)
 with _media_lock:
  now = time.monotonic()
  for key in [key for key,(expires,_) in _mpd.items() if expires < now]:
   del _mpd[key]
  if len(_mpd) >= 50:
   _mpd.pop(next(iter(_mpd)))
  _mpd[token] = (now + 1800, payload)
 return '/api/bilibili/manifest?token=' + token


def manifest_payload(token):
 if _SIGNING_KEY:
  return _playback_payload('manifest', token)
 with _media_lock:
  entry = _mpd.get(token)
 return entry[1] if entry and entry[0]>=time.monotonic() else None


def serve_manifest(handler, query):
 payload = manifest_payload(query.get('token',[''])[0])
 if not payload:
  return handler.send({'error':'播放地址已过期。'}, 404)
 handler.send_response(200)
 handler.send_header('Content-Type','application/dash+xml')
 handler.send_header('Content-Length', str(len(payload)))
 handler.end_headers()
 handler.wfile.write(payload)


def part_params(query):
 ident = video_id(query)
 page = query.get('page', ['1'])[0]
 if not re.fullmatch(r'[1-9][0-9]{0,3}', page):
  raise ValueError('无效分集')
 if page=='1' and query.get('refresh')!=['1']:
  with _LOCK:known=_first_cids.get(ident)
  if known and time.monotonic()-known[0]<120:return {'bvid':ident,'cid':known[1]}
 parts = _request('x/player/pagelist', {'bvid': ident})
 part = next((p for p in parts if str(p.get('page')) == page), None)
 if not part or not isinstance(part.get('cid'), int):
  raise BiliUnavailable('该视频或分集暂不可用。','not-found',404)
 return {'bvid': ident, 'cid': part['cid']}

def danmaku(query):
 params = part_params(query)
 try:
  at = float(query.get('at', ['0'])[0])
 except (TypeError, ValueError):
  raise ValueError('无效播放时间') from None
 if not 0 <= at <= 1_000_000:
  raise ValueError('无效播放时间')
 cid = params['cid']
 req = urllib.request.Request(f'https://comment.bilibili.com/{cid}.xml',
   headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.bilibili.com/'})
 try:
  limit = 2_000_000
  with urllib.request.urlopen(req, timeout=5) as response:
   payload = response.read(limit+1)
   encoding = response.headers.get('Content-Encoding','identity').lower()
  if len(payload)>limit:
   raise ValueError('弹幕文档过大')
  if encoding == 'deflate':
   try:
    payload = zlib.decompressobj().decompress(payload,limit+1)
   except zlib.error:
    payload = zlib.decompressobj(-zlib.MAX_WBITS).decompress(payload,limit+1)
  elif encoding == 'gzip':
   payload = zlib.decompressobj(16+zlib.MAX_WBITS).decompress(payload,limit+1)
  elif encoding != 'identity':
   raise ValueError('未知弹幕压缩格式')
  if len(payload)>limit or b'<!' in payload:
   raise ValueError('无效弹幕文档')
  root = ET.fromstring(payload)
  if root.tag != 'i':
   raise ValueError('无效弹幕文档')
 except (OSError, ET.ParseError, ValueError, zlib.error) as exc:
  raise BiliUnavailable('此分集的公开弹幕暂时无法读取。') from exc
 items = []
 full = query.get('all') == ['1']
 for entry in root.findall('d'):
  try:
   timestamp, mode, size, color, *_ = entry.get('p', '').split(',')
   timestamp, mode, size, color = float(timestamp), int(mode), int(size), int(color)
  except ValueError:
   continue
  content = (entry.text or '').strip()
  if content and 0 <= timestamp <= 1_000_000 and (full or abs(timestamp-at)<=30):
   if full and mode not in (1, 2, 3, 4, 5, 6):
    continue
   items.append({'at':timestamp, 'text':content[:160], 'mode':mode,
                 'size':max(12, min(36, size)), 'color':color & 0xffffff})
 if not full:
  items = sorted(items, key=lambda item:abs(item['at']-at))[:12]
 return {'items':sorted(items,key=lambda item:item['at'])[:10000]}


def playback(query):
 params = part_params(query)
 refresh = query.get('refresh') == ['1']
 def source_request(options):
  return _request('x/player/playurl',{**params,**options},**({'fresh':True} if refresh else {}))
 manifest = None
 if query.get('format') != ['mp4']:
  try:
   manifest = dash_manifest(source_request({'qn':DEFAULT_VIDEO_QUALITY,'fnval':16}))
  except BiliUnavailable as error:
   if error.reason in ('not-found','upstream-restricted','rate-limited'):
    raise
  except (ValueError, TypeError):
   pass
 if manifest:
  source = {'manifest':manifest}
 else:
  info = source_request({'qn':DEFAULT_VIDEO_QUALITY,'fnval':1,'platform':'html5'})
  videos = info.get('durl') or []
  if info.get('is_preview') or info.get('is_drm') or len(videos) != 1 or 'mp4' not in str(info.get('format', '')).lower():
   raise BiliUnavailable('此视频暂无可直接播放的公开媒体。','no-stream')
  if int(info.get('quality') or DEFAULT_VIDEO_QUALITY) > DEFAULT_VIDEO_QUALITY:
   raise BiliUnavailable('此视频暂无 480p 或更低画质的公开媒体。','no-stream')
  source = {'src':media_url(videos[0].get('url','')), 'quality':info.get('quality')}
 return {**source, 'offline': False}


def caption_cues(params):
 captions = []
 try:
  meta = _request('x/player/v2', params)
  subtitles = (meta.get('subtitle') or {}).get('subtitles', [])
  for item in subtitles:
   subtitle = item.get('subtitle_url', '')
   if subtitle.startswith('//'):
    subtitle = 'https:' + subtitle
   if not approved_url(subtitle, True):
    continue
   with bilibili_session._opener.open(urllib.request.Request(
      subtitle, headers={'Referer': 'https://www.bilibili.com/'}), timeout=4) as response:
    body = json.loads(response.read(1_500_000)).get('body', [])
   captions = [{'from': c['from'], 'to': c['to'], 'text': str(c['content'])[:500]} for c in body[:3000]]
   if captions:
    break
 except (BiliUnavailable, ValueError, OSError, KeyError, TypeError):
  pass
 return captions


def _media_target(token):
 if _SIGNING_KEY:
  payload=_playback_payload('media',token)
  if not payload:return '',-1
  # Old signed tokens remain playable until they expire.
  if payload.startswith(b'https://'):return payload.decode(),-1
  try:
   url,end=json.loads(payload)
   if isinstance(url,str) and type(end) is int:return url,end
  except (ValueError,TypeError):pass
  return '',-1
 with _media_lock:entry=_media.get(token)
 return entry[1:] if entry and entry[0]>=time.monotonic() else ('',-1)


def fetch_media(request, timeout):
 import cdn_transport
 return cdn_transport.fetch(request, timeout, bilibili_session._opener.open)


def _prefix_response(token,url,end,headers,byte_range):
 match=re.fullmatch(r'bytes=(\d+)-(\d+)',byte_range or '')
 if not match or not 0<=end<16384:return None
 lo,hi=map(int,match.groups())
 if not 0<=lo<=hi<=end:return None
 started=time.perf_counter()
 # The caller has already validated the token and exact upstream URL.
 cache_key=(url,end)
 with _prefix_locks[hash(cache_key)%len(_prefix_locks)]:
  with _media_lock:
   entry=_prefix.get(cache_key)
   hit=bool(entry and entry[0]>time.monotonic())
  if not hit:
   try:
    req=urllib.request.Request(url,headers={**headers,'Range':f'bytes=0-{end}'})
    with fetch_media(req,timeout=4) as upstream:
     content=re.fullmatch(r'bytes 0-(\d+)/(\d+)',upstream.headers.get('Content-Range',''))
     mime=upstream.headers.get_content_type()
     if upstream.status!=206 or not content or int(content[1])!=end or not _media_type(mime):return None
     payload=upstream.read(end+1)
     if len(payload)!=end+1:return None
     entry=(time.monotonic()+60,payload,content[2],mime)
    with _media_lock:
     if len(_prefix)>=100 and cache_key not in _prefix:_prefix.pop(next(iter(_prefix)))
     _prefix[cache_key]=entry
   except OSError:return None
 _,payload,total,mime=entry
 response=io.BytesIO(payload[lo:hi+1])
 response.headers=Message()
 response.headers['Content-Type']=mime
 response.headers['Content-Range']=f'bytes {lo}-{hi}/{total}'
 response.headers['Content-Length']=str(hi-lo+1)
 response.headers['Accept-Ranges']='bytes'
 response.headers['Server-Timing']=f'{"prefix_cache" if hit else "prefix_fetch"};dur={(time.perf_counter()-started)*1000:.1f}'
 response.status=206
 return response


def open_initialization(token):
 payload=_playback_payload('init',token)
 if payload is None:return None
 try:
  url,prefix_end,byte_range=json.loads(payload)
  if not approved_url(url) or not isinstance(prefix_end,int) or not re.fullmatch(r'0-[0-9]{1,5}',byte_range):
   return None
  headers={'Referer':'https://www.bilibili.com/', 'User-Agent':'Mozilla/5.0'}
  cached=_prefix_response(token,url,prefix_end,headers,'bytes='+byte_range)
  if cached:return cached
  end=int(byte_range.split('-')[1])
  if not 0<=end<=prefix_end<16384:return None
  try:
   req=urllib.request.Request(url,headers={**headers,'Range':'bytes='+byte_range})
   with fetch_media(req,timeout=5) as upstream:
    if upstream.status!=206 or not re.fullmatch(r'bytes '+byte_range+r'/\d+',upstream.headers.get('Content-Range','')):return None
    mime=upstream.headers.get_content_type()
    if not _media_type(mime):return None
    payload=upstream.read(end+1)
    if len(payload)!=end+1:return None
   response=io.BytesIO(payload)
   response.headers=Message()
   response.headers['Content-Type']=mime
   response.headers['Server-Timing']='init_exact_range'
   return response
  except OSError:return None
 except (ValueError,TypeError):
  return None


def _media_type(mime):
 return mime in ('video/mp4','audio/mp4','application/octet-stream')


def open_media(token, byte_range):
 url,end=_media_target(token)
 if not approved_url(url):
  return None, '播放地址已过期，请重新打开视频。', 404
 headers = {'Referer':'https://www.bilibili.com/', 'User-Agent':'Mozilla/5.0'}
 if byte_range:
  if not re.fullmatch(r'bytes=(?:\d{1,12}-\d{0,12}|-\d{1,12})', byte_range):
   return None, '无效的播放范围。', 416
  headers['Range'] = byte_range
  prefix=_prefix_response(token,url,end,headers,byte_range)
  if prefix:return prefix,None,206
 started=time.perf_counter()
 try:
  response = fetch_media(urllib.request.Request(url, headers=headers), timeout=8)
 except OSError:
  return None, '媒体暂时不可用。', 502
 if response.status not in (200,206) or not _media_type(response.headers.get_content_type()):
  response.close()
  return None, '此媒体格式暂不支持。', 502
 response.headers['Server-Timing']=f'cdn_reused;dur={int(getattr(response, "reused", False))}, cdn_headers;dur={(time.perf_counter()-started)*1000:.1f}'
 return response, None, response.status


def media_chunks(response):
 read=getattr(response,'read1',response.read)
 try:
  while chunk:=read(32768):yield chunk
 finally:
  response.close()


def serve_media(handler, query):
 response, error, status = open_media(query.get('token',[''])[0], handler.headers.get('Range'))
 if error:
  return handler.send({'error':error},status)
 with response:
  handler.send_response(response.status)
  handler.send_header('Content-Type', response.headers.get_content_type())
  handler.send_header('X-Content-Type-Options', 'nosniff')
  for key in ('Content-Length', 'Content-Range', 'Accept-Ranges','Server-Timing'):
   if response.headers.get(key):
    handler.send_header(key, response.headers[key])
  handler.end_headers()
  try:
   for chunk in media_chunks(response):handler.wfile.write(chunk)
  except (OSError, ConnectionError):
   pass


def account_route(path, query, cookie):
 _, session = bilibili_session.get_session(cookie)
 kind = path.rsplit('/', 1)[-1]
 if kind == 'status':
  return {'state': 'connected' if (session or {}).get('credentials') else 'disconnected'}
 if kind == 'poll':
  return bilibili_session.poll(session)
 if kind not in ('history', 'folders', 'favorites'):
  raise ValueError('未知账号接口')
 data = bilibili_session.personal(kind, query.get('folder', [''])[0], session)
 if kind == 'folders':
  return {'folders': [{'id': str(v['id']), 'title': str(v['title'])} for v in (data.get('list') or [])[:20]]}
 items = []
 for row in data.get('list' if kind == 'history' else 'medias') or []:
  source = dict(row)
  if kind == 'history':
   source['bvid'] = (row.get('history') or {}).get('bvid', '')
  item = normalize(source)
  if item:
   items.append(item)
 return {'items': items}
