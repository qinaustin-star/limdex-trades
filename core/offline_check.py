"""Loopback-only diagnostics for disposable test installations.

Call before importing webui or creating workers. This is a process-local
test guard for the transports used here, not an OS firewall or a supported
offline trading mode.
"""
import ipaddress
import os
import sys


BROWSER_ARGS = (
    "--disable-background-networking", "--disable-component-update",
    "--disable-sync", "--disable-quic", "--proxy-server=http://127.0.0.1:9",
    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
)


def is_local(host):
    if host in (None, "localhost", b"localhost"):
        return True
    try:
        if isinstance(host, bytes):
            host = host.decode("ascii")
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def guard(record, *, desktop=False):
    """Reject external addresses before DNS or connection, including UDP."""
    def deny(kind):
        record(kind)
        raise OSError("External network disabled during isolated checks")

    def audit(event, args):
        if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
            if not is_local(args[0]):
                deny("external DNS")
        elif event in ("socket.connect", "socket.sendto", "socket.sendmsg", "socket.getnameinfo"):
            address = args[-1]
            if isinstance(address, tuple) and not is_local(address[0]):
                deny("external socket")

    sys.addaudithook(audit)
    # Native curl bypasses CPython socket events.
    try:
        import curl_cffi.requests as http
    except ModuleNotFoundError as error:
        if error.name != "curl_cffi":
            raise
    else:
        def deny_native(*args, **kwargs):
            deny("native HTTP")
        http.Session.request = http.AsyncSession.request = http.request = deny_native

    if desktop:
        from urllib.parse import urlsplit
        import requests
        original_send = requests.Session.send

        def send(session, request, **kwargs):
            if not is_local(urlsplit(request.url).hostname):
                record("provider request")
                raise requests.ConnectionError("Provider disabled for offline checks")
            return original_send(session, request, **kwargs)

        requests.Session.send = send

    # Never inherit a user proxy or allow a native webview to resolve providers.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        os.environ[name] = "http://127.0.0.1:9"
    os.environ["NO_PROXY"] = "localhost,127.0.0.1,::1"
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = " ".join(
        f'"{arg}"' if " " in arg else arg for arg in BROWSER_ARGS)


def local_content(app):
    @app.after_request
    def restrict(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self' data: blob: 'unsafe-inline' 'unsafe-eval'; "
            "connect-src 'self'; frame-src 'none'; form-action 'self'; object-src 'none'")
        return response
