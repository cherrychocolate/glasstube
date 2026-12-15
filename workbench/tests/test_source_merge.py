from unittest import TestCase
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor,Future
from threading import Event
import bilibili_connector as b

class SourceTests(TestCase):
 def test_first_part(self):
  ident='BV1xx411c7mD'
  with patch.object(b,'_first_cids',{}),patch.object(b,'_request',return_value=[{'page':1,'cid':8}]) as lookup:
   b.normalize(dict(bvid=ident,videos=1,cid=7))
   self.assertEqual(b.part_params({'id':[ident]})['cid'],7)
   lookup.assert_not_called()
   self.assertEqual(b.part_params({'id':[ident],'refresh':['1']})['cid'],8)
 def test_merge(self):
  joined=Event()
  class Pending(Future):
   def result(self):
    joined.set()
    return super().result()
  def fetch(*args):
   self.assertTrue(joined.wait(2))
   return 42
  with patch.object(b,'Future',Pending),patch.object(b,'_fetch_api',side_effect=fetch) as api,ThreadPoolExecutor(2) as pool:
   results=[pool.submit(b._request,'test',{}) for _ in range(2)]
   self.assertEqual([f.result() for f in results],[42,42])
   api.assert_called_once()
   self.assertFalse(b._inflight)
