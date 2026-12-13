"""Run the existing suite in a disposable copy; deny external Python HTTP/TCP."""
from pathlib import Path
import argparse
import ipaddress
import json
import traceback
from collections import Counter
import os
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
parser.add_argument('--pattern',default='test*.py',help='Unittest discovery filename pattern')
parser.add_argument('--name',action='append',default=[],help='Specific unittest name; may repeat')
args=parser.parse_args()
if args.worker:
    sys.path.insert(0,str(ROOT))
    import socket
    import unittest
    attempts=[]
    current_test="discovery"
    def record(kind):
        frames=[]
        for frame in traceback.extract_stack()[:-1]:
            try: rel=Path(frame.filename).resolve().relative_to(ROOT)
            except ValueError: continue
            if rel.as_posix()!='tools/run_checks.py':
                frames.append(f'{rel.as_posix()}:{frame.lineno}:{frame.name}')
        attempts.append(current_test+' | '+kind+' | '+' > '.join(frames[-4:]))
    original_connect=socket.socket.connect
    original_connect_ex=socket.socket.connect_ex
    def loopback(address):
        if not isinstance(address,tuple): return True
        try: return ipaddress.ip_address(address[0]).is_loopback
        except ValueError: return address[0]=='localhost'
    def guard(original):
        def call(sock,address,*args,**kwargs):
            if not loopback(address):
                record('blocked external TCP')
                raise OSError('External network disabled during isolated tests')
            return original(sock,address,*args,**kwargs)
        return call
    socket.socket.connect=guard(original_connect)
    socket.socket.connect_ex=guard(original_connect_ex)
    # curl_cffi uses native networking and bypasses Python's socket layer.
    try:
        import curl_cffi.requests
        def deny_native(*args,**kwargs):
            record('blocked native HTTP')
            raise OSError('Native HTTP disabled during isolated tests')
        curl_cffi.requests.Session.request=deny_native
        curl_cffi.requests.request=deny_native
    except ImportError: pass
    suite=(unittest.defaultTestLoader.loadTestsFromNames(args.name) if args.name else
           unittest.defaultTestLoader.discover('tests',pattern=args.pattern,top_level_dir='.'))
    class OfflineResult(unittest.TextTestResult):
        def startTest(self,test):
            global current_test
            current_test=test.id()
            super().startTest(test)
    result=unittest.TextTestRunner(verbosity=1,resultclass=OfflineResult).run(suite)
    print('External network attempts blocked:',len(attempts))
    if attempts: print('Blocked call sites:',json.dumps(dict(Counter(attempts)),sort_keys=True))
    sys.exit(0 if result.wasSuccessful() and not attempts else 1)

with tempfile.TemporaryDirectory(prefix='trading-tests-') as temp:
    target=Path(temp)/ROOT.name
    shutil.copytree(ROOT,target,ignore=shutil.ignore_patterns('.git','data','dist','build','.venv','__pycache__','*.pyc'))
    env=os.environ.copy()
    env.pop('GH_TOKEN',None);env.pop('GITHUB_TOKEN',None)
    env['PYTHONDONTWRITEBYTECODE']='1'
    env['PYTHONUTF8']='1'
    process=subprocess.run([sys.executable,str(target/'tools/run_checks.py'),'--worker',*sys.argv[1:]],cwd=target,env=env)
    raise SystemExit(process.returncode)
