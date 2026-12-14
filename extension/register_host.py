"""Manage this folder's current-user Chrome registration on Windows."""
import json
from pathlib import Path
import re
import sys
import tempfile

HOST = "unified_cred_sync"
DESCRIPTION = "Limdex Credential Sync"
ROOT = Path(__file__).resolve().parent
KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST}"


def change(registry, extension_id=None):
    """Register an exact Chrome origin, or remove this install when ID is None."""
    if extension_id is not None and not re.fullmatch("[a-p]{32}", extension_id):
        raise ValueError("Copy the 32 lowercase letters (a to p) from chrome://extensions.")
    manifest = ROOT / f"{HOST}.json"
    runner = ROOT / "run_host.bat"
    if manifest.is_symlink() or runner.is_symlink():
        raise ValueError("Choose an installation without linked host files.")
    user = registry.HKEY_CURRENT_USER
    try:
        current = registry.QueryValue(user, KEY)
    except FileNotFoundError:
        current = None
    if current is not None and Path(current) != manifest:
        raise ValueError("A different folder owns this host. Uninstall it from that folder first.")
    if extension_id is None:
        if current is not None:
            registry.DeleteKey(user, KEY)
        manifest.unlink(missing_ok=True)
        return
    if not runner.is_file():
        raise FileNotFoundError("The native host launcher is missing. Extract all files.")
    payload = {
        "name": HOST, "description": DESCRIPTION, "path": str(runner), "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }
    with tempfile.NamedTemporaryFile(dir=ROOT, suffix=".tmp", delete=False) as output:
        output.write(json.dumps(payload, indent=2).encode("utf-8"))
    temporary = Path(output.name)
    try:
        temporary.replace(manifest)
    finally:
        temporary.unlink(missing_ok=True)
    if current is None:
        registry.SetValue(user, KEY, registry.REG_SZ, str(manifest))


def main():
    import winreg
    if sys.argv[1:] == ["install"]:
        print(DESCRIPTION)
        print("Only register your own unpacked extension in this Windows user's Chrome.")
        extension_id = input("Paste its ID from chrome://extensions: ").strip()
        change(winreg, extension_id)
        print("Registered. Restart Chrome and reload the extension.")
    elif sys.argv[1:] == ["remove"]:
        change(winreg)
        print("Removed this folder's registration. Restart Chrome.")
    else:
        raise SystemExit("Expected install or remove.")


if __name__ == "__main__":
    try:
        main()
    except (EOFError, OSError, ValueError) as exc:
        raise SystemExit(f"Registration failed. {exc}") from exc
