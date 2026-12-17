"""Limdex Trades entry point.

Starts the Flask server on port 5000, then opens the pywebview window.
"""
import ctypes
import logging
import os
import sys
import threading
import time

# The watchdog restarts with different arguments. Keep the guard inherited.
_OFFLINE_CHECK = __name__ == "__main__" and (
    "--offline-check" in sys.argv or os.environ.get("LIMDEX_OFFLINE_CHECK") == "1")
if _OFFLINE_CHECK:
    os.environ["LIMDEX_OFFLINE_CHECK"] = "1"
# A release test can also exercise normal warmup with the transport guard.
_LOCAL_ONLY = _OFFLINE_CHECK or (__name__ == "__main__" and os.environ.get("LIMDEX_LOOPBACK_ONLY") == "1")
if _LOCAL_ONLY:
    from core import offline_check
    offline_check.guard(lambda kind: print(f"Offline check blocked {kind}"), desktop=True)

from webui.server import create_app


def _initial_window_size():
    """Start at a compact height while staying inside the desktop."""
    width, height = 1440, 900
    if os.name == "nt":
        try:
            from ctypes import wintypes
            work = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):
                width = min(width, max(960, work.right - work.left - 64))
                height = min(height, max(600, work.bottom - work.top - 64))
        except (AttributeError, OSError):
            pass
    return width, height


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


def _enable_taskbar_min(window):
    """FormBorderStyle.None strips WS_MINIMIZEBOX/WS_SYSMENU - the taskbar
    then can't minimize the window. OR the bits back in; on a borderless
    window they draw no chrome. Runs on the GUI thread."""
    def run():
        try:
            u32 = ctypes.windll.user32
            hwnd = _hwnd(window)
            style = u32.GetWindowLongW(hwnd, -16)  # GWL_STYLE
            u32.SetWindowLongW(hwnd, -16, style | 0x80000 | 0x20000 | 0x10000)
            # SWP_FRAMECHANGED|NOMOVE|NOSIZE|NOZORDER - re-read the style
            u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0020 | 0x0001 | 0x0002 | 0x0004)
        except Exception:
            pass
    try:
        form = window.native
        from System import Action
        if form.InvokeRequired:
            form.Invoke(Action(run))
        else:
            run()
    except Exception:
        run()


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


def _update_busy():
    from webui import server
    with server._ctx_lock:
        bot = server._ctx.get("bot")
        return bool(bot and bot.status().get("running"))


class WindowApi:
    """Bridge for the custom title bar (the window is frameless)."""

    def __init__(self):
        self._window = None
        self._maximized = False

    def get_update(self):
        return self._updater.status()

    def check_update(self):
        return self._updater.check()

    def start_update(self):
        return self._updater.start()

    def restart_update(self):
        return self._updater.restart()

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
    global _single_instance_handle
    from core.single_instance import acquire, release
    recovery = "--recovery-wait" in sys.argv
    try:
        _single_instance_handle = acquire(
            r"Local\UnifiedApps.TradeBot", wait_seconds=15 if recovery else 0)
    except Exception as e:
        print(f"could not establish single-instance guard: {e}")
        return
    if _single_instance_handle is None:
        message = "Limdex Trades is already running."
        try:
            ctypes.windll.user32.MessageBoxW(0, message, "Limdex Trades", 0x40)
        except Exception:
            print(message)
        return
    from core.config import ConfigError
    failure = ""
    try:
        _run_app()
    except (StartupError, ConfigError) as exc:
        failure = str(exc)
    except Exception:
        failure = "Limdex Trades could not open. Check WebView2, folder permissions and app.log."
        logging.exception("Limdex Trades startup failed")
    finally:
        release(_single_instance_handle)
        _single_instance_handle = None
    if failure:
        try:
            ctypes.windll.user32.MessageBoxW(0, failure, "Limdex Trades", 0x10)
        except Exception:
            print(failure)


class StartupError(Exception):
    """Actionable startup failure suitable for the native dialog."""


def _run_app():
    _redirect_output_to_log()
    logging.getLogger('werkzeug').setLevel(logging.ERROR)  # silence /api poll spam
    from core import config as core_config
    cfg = core_config.ensure_ready()

    port = 5000
    app = create_app() if _OFFLINE_CHECK else create_app(warm_context=True)
    if _LOCAL_ONLY:
        offline_check.local_content(app)
    from werkzeug.serving import make_server
    try:
        server = make_server("127.0.0.1", port, app, threaded=True)
    except (Exception, SystemExit) as exc:
        raise StartupError(f"Cannot open local port {port}. Check whether another app is using it and retry.") from exc
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        import webview
        api = WindowApi()
        initial_width, initial_height = _initial_window_size()
        window = webview.create_window("Limdex Trades", f"http://127.0.0.1:{port}",
                                       width=initial_width, height=initial_height, resizable=True,
                                       frameless=True, easy_drag=False, min_size=(960, 600),
                                       shadow=False, background_color="#1a1a1c", js_api=api)
        api._window = window
        from core.updates import Updater
        api._updater = Updater(_update_busy, window, port,
                               enabled=bool(getattr(sys, "frozen", False)) and not _LOCAL_ONLY)
        window.events.closed += api._updater.close
        api._updater.open()
        window.events.shown += lambda: _round_corners(window)
        window.events.maximized += lambda: _round_corners(window)
        window.events.restored += lambda: _round_corners(window)
        window.events.resized += lambda: _round_corners_soon(window)

        def _boot():
            if not _wait_for_native(window):
                return
            _enable_taskbar_min(window)
            _round_corners(window)

        # WebView2 occasionally opens on a blank page - the initial navigation
        # is dropped during init, and setting Source back to the SAME url can
        # be a no-op. Escalate: in-renderer navigation, then a cache-busted
        # load_url, then a one-time process restart for a fresh renderer.
        def _page_watchdog():
            base = f"http://127.0.0.1:{port}"
            time.sleep(5)
            window.events.loaded.wait(8)

            def _has_dom():
                try:
                    return bool(window.evaluate_js(
                        "!!(document.body && document.body.children.length)"))
                except Exception:
                    return False

            if _has_dom():
                return
            print("window opened on a blank page - reloading")
            try:  # renderer alive but native nav dropped - steer it from JS
                window.evaluate_js(f"location.href='{base}/?blankfix=1'")
            except Exception:
                pass
            time.sleep(3)
            if _has_dom():
                return
            try:  # a DIFFERENT url forces WebView2 to actually navigate
                window.load_url(f"{base}/?blankfix=2")
            except Exception as e:
                print("blank-page reload failed:", e)
            time.sleep(4)
            if _has_dom():
                return
            try:  # for the log: is Flask even answering - renderer vs backend
                import urllib.request
                print("server probe: HTTP",
                      urllib.request.urlopen(base, timeout=3).status)
            except Exception as e:
                print("server probe failed:", e)
            if os.environ.get("APP_AUTORECOVERED"):
                print("blank page persists after restart - giving up")
                return
            print("blank page persists - restarting the app")
            try:
                os.environ["APP_AUTORECOVERED"] = "1"
                import subprocess
                if getattr(sys, "frozen", False):
                    subprocess.Popen([sys.executable, "--recovery-wait"])
                else:
                    subprocess.Popen([sys.executable, os.path.abspath(__file__),
                                      "--recovery-wait"])
                os._exit(0)  # release the port so the child can rebind it
            except Exception as e:
                print("auto-restart failed:", e)

        threading.Thread(target=_page_watchdog, daemon=True).start()

        if _LOCAL_ONLY:
            import tempfile
            with tempfile.TemporaryDirectory(prefix="limdex-webview-", ignore_cleanup_errors=True) as profile:
                webview.start(_boot, gui="edgechromium", private_mode=True, storage_path=profile)
        else:
            webview.start(_boot)
    except ImportError:
        raise StartupError("Cannot load the desktop window. Check WebView2 and the Visual C++ runtime, then reinstall.")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
