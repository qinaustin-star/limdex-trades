"""Collect JavaScript, the required WebView2 loaders and the matching interop DLL."""
import struct

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("webview", subdir="js")
# pywebview 6.2.1 resolves all three runtime loader directories during its
# Windows import. Omitting a directory aborts startup.
unused = ".x64.dll" if struct.calcsize("P") == 4 else ".x86.dll"
binaries = [
    (source, target) for source, target in collect_dynamic_libs("webview")
    if not source.lower().endswith(unused)
]
