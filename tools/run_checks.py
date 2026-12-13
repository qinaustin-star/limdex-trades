"""Run the existing suite in a disposable copy; deny external Python HTTP/TCP."""
from pathlib import Path
import ipaddress
import os
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
if '--worker' in sys.argv:
    import socket
    import unittest
    attempts=[]
    original_connect=socket.socket.connect
    original_connect_ex=socket.socket.connect_ex
    def loopback(address):
        if not isinstance(address,tuple): return True
        try: return ipaddress.ip_address(address[0]).is_loopback
        except ValueError: return address[0]=='localhost'
    def guard(original):
        def call(sock,address,*args,**kwargs):
            if not loopback(address):
                attempts.append('blocked external TCP')
                raise OSError('External network disabled during isolated tests')
            return original(sock,address,*args,**kwargs)
        return call
    socket.socket.connect=guard(original_connect)
    socket.socket.connect_ex=guard(original_connect_ex)
    # curl_cffi uses native networking and bypasses Python's socket layer.
    try:
        import curl_cffi.requests
        def deny_native(*args,**kwargs):
            attempts.append('blocked native HTTP')
            raise OSError('Native HTTP disabled during isolated tests')
        curl_cffi.requests.Session.request=deny_native
        curl_cffi.requests.request=deny_native
    except ImportError: pass
    suite=unittest.defaultTestLoader.discover('tests',top_level_dir='.')
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    print('External network attempts blocked:',len(attempts))
    sys.exit(0 if result.wasSuccessful() and not attempts else 1)

with tempfile.TemporaryDirectory(prefix='trading-tests-') as temp:
    target=Path(temp)/ROOT.name
    shutil.copytree(ROOT,target,ignore=shutil.ignore_patterns('.git','data','dist','build','.venv','__pycache__','*.pyc'))
    env=os.environ.copy()
    env.pop('GH_TOKEN',None);env.pop('GITHUB_TOKEN',None)
    env['PYTHONDONTWRITEBYTECODE']='1'
    process=subprocess.run([sys.executable,str(target/'tools/run_checks.py'),'--worker'],cwd=target,env=env)
    raise SystemExit(process.returncode)
