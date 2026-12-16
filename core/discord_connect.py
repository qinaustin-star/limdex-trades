"""Shared notification routes. Never put a webhook token in app settings."""
import os
import re

from core import discord_vault as vault


FEATURES = ("poster", "trade_alerts", "adurite", "trades")
PREFIX = "limdex-hook:"


def offline():
    return any(os.environ.get(key) == "1" for key in (
        "LIMDEX_OFFLINE_CHECK", "LIMDEX_LOOPBACK_ONLY", "LIMDEX_DISCORD_OFFLINE"))


def snapshot():
    if offline():
        return {"destinations": [], "default": "", "routes": {}, "configured": False}
    return vault.snapshot()


def resolve(feature, legacy_token, legacy_channel):
    """Use legacy settings only until the first shared connection is made."""
    if feature not in FEATURES:
        return "", ""
    try:
        target = None if offline() else vault.notification_target(feature)
    except (vault.VaultError, OSError, ValueError):
        return "", ""
    if target is None:
        return legacy_token, legacy_channel
    channel, hook_id = target
    if not channel:
        return "", ""
    return PREFIX + feature + ":" + hook_id, channel


def webhook_target(handle, channel):
    """Revalidate both route and webhook identity, including after waits."""
    if offline() or not isinstance(handle, str) or not handle.startswith(PREFIX):
        return None
    feature, _, target = handle[len(PREFIX):].partition(":")
    if not re.fullmatch(r"[0-9]{1,20}", target):
        return None
    try:
        if feature == "test":
            return vault.lookup(channel) if target == channel else None
        if feature not in FEATURES:
            return None
        hook = vault.lookup(channel, feature)
        return hook if hook and hook[0] == target else None
    except (vault.VaultError, OSError, ValueError):
        return None
