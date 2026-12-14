"""Build the desktop folder layout: keep _internal beside UnifiedApp.exe.

Keeping dependencies extracted avoids one-file unpacking on every launch.
This stages a build only; user data is never bundled or copied.
"""
from pathlib import Path
import subprocess
import sys

root=Path(__file__).resolve().parents[1]
(root/'build').mkdir(exist_ok=True)
args=[sys.executable,'-m','PyInstaller','--onedir','--windowed','--noconfirm','--clean',
      '--paths',str(root/'tools/frozen'),'--additional-hooks-dir',str(root/'tools/build_hooks'),
      '--name','UnifiedApp','--distpath','build/startup-dist','--workpath','build/startup-work',
      '--specpath','build','--icon',str(root/'webui/static/ecosystem.ico')]
for resource in ('webui/templates;webui/templates','webui/static;webui/static',
                 'webui/robux_icon.png;webui','webui/projected_icon.png;webui'):
    source,destination=resource.split(';')
    args.extend(['--add-data',str(root/source)+';'+destination])
for module in ('torch','torchvision','cv2','onnxruntime','pandas','scipy','transformers',
               'imageio','imageio_ffmpeg','duckdb','openpyxl','matplotlib'):
    args.extend(['--exclude-module',module])
args.append('main.py')
with (root/'build'/'startup-build.log').open('w',encoding='utf-8') as log:
    result=subprocess.run(args,cwd=root,stdout=log,stderr=subprocess.STDOUT)
print('Build exit code:',result.returncode)
print((root/'build'/'startup-build.log').read_text(encoding='utf-8')[-2200:])
raise SystemExit(result.returncode)
