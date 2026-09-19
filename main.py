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


def _redirect_output_to_log():
    """Frozen exe mirrors stdout/stderr into app.log NEXT TO THE EXE (overwrites
    each launch). Running from source keeps the console as the log target."""
    try:
        if not getattr(sys, "frozen", False):
            return
        base = os.path.dirname(sys.executable)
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
        import ctypes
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
            import ctypes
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
        _glass_drag_mode(True)
        _native_loop(self._window, _HTCAPTION)

    def resize(self, edge):
        _glass_drag_mode(True)
        _native_loop(self._window, _HT.get(edge, 15))


# --- glass -----------------------------------------------------------------
_glass_state = {"window": None, "tint": 0, "seq": 0}


def _wca_accent(hwnd, state, tint):
    """SetWindowCompositionAttribute accent (undocumented): 4 = acrylic,
    3 = cheap soft blur (no drag lag), 0 = off."""
    import ctypes

    class AccentPolicy(ctypes.Structure):
        _fields_ = [("AccentState", ctypes.c_uint), ("AccentFlags", ctypes.c_uint),
                    ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_uint)]

    class WcaData(ctypes.Structure):
        _fields_ = [("Attribute", ctypes.c_uint), ("Data", ctypes.c_void_p),
                    ("DataSize", ctypes.c_uint)]

    policy = AccentPolicy(state, 2, tint, 0)
    wcd = WcaData(19, ctypes.cast(ctypes.byref(policy), ctypes.c_void_p),
                  ctypes.sizeof(policy))
    ctypes.windll.user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(wcd))


def _glass_drag_mode(on):
    """Soft-blur accent while a drag/resize loop runs (Win10 1903 recomputes
    acrylic every frame in a move loop and the window trails the cursor), with
    a page veil masking the softer look. Restored when the button releases."""
    import ctypes
    w = _glass_state["window"]
    hwnd = w and _hwnd(w)
    if not (w and hwnd):
        return
    cls = "document.documentElement.classList.%s('glass-drag')"
    try:
        if on:
            _glass_state["seq"] += 1
            token = _glass_state["seq"]
            _wca_accent(hwnd, 3, _glass_state["tint"])
            w.evaluate_js(cls % "add")
            def _restore():
                while ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000:
                    time.sleep(0.05)
                time.sleep(0.15)  # let the native loop fully exit
                if _glass_state["seq"] != token:
                    return  # a newer drag/resize grabbed the window; it restores
                _wca_accent(hwnd, 4, _glass_state["tint"])
                try:
                    w.evaluate_js(cls % "remove")
                except Exception:
                    pass
            threading.Thread(target=_restore, daemon=True).start()
    except Exception:
        pass


def _glass_composition(window, tint):
    """OS-composited frost: per-pixel alpha via DwmEnableBlurBehindWindow
    (ENABLE, NULL region = whole window) plus the acrylic AccentPolicy.
    The page must paint nothing opaque."""
    try:
        import ctypes

        form = window.native
        hwnd = _hwnd(window)
        _glass_state.update(window=window, tint=tint)

        class DWM_BLURBEHIND(ctypes.Structure):
            _fields_ = [("dwFlags", ctypes.c_ulong), ("fEnable", ctypes.c_int),
                        ("hRgnBlur", ctypes.c_void_p),
                        ("fTransitionOnMaximized", ctypes.c_int)]

        bb = DWM_BLURBEHIND(1, 1, None, 0)
        ctypes.windll.dwmapi.DwmEnableBlurBehindWindow(hwnd, ctypes.byref(bb))
        _wca_accent(hwnd, 4, tint)  # ACCENT_ENABLE_ACRYLICBLURBEHIND
        try:
            brush = ctypes.windll.gdi32.CreateSolidBrush(0)
            ctypes.windll.user32.SetClassLongPtrW(hwnd, -10, brush)
        except Exception:
            pass
        ctypes.windll.user32.RedrawWindow(hwnd, None, None, 0x0485)
    except Exception:
        import traceback
        traceback.print_exc()  # glass is cosmetic; a plain window beats a crash


def _glass_boot_kick(window, tint):
    """DWM discards the acrylic accent when it is applied before the window's
    visual tree settles; only certain state transitions make it re-read the
    policy (a manual minimize/restore used to reveal the glass). Run after
    boot: cloak dwell + hide/show dwell, both verified to restore the glass."""
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = _hwnd(window)
        time.sleep(0.8)

        def reapply():
            _wca_accent(hwnd, 4, tint)

        # rung 1: cloak/uncloak with a dwell - DWMWA_CLOAK (documented
        # DwmSetWindowAttribute path; the WCA_CLOAK variant is a no-op for this
        # window type)
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 13, ctypes.byref(val), ctypes.sizeof(val))  # DWMWA_CLOAK
        time.sleep(0.25)
        reapply()
        val = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 13, ctypes.byref(val), ctypes.sizeof(val))
        time.sleep(0.25)
        reapply()
        print("[glass] boot kick rung1: dwm cloak dwell+accent", flush=True)

        # rung 2: real hide/show dwell (same visual-tree teardown a manual
        # minimize/restore forces, no taskbar flash, no state change)
        u.ShowWindow(hwnd, 0)  # SW_HIDE
        reapply()
        time.sleep(0.25)
        u.ShowWindow(hwnd, 8)  # SW_SHOWNOACTIVATE
        time.sleep(0.25)
        reapply()
        print("[glass] boot kick rung2: hide/show dwell+accent", flush=True)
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
                                       shadow=False,
                                       hidden=glass,
                                       transparent=glass,
                                       background_color=("#f5f5f7" if theme == "light" else "#1a1a1c"),
                                       js_api=api)
        api._window = window
        window.events.shown += lambda: _round_corners(window)
        window.events.maximized += lambda: _round_corners(window)
        window.events.restored += lambda: _round_corners(window)
        window.events.resized += lambda: _round_corners_soon(window)

        def _boot():
            if not _wait_for_native(window):
                return
            if glass:
                # glass BEFORE the window is ever visible: DWM then composites
                # the first visible frame with the accent already in place
                # (the working recipe from where dotnet/wpf#3608 gets its
                # "apply while hidden, then show" advice)
                window.show()
                time.sleep(0.4)
                _round_corners(window)
                # one fixed material, never re-tinted at runtime: DWM caches the
                # accent per visual tree, so the theme colour lives in the page
                # scrim (--glass-tint) instead of here
                tint = 0x59FFFFFF
                _glass_composition(window, tint)
                threading.Thread(target=_glass_boot_kick, args=(window, tint),
                                 daemon=True).start()

        def _boot_plain():
            if not _wait_for_native(window):
                return
            _round_corners(window)

        if glass:
            webview.start(_boot)
        else:
            webview.start(_boot_plain)
    except ImportError:
        print(f"pywebview not available - server running at http://127.0.0.1:{port}")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
