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

from webui.server import create_app, set_frost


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


_HT = {"left": 10, "right": 11, "top": 12, "topleft": 13, "topright": 14,
       "bottom": 15, "bottomleft": 16, "bottomright": 17}
_WM_NCLBUTTONDOWN = 0xA1
_HTCAPTION = 2


def _hwnd(window):
    handle = window.native.Handle
    return int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)


def _wait_for_native(window):
    for _ in range(50):
        if getattr(window, "native", None) is not None:
            return True
        time.sleep(0.1)
    return False


def _round_corners(window, radius=12):
    """SetWindowRgn so the frameless window has rounded edges (cleared when maximized)."""
    try:
        import ctypes
        form = window.native
        if form.WindowState.ToString() == "Maximized":
            ctypes.windll.user32.SetWindowRgn(_hwnd(window), None, True)
            return
        size = form.ClientSize
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, size.Width + 1, size.Height + 1,
                                                     radius * 2, radius * 2)
        ctypes.windll.user32.SetWindowRgn(_hwnd(window), rgn, True)
    except Exception:
        pass


def _native_loop(window, hit):
    """Hand off to Windows' own move/resize loop - smooth, unlike a JS drag."""
    def run():
        try:
            import ctypes
            ctypes.windll.user32.ReleaseCapture()
            ctypes.windll.user32.SendMessageW(_hwnd(window), _WM_NCLBUTTONDOWN, hit, 0)
        except Exception:
            import traceback
            traceback.print_exc()
    threading.Thread(target=run, daemon=True).start()


class WindowApi:
    """Bridge for the custom title bar (the window is frameless)."""

    def __init__(self):
        self._window = None
        self._maximized = False

    def minimize(self):
        self._window.minimize()

    def toggle_maximize(self):
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True
        time.sleep(0.3)
        _round_corners(self._window)
        return self._maximized

    def close(self):
        self._window.destroy()

    def drag(self):
        _native_loop(self._window, _HTCAPTION)

    def resize(self, edge):
        _native_loop(self._window, _HT.get(edge, 15))


def _capture_frost(window):
    """One screen grab of the region this window sits on, downscaled to a PNG."""
    from System.Drawing import Bitmap, Graphics, Imaging, Size
    from System.Drawing.Drawing2D import InterpolationMode
    from System.IO import MemoryStream
    form = window.native
    r = form.RectangleToScreen(form.ClientRectangle)
    if r.Width <= 0 or r.Height <= 0:
        return None
    src = Bitmap(r.Width, r.Height)
    g = Graphics.FromImage(src)
    g.CopyFromScreen(r.Left, r.Top, 0, 0, Size(r.Width, r.Height))
    g.Dispose()
    small = Bitmap(max(r.Width // 6, 1), max(r.Height // 6, 1))
    g2 = Graphics.FromImage(small)
    g2.InterpolationMode = InterpolationMode.HighQualityBilinear
    g2.DrawImage(src, 0, 0, small.Width, small.Height)
    g2.Dispose()
    src.Dispose()
    buf = MemoryStream()
    small.Save(buf, Imaging.ImageFormat.Png)
    small.Dispose()
    data = bytes(buf.ToArray())
    buf.Dispose()
    return data


def _frost_worker(window, interval=0.7):
    """Win10 has no blur that can coexist with mouse input (a layered colour-key
    window is click-through exactly where it is see-through), so the frosted
    backdrop is a live capture of whatever sits behind this window, painted
    blurred by the page. WDA_EXCLUDEFROMCAPTURE keeps the capture desktop-only."""
    try:
        if not _wait_for_native(window):
            return
        import ctypes
        ctypes.windll.user32.SetWindowDisplayAffinity(_hwnd(window), 0x11)
        while True:
            try:
                png = _capture_frost(window)
                if png:
                    set_frost(png)
            except Exception:
                pass
            time.sleep(interval)
    except Exception:
        import traceback
        traceback.print_exc()  # glass is cosmetic; a plain window beats a crash


def main():
    _redirect_output_to_log()
    logging.getLogger('werkzeug').setLevel(logging.ERROR)  # silence /api poll spam
    from core import config as core_config
    cfg = core_config.ensure_ready()
    appcfg = cfg.get("app", {})
    theme = appcfg.get("theme")
    glass = bool(appcfg.get("glass")) or theme == "glass"  # legacy theme=glass still frosts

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
        api = WindowApi()
        window = webview.create_window("Unified App", f"http://127.0.0.1:{port}",
                                       width=1280, height=860, resizable=True,
                                       frameless=True, easy_drag=False, min_size=(960, 600),
                                       background_color=("#f5f5f7" if theme == "light" else "#1a1a1c"),
                                       js_api=api)
        api._window = window
        window.events.shown += lambda: _round_corners(window)
        window.events.maximized += lambda: _round_corners(window)
        window.events.restored += lambda: _round_corners(window)
        window.events.resized += lambda: _round_corners(window)
        if glass:
            threading.Thread(target=_frost_worker, args=(window,), daemon=True).start()

        def _boot():
            if not _wait_for_native(window):
                return
            _round_corners(window)

        webview.start(_boot)
    except ImportError:
        print(f"pywebview not available - server running at http://127.0.0.1:{port}")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
