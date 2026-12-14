"""Collect only JavaScript and the WebView2 components used by Windows x64."""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("webview", subdir="js")
# pywebview 6.2.1 resolves all three runtime loader directories during its
# Windows import, including on x64. Omitting a directory aborts startup.
binaries = [
    (source, target) for source, target in collect_dynamic_libs("webview")
    if not source.lower().endswith(".x86.dll")
]
