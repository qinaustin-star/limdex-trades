"""Per-Windows-user Discord connections shared by Market and Trades."""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import re
import tempfile


_FEATURES = ("poster", "trade_alerts", "adurite", "trades")
_ID = re.compile(r"[1-9][0-9]{0,19}")
_TOKEN = re.compile(r"[A-Za-z0-9._-]{3,256}")
_MAX_BYTES = 1024 * 1024


class VaultError(RuntimeError):
    """The connection store is unavailable. Never include secret data."""


def _path():
    base = os.environ.get("LOCALAPPDATA")
    if not base or not Path(base).is_absolute():
        raise VaultError("Windows local app data is unavailable.")
    return Path(base) / "Limdex" / "Discord" / "connections.dpapi"


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(data, *, decrypt=False):
    """Use current-user DPAPI without displaying native prompts."""
    if os.name != "nt":
        raise VaultError("Discord connections require Windows.")
    crypt = ctypes.WinDLL("crypt32")
    kernel = ctypes.WinDLL("kernel32")
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob = ctypes.POINTER(_Blob)
    ptr = ctypes.c_void_p
    fn.argtypes = (blob, ptr, blob, ptr, ptr, ctypes.c_uint32, blob)
    fn.restype = ctypes.c_int
    kernel.LocalFree.argtypes = (ptr,)
    kernel.LocalFree.restype = ptr
    source = ctypes.create_string_buffer(data)
    inp = _Blob(len(data), ctypes.addressof(source))
    out = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN. No machine-wide protection flag.
    if not fn(inp, None, None, None, None, 1, out):
        raise VaultError("Windows could not protect or read Discord connections.")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.memset(out.data, 0, out.size)
        kernel.LocalFree(out.data)


def _check_hook(channel, hook_id, token):
    if not (isinstance(channel, str) and _ID.fullmatch(channel)
            and isinstance(hook_id, str) and _ID.fullmatch(hook_id)
            and isinstance(token, str) and _TOKEN.fullmatch(token)):
        raise ValueError("Invalid Discord connection.")


def _check_label(label):
    if not isinstance(label, str) or len(label) > 48 or not label.isprintable() or "://" in label:
        raise ValueError("Use a channel label of up to 48 characters.")


def _empty():
    return {"version": 1, "channels": {}, "default": "", "routes": {}, "configured": False}


def _read(path):
    try:
        with path.open("rb") as f:
            raw = f.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return _empty()
    try:
        if not raw or len(raw) > _MAX_BYTES:
            raise ValueError
        data = json.loads(_dpapi(raw, decrypt=True))
        if data["version"] != 1 or data["configured"] is not True:
            raise ValueError
        channels = data["channels"]
        for channel, item in channels.items():
            _check_hook(channel, item["id"], item["token"])
            _check_label(item["label"])
        if data["default"] != "" and data["default"] not in channels:
            raise ValueError
        for feature, channel in data["routes"].items():
            if feature not in _FEATURES or (channel != "" and channel not in channels):
                raise ValueError
        return data
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise VaultError("Invalid Discord connection store.") from None


def _write(path, data):
    encrypted = _dpapi(json.dumps(data).encode("utf-8"))
    if len(encrypted) > _MAX_BYTES:
        raise VaultError("Discord connection store is full.")
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(encrypted)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


@contextmanager
def _store(*, edit=False):
    """Serialize the full read-modify-replace across both apps."""
    try:
        if os.name != "nt":
            if edit:
                raise VaultError("Discord connections require Windows.")
            yield _empty()
            return
        path = _path()
        if not edit:
            try:
                path.stat()
            except FileNotFoundError:
                yield _empty()
                return
        import msvcrt
        path.parent.mkdir(parents=True, exist_ok=True)
        # The lock must survive replacement of the encrypted file. Closing
        # this handle also releases its byte-range lock after an exception.
        with path.with_suffix(".lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            data = _read(path)
            yield data
            if edit:
                _write(path, data)
    except OSError:
        raise VaultError("Unable to access Discord connections.") from None


def snapshot():
    """Only this projection may be sent to the settings UI."""
    with _store() as data:
        destinations = [{"id": channel, "label": item["label"] or f"Channel {channel}"}
                        for channel, item in data["channels"].items()]
        return {"configured": data["configured"], "destinations": destinations, "default": data["default"],
                "routes": data["routes"].copy()}


def _assigned(data, feature):
    if feature not in _FEATURES:
        raise ValueError("Unknown notification type.")
    return data["routes"].get(feature, data["default"])


def notification_target(feature):
    """Return a nonsecret route identity, preserving explicit disconnections."""
    with _store() as data:
        channel = _assigned(data, feature)
        if not data["configured"]:
            return None
        return (channel, data["channels"][channel]["id"]) if channel else ("", "")


def lookup(channel_id, feature=None):
    """Resolve a channel for delivery inside the local process."""
    with _store() as data:
        if feature is not None and _assigned(data, feature) != channel_id:
            return None
        item = data["channels"].get(channel_id)
        return (item["id"], item["token"]) if item else None


def add(channel_id, webhook_id, webhook_token, *, select_for_trades=False):
    _check_hook(channel_id, webhook_id, webhook_token)
    with _store(edit=True) as data:
        channels = data["channels"]
        data["configured"] = True
        if not channels:
            data["default"] = channel_id
        label = channels.get(channel_id, {}).get("label", "")
        channels[channel_id] = {"id": webhook_id, "token": webhook_token, "label": label}
        # A channel chosen in Trades becomes its destination in this same write.
        # The first connection already inherits the new shared default.
        if select_for_trades and _assigned(data, "trades") != channel_id:
            data["routes"]["trades"] = channel_id


def set_label(channel_id, label):
    _check_label(label)
    with _store(edit=True) as data:
        if not isinstance(channel_id, str) or channel_id not in data["channels"]:
            raise ValueError("Unknown channel.")
        data["channels"][channel_id]["label"] = label.strip()


def set_route(feature, channel_id):
    with _store(edit=True) as data:
        if not data["configured"]:
            raise ValueError("Connect a Discord channel first.")
        if not isinstance(channel_id, str) or (channel_id and channel_id not in data["channels"]):
            raise ValueError("Unknown channel.")
        if feature == "default" and channel_id:
            data["default"] = channel_id
        elif feature not in _FEATURES:
            raise ValueError("Unknown notification type or missing default channel.")
        elif channel_id:
            data["routes"][feature] = channel_id
        else:
            data["routes"].pop(feature, None)


def remove(channel_id):
    """Forget locally. Never move private alerts to another channel implicitly."""
    with _store(edit=True) as data:
        if not isinstance(channel_id, str) or channel_id not in data["channels"]:
            raise ValueError("Unknown channel.")
        del data["channels"][channel_id]
        if data["default"] == channel_id:
            data["default"] = ""
        for feature, channel in data["routes"].items():
            if channel == channel_id:
                # Missing key inherits. Empty value stays disconnected.
                data["routes"][feature] = ""
