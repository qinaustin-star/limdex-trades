"""Unified App entry point.

Starts the Flask server on a free port (5000 preferred, scans upward on
conflict), then opens the pywebview window pointing at it.
"""
import socket
import threading
import time

from webui.server import create_app


def _free_port(start=5000):
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("no free port found")


def main():
    from core import config as core_config
    cfg = core_config.ensure_ready()

    port = _free_port(5000)
    app = create_app()
    server = threading.Thread(
        target=lambda: app.run(host="127.0.0.1", port=port,
                               debug=False, use_reloader=False),
        daemon=True)
    server.start()
    time.sleep(1)  # give Flask a moment before the window opens

    try:
        import webview
        webview.create_window("Unified App", f"http://127.0.0.1:{port}",
                              width=1280, height=860, resizable=True)
        webview.start()
    except ImportError:
        print(f"pywebview not available - server running at http://127.0.0.1:{port}")
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
