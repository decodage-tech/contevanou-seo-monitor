"""Run with python3 tests/recovery.py from repo root. All data are synthetic."""
from pathlib import Path
import runpy
import sys
from unittest import TestCase, main
from unittest.mock import patch
sys.path.insert(0,str(Path('ai_sync').resolve()))
from test_release import Memory,row
from transport import customer_rows,as_json
from verify import DOMAINS,SHOP,sha
from build import build
from cloud import Abort
mod=runpy.run_path('scripts/release-bridge.py')
cfg=mod['CONFIG']
env=mod['publish'].__globals__

def fixture(n):
    rows=customer_rows([row(i) for i in range(n)])
    discovery={h:['https://'+SHOP+'/api/ucp/mcp','2026-08-25'] for h in DOMAINS}
    manifest,files,_=build(rows,discovery)
    data={mod['WORKER']:b'// test only',mod['FAQ']:as_json(rows),
          mod['META']:as_json(discovery),mod['MANIFEST']:as_json(manifest)}
    for entry in cfg['sources']:
        data['/'.join(entry[x] for x in ('locale','kind','name'))]=files[entry['url'].removeprefix('https://')]
    return manifest,files,data

class Recover(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current,cls.files,cls.old=fixture(602)
        cls.target,_,cls.data=fixture(600)
    def setUp(self):
        self.cloud=Memory()
        mod['promote'](self.cloud,self.current,self.files,None,True)
        self.prev=as_json(self.current)
        self.cloud.writes.clear()
        self.enterContext(patch.dict(cfg,workerSHA256=sha(self.data[mod['WORKER']])))
        self.enterContext(patch.dict(env,Cloud=lambda:self.cloud,fetch_facts=lambda *_:self.fail('live source used')))
        self.enterContext(patch('release.time.sleep'))
    def test_verified_generation_uses_release_and_saves_previous(self):
        with patch('release.check_http',return_value=True) as hdr:
            mod['publish'](self.data,sha(self.prev))
        hdr.assert_called_once_with(self.target)
        self.assertEqual(self.cloud.read('ai:previous'),self.prev)
        self.assertEqual(self.cloud.read('ai:current'),as_json(self.target))
    def test_edge_failure_reverts(self):
        with patch('release.check_http',side_effect=[False,False,False,True]):
            with self.assertRaises(Abort):
                mod['publish'](self.data,sha(self.prev))
        self.assertEqual(self.cloud.read('ai:current'),self.prev)
    def test_unapproved_or_damaged_data_cannot_write(self):
        for key in [mod['WORKER'],mod['MANIFEST'],'ja/aeo/agents.md',mod['FAQ']]:
            with self.assertRaises((ValueError,Abort,KeyError)):
                mod['publish'](self.data|{key:b'bad'},sha(self.prev))
        with self.assertRaises(Abort):
            mod['publish'](self.data,'f'*64)
        self.assertEqual(self.cloud.writes,[])
if __name__=='__main__':
    main()
