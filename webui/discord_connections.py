"""Local Settings API. OAuth codes and webhook credentials never enter the UI."""
import re

from flask import Blueprint, jsonify, request

from core import discord_bot, discord_connect, discord_oauth, discord_vault

_PREFIX = "/api/discord/connect"
_ACTIONS = {
    "start": set(), "cancel": set(), "test": {"id"}, "disconnect": {"id"},
    "route": {"feature", "id"}, "label": {"id", "label"},
}


def _reply(status, message):
    return jsonify(ok=status == 200, message=message), status


def _test(channel):
    if not discord_vault.lookup(channel):
        return 404, "Channel is no longer connected."
    try:
        ok, status, _ = discord_bot.post(
            discord_connect.PREFIX + "test:" + channel, channel,
            {"content": "Limdex test alert · Market and Trades",
             "allowed_mentions": {"parse": []}}, timeout=10)
    except discord_bot.DeliveryUnknown:
        return 502, "Delivery unknown. Check Discord before retrying."
    if ok:
        return 200, "Test alert delivered."
    if status == 429:
        return 429, "Discord is busy. Try again later."
    if status in (401, 403, 404):
        return 409, "Discord declined delivery. Reconnect this channel."
    return 502, "Discord did not accept the test alert."


def register(app):
    flow = discord_oauth.Flow()
    api = Blueprint("discord_connections", __name__, url_prefix=_PREFIX)

    @api.before_request
    def same_origin():
        # The parent app checks the Host allowlist. Require an exact origin
        # (including the port) here as well, even for same-site loopback pages.
        if (request.remote_addr != "127.0.0.1"
                or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                or request.headers.get("Origin", request.host_url[:-1]) != request.host_url[:-1]
                or request.query_string):
            return _reply(403, "Open Discord settings inside Limdex.")
        if request.method == "POST":
            if not request.is_json or not request.content_length or request.content_length > 2048:
                return _reply(400, "Expected a small settings request.")
            if discord_connect.offline():
                return _reply(503, "Discord connections are disabled in offline checks.")

    @api.after_request
    def protect(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @api.errorhandler(discord_vault.VaultError)
    def vault_unavailable(_error):
        return _reply(503, "Could not read or save protected Discord settings.")

    @api.get("/status")
    def status():
        data = discord_connect.snapshot()
        pending, message = flow.status()
        return jsonify(**data, connected=bool(data["destinations"]),
                       available=discord_oauth.available(), pending=pending, message=message)

    @api.post("/<action>")
    def change(action):
        if action not in _ACTIONS:
            return _reply(404, "Unknown Discord action.")
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or set(data) != _ACTIONS[action]
                or not all(isinstance(item, str) for item in data.values())):
            return _reply(400, "Check your Discord selection.")
        channel = data.get("id", "")
        if "id" in data and not (action == "route" and not channel):
            if not re.fullmatch(r"[1-9][0-9]{0,19}", channel):
                return _reply(400, "Choose a connected channel.")
        if action == "start":
            # Don't authorize another channel on top of unreadable settings.
            discord_connect.snapshot()
            return _reply(*flow.start())
        if action == "cancel":
            return _reply(*flow.cancel())
        if action == "test":
            return _reply(*_test(channel))
        try:
            if action == "disconnect":
                discord_vault.remove(channel)
                return _reply(200, "Disconnected from both apps on this PC.")
            if action == "label":
                discord_vault.set_label(channel, data["label"])
                return _reply(200, "Channel label saved.")
            if data["feature"] != "trades":
                return _reply(400, "Choose a Trades channel.")
            discord_vault.set_route("trades", channel)
            return _reply(200, "Channel assignment saved.")
        except ValueError:
            return _reply(400, "Check the channel, assignment or label.")

    app.register_blueprint(api)
