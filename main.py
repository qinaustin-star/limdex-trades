"""Unified App entry point.

Starts the Flask server on a free port (5000 preferred, scans upward on
conflict), then opens the pywebview window pointing at it.
"""
import logging
import os
import socket
import sys
import threading
import time

from webui.server import create_app


def _redirect_output_to_log():
    """Mirror stdout/stderr into app.log NEXT TO THE APP (exe dir or source root).
    Overwrites every launch ('w') so it always reflects the latest run."""
    try:
        if getattr(sys, "frozen", False):
            base = os.path.dirname(sys.executable)
        else:
            base = os.path.dirname(os.path.abspath(__file__))
        log_path = os.path.join(base, "app.log")
        log_file = open(log_path, "w", buffering=1, encoding="utf-8", errors="replace")
        sys.stdout = log_file
        sys.stderr = log_file
        print(f"=== Run started {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    except Exception:
        pass  # never block startup over logging


def _free_port(start=5000):
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("no free port found")


def _apply_blur_behind(args):
    """DWM acrylic so the desktop shows through frosted (Win10 has no Mica)."""
    window, tint = args
    try:
        import ctypes

        class AccentPolicy(ctypes.Structure):
            _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                        ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]

        class WcaData(ctypes.Structure):
            _fields_ = [("attr", ctypes.c_int), ("buf", ctypes.c_void_p),
                        ("size", ctypes.c_size_t)]

        policy = AccentPolicy(4, 2, tint, 0)  # ACCENT_ENABLE_ACRYLICBLURBEHIND
        p = ctypes.pointer(policy)
        d = WcaData(19, ctypes.cast(p, ctypes.c_void_p), ctypes.sizeof(policy))
        ctypes.windll.user32.SetWindowCompositionAttribute(int(window.native.Handle), ctypes.byref(d))
        from System.Drawing import Color
        window.native.BackColor = Color.Black
    except Exception:
        pass  # glass is cosmetic; a black/normal window beats a crash


def main():
    _redirect_output_to_log()
    logging.getLogger('werkzeug').setLevel(logging.ERROR)  # silence /api poll spam
    from core import config as core_config
    cfg = core_config.ensure_ready()
    glass = cfg.get("app", {}).get("theme") == "glass" or bool(cfg.get("app", {}).get("glass"))
    tint = 0x66FFFFFF if cfg.get("app", {}).get("theme") == "light" else 0x99000000

    port = _free_port(5000)
    app = create_app()
    server = threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=port,
                               debug=False, use_reloader=False, threaded=True),
        daemon=True)
    server.start()
    time.sleep(1)  # give Flask a moment before the window opens

    try:
        import webview
        window = webview.create_window("Unified App", f"http://127.0.0.1:{port}",
                                       width=1280, height=860, resizable=True,
                                       transparent=glass)
        if glass:
            webview.start(_apply_blur_behind, (window, tint))
        else:
            webview.start()
    except ImportError:
        print(f"pywebview not available - server running at http://127.0.0.1:{port}")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
