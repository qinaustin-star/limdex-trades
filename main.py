"""Unified App entry point.

Starts the Flask server on a free port (5000 preferred, scans upward on
conflict), then opens the pywebview window pointing at it.
"""
import ctypes
import logging
import os
import socket
import sys
import threading
import time

from webui.server import create_app


class _Tee:
    """Writes to every stream it is given, ignoring a dead one."""

    def __init__(self, *streams):
        self._streams = streams

    def write(self, data):
        for s in self._streams:
            try:
                s.write(data)
            except Exception:
                pass

    def flush(self):
        for s in self._streams:
            try:
                s.flush()
            except Exception:
                pass


def _redirect_output_to_log():
    """Mirror stdout/stderr into app.log NEXT TO THE APP (exe dir or source root)
    AND the live console. Overwrites every launch ('w') so it always reflects
    the latest run. (A windowed frozen build has no console: file only.)"""
    try:
        if getattr(sys, "frozen", False):
            base = os.path.dirname(sys.executable)
        else:
            base = os.path.dirname(os.path.abspath(__file__))
        log_path = os.path.join(base, "app.log")
        log_file = open(log_path, "w", buffering=1, encoding="utf-8", errors="replace")
        console = [s for s in (sys.stdout, sys.stderr) if s is not None]
        sys.stdout = sys.stderr = _Tee(*console, log_file) if console else log_file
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


_rc_state = {"t": 0.0, "timer": None}


def _round_corners_soon(window):
    """Debounced _round_corners: the resize loop fires this per tick, and
    SetWindowRgn each tick adds stutter - re-apply at most every 250 ms."""
    now = time.monotonic()
    if now - _rc_state["t"] >= 0.25:
        _rc_state["t"] = now
        _round_corners(window)
        return
    t = _rc_state.get("timer")
    if t:
        t.cancel()
    _rc_state["timer"] = threading.Timer(0.25, _round_corners, args=(window,))
    _rc_state["timer"].daemon = True
    _rc_state["timer"].start()


def _round_corners(window, radius=12):
    """SetWindowRgn so the frameless window has rounded edges (cleared when maximized)."""
    try:
        form = window.native
        ncrp = ctypes.c_int(2)  # DWMWA_NCRENDERING_POLICY = DWMNCRP_DISABLED: no 1px DWM line
        ctypes.windll.dwmapi.DwmSetWindowAttribute(_hwnd(window), 2,
                                                   ctypes.byref(ncrp), ctypes.sizeof(ncrp))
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
    """Hand off to Windows' own move/resize loop - smooth, unlike a JS drag.
    Runs on the GUI thread via form.Invoke: the js_api bridge calls us on a
    worker thread, but the mouse capture lives on the GUI thread."""
    def run():
        try:
            ctypes.windll.user32.ReleaseCapture()
            ctypes.windll.user32.SendMessageW(_hwnd(window), _WM_NCLBUTTONDOWN, hit, 0)
        except Exception:
            import traceback
            traceback.print_exc()
    try:
        form = window.native
        from System import Action
        if form.InvokeRequired:
            form.Invoke(Action(run))
        else:
            run()
    except Exception:
        run()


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


def main():
    _redirect_output_to_log()
    logging.getLogger('werkzeug').setLevel(logging.ERROR)  # silence /api poll spam
    from core import config as core_config
    cfg = core_config.ensure_ready()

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
                                       shadow=False, js_api=api)
        api._window = window
        window.events.shown += lambda: _round_corners(window)
        window.events.maximized += lambda: _round_corners(window)
        window.events.restored += lambda: _round_corners(window)
        window.events.resized += lambda: _round_corners_soon(window)

        def _boot():
            if not _wait_for_native(window):
                return
            _round_corners(window)

        # WebView2 occasionally opens on a blank page - the renderer navigated
        # into a failed load or glitched on init, and nothing reaches Python so
        # app.log stays silent. Probe the DOM once the page should be up and
        # re-navigate if nothing rendered.
        def _page_watchdog():
            time.sleep(5)
            ok = False
            if window.events.loaded.wait(8):
                try:
                    ok = window.evaluate_js(
                        "!!(document.body && document.body.children.length)")
                except Exception:
                    pass
            if ok:
                return
            print("window opened on a blank page - reloading")
            try:
                window.load_url(f"http://127.0.0.1:{port}")
            except Exception as e:
                print("blank-page reload failed:", e)

        threading.Thread(target=_page_watchdog, daemon=True).start()

        webview.start(_boot)
    except ImportError:
        print(f"pywebview not available - server running at http://127.0.0.1:{port}")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
