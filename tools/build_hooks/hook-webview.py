"""Collect only JavaScript and the WebView2 components used by Windows x64."""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

datas = collect_data_files("webview", subdir="js")
binaries = [
    (source, target) for source, target in collect_dynamic_libs("webview")
    if not any(unused in source.lower() for unused in ("win-x86", "win-arm64", ".x86.dll"))
]
