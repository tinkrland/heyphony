"""discord: watch, then answer only when addressed.

shaped after tinkrland/prixie.ai routes/discord.ts: the watcher is a singleton per
process and the token belongs to the server, not the request.
"""
import datetime
import os

from comms import envelope as shapes
from comms import media

LANE = {
    "name": "discord", "folder": "discord",
    "carrier": "gateway websocket (watch) + rest api (reply)",
    "intake": "gateway dispatches, shaped from message_create and read only until addressed",
    "relay": "bot message, only in a channel that addressed it",
    "gate": ("DISCORD_BOT_TOKEN",),
    "route": None,
    "route_why": "the bot dials out to the gateway; discord has no url to post to, so the watch is the intake and the rest api is the reply",
    "media": "wired: attachments[] carries a signed cdn url, a content_type and a size, and sticker_items[] names a sticker by id",
    "state": "built",
    "evidence": "the dispatch shaped into an envelope, a mention required in a guild and not in a dm, attachments and stickers read, and the suite drives all of it; no socket is connected",
}

WATCH_STATE = {"one_watcher_per_process": True, "token_from_env": True, "routes_read_only": True,
               "speaks_unprompted": False}


STICKER_EXT = {1: "png", 2: "apng", 3: "json", 4: "gif"}


def _at(stamp):
    """discord sends an iso8601 instant with microseconds; the envelope holds an epoch second."""
    said = str(stamp or "").strip()
    if not said:
        return None
    try:
        return int(datetime.datetime.fromisoformat(said.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _media(msg):
    """an attachment is a url that opens while its signature holds; a sticker is an id and the path that serves it."""
    out = []
    for item in msg.get("attachments") or []:
        if not isinstance(item, dict):
            continue
        out.append(media.part(media.kind_for(item.get("content_type"), item.get("filename")),
                              url=item.get("url"), mime=item.get("content_type"),
                              name=item.get("filename"), size=item.get("size"), id=item.get("id")))
    for item in msg.get("sticker_items") or []:
        if not isinstance(item, dict):
            continue
        fmt = item.get("format_type")
        out.append(media.part("sticker", id=item.get("id"), name=item.get("name"),
                              auth=f"discord cdn: /stickers/<id>.{STICKER_EXT.get(fmt, 'png')} from format_type {fmt}"))
    return media.parts(out)


def normalize(dispatch, self_id=None, env=None):
    """one gateway dispatch -> the envelope, or a refusal with its reason.

    a guild channel is a room, so a message there is only somebody asking when it names the bot. a dm has no
    room around it and needs no mention. the bot's own id comes from the ready payload or from the environment,
    and without it a guild message is refused rather than guessed at, because a name-drop is not a mention.
    """
    env = env if env is not None else os.environ
    kind = (dispatch or {}).get("t")
    if kind != "MESSAGE_CREATE":
        return {"ok": False, "why": f"{kind or 'a dispatch with no event'} is not a message: this lane shapes "
                                    f"message_create and watches the rest"}
    msg = (dispatch or {}).get("d") or {}
    if not isinstance(msg, dict) or not msg.get("id"):
        return {"ok": False, "why": "a dispatch with no message in it"}
    author = msg.get("author") or {}
    if author.get("bot") or msg.get("webhook_id"):
        return {"ok": False, "why": "a bot's own message: answering bots is a loop"}
    if msg.get("type") not in (0, 19, None):
        return {"ok": False, "why": f"message type {msg.get('type')} is an event rather than something somebody said"}
    me = str(self_id or env.get("DISCORD_BOT_USER_ID") or "")
    if msg.get("guild_id"):
        named = {str(who.get("id")) for who in msg.get("mentions") or [] if isinstance(who, dict)}
        if not me:
            return {"ok": False, "why": "not addressed",
                    "detail": "a guild message needs the bot's own id to tell a mention from a name-drop, and "
                              "neither the ready payload nor DISCORD_BOT_USER_ID gave one"}
        if me not in named:
            return {"ok": False, "why": "not addressed",
                    "detail": "a guild channel is a room: the agent answers people who asked it"}
    at = _at(msg.get("timestamp"))
    if at is None:
        return {"ok": False, "why": "no timestamp on this message, and a row with no event time is a guess"}
    held = _media(msg)
    body = msg.get("content") or ""
    if not str(body).strip() and not held:
        return {"ok": False, "why": "no text and no media: a system event, not somebody asking"}
    return {"ok": True, "envelope": shapes.envelope(
        "discord", id=f"discord:{msg.get('id')}",
        sender=author.get("global_name") or author.get("username") or str(author.get("id") or ""),
        recipient="bot", body=body, media=held, at=at, thread=str(msg.get("channel_id") or ""),
        reply_to=str((msg.get("message_reference") or {}).get("message_id") or ""), raw=dispatch)}


def watch_plan(guild_ids=None, env=None):
    env = env if env is not None else os.environ
    if not env.get("DISCORD_BOT_TOKEN"):
        return {"watching": False, "why": "DISCORD_BOT_TOKEN is unset, so the watch stays closed"}
    return {"watching": True, "guild_ids": guild_ids or [], "state": WATCH_STATE,
            "note": "a watched room opening a call is a signal to attend, not a place to talk"}


def reply_plan(channel_id, body, addressed=False, env=None):
    """a channel behaves like a group: no mention, no answer."""
    env = env if env is not None else os.environ
    if not env.get("DISCORD_BOT_TOKEN"):
        return {"sendable": False, "why": "bot token unset"}
    if not addressed:
        return {"sendable": False, "why": "not addressed: the agent answers people who asked it"}
    return {"sendable": True, "channel_id": channel_id, "body": body}
