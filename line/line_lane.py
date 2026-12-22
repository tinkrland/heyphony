"""line: a signed webhook with a body hmac, and a reply token that expires.

line is the opposite of telegram in the one way that matters. telegram echoes back a header we chose, so
verification is a comparison. line signs the body with the channel secret, so verification is a computation
over the exact bytes that arrived: parse first and the signature fails, which is the mistake their own page
spends a section on.

the shape below was read from developers.line.biz on 2026-11-30: the webhook page for the event objects, and
the verify-webhook-signature page for the hmac. two things a guess would have got wrong: the signature is
base64 over the raw body and not hex over a canonical json, and a reply token is single use and short lived,
so a lane that stores an event and answers it an hour later has to push instead.
"""
import base64
import hashlib
import hmac
import json
import os

from comms import media

PUSH = "https://api.line.me/v2/bot/message/push"
REPLY = "https://api.line.me/v2/bot/message/reply"

LANE = {
    "name": "line", "folder": "line",
    "carrier": "line messaging api (signed webhook, channel access token)",
    "intake": "x-line-signature hmac over the raw body -> one envelope per message event",
    "relay": "reply with the event's reply token, or push when that token is gone",
    "gate": ("LINE_CHANNEL_SECRET", "LINE_CHANNEL_ACCESS_TOKEN"),
    "media": "wired",
    "state": "built",
    "evidence": "the hmac, the event shape and the two send paths are here, read from the carrier's own pages "
                "on 2026-11-30, and the suite drives a good post, a tampered body and a group event; no real "
                "webhook has arrived",
}


def _header(headers, name):
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return ""


def sign(secret, raw_body):
    """the one calculation line and this lane must agree on, over bytes and never over a re-encoded object."""
    body = raw_body.encode("utf-8") if isinstance(raw_body, str) else (raw_body or b"")
    return base64.b64encode(hmac.new(str(secret).encode("utf-8"), body, hashlib.sha256).digest()).decode()


def verify(headers, raw_body, env=None):
    env = env if env is not None else os.environ
    secret = env.get("LINE_CHANNEL_SECRET", "")
    if not secret:
        return False, "LINE_CHANNEL_SECRET unset: the lane is closed, not open"
    got = _header(headers, "x-line-signature")
    if not got:
        return False, "missing x-line-signature"
    if not hmac.compare_digest(got.strip(), sign(secret, raw_body)):
        return False, "signature does not match the body: a proxy rewrote it, or it is not line"
    return True, "ok"


def allowed_users(env=None):
    env = env if env is not None else os.environ
    return {u.strip() for u in (env.get("LINE_ALLOWED_USERS") or "").split(",") if u.strip()}


def _media(message):
    """line hands a content id, and the bytes come from api-data.line.me with the channel token."""
    kind = {"image": "photo", "video": "video", "audio": "audio", "file": "file", "sticker": "sticker"}
    said = kind.get(message.get("type"))
    if not said:
        return None
    return media.parts([media.part(said, id=message.get("id"), name=message.get("fileName"),
                                   size=message.get("fileSize"), auth="channel token")])


def normalize(payload):
    """the first message event in the batch, because line batches and a lane that forgets is a lane that drops."""
    events = (payload or {}).get("events") or []
    if not events:
        return {"ok": False, "why": "no events in this webhook (line sends an empty batch when a url is verified)"}
    event = events[0]
    if event.get("type") != "message":
        return {"ok": False, "why": f"event type {event.get('type')} is intake too, just not a message"}
    source = event.get("source") or {}
    if source.get("type") in ("group", "room"):
        return {"ok": False, "why": "group-reply", "detail": "a group is a room, not somebody asking"}
    message = event.get("message") or {}
    text = message.get("text") or ""
    held = _media(message)
    sender = source.get("userId") or ""
    return {"ok": True, "envelope": {
        "id": f"line:{event.get('webhookEventId') or message.get('id')}",
        "channel": "line",
        "direction": "in",
        "sender": sender,
        "recipient": (payload or {}).get("destination") or "bot",
        "subject": "",
        "body": text,
        "media": held,
        "at": event.get("timestamp"),
        "thread": sender,
        # line quotes with a token the message carried, and answers inside a window with a different token.
        # reply_to is the quote target; reply_token below is the window. they are not the same thing.
        "reply_to": (message.get("quoteToken") or "") if isinstance(message, dict) else "",
        "raw": event,
    }, "reply_token": event.get("replyToken") or ""}


def handle(raw_body, headers, env=None):
    """401 for a bad signature, 403 for a stranger, 200 for a person who asked."""
    env = env if env is not None else os.environ
    ok, why = verify(headers, raw_body, env)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        payload = json.loads(raw_body or "{}")
    except json.JSONDecodeError:
        return {"status": 400, "body": {"error": "not json"}}
    shaped = normalize(payload)
    if not shaped["ok"]:
        status = 403 if shaped["why"] == "group-reply" else 200
        return {"status": status, "body": {"ok": status == 200, "error": shaped["why"],
                                           "detail": shaped.get("detail", "")}}
    if shaped["envelope"]["sender"] not in allowed_users(env):
        return {"status": 403, "body": {"error": "user not whitelisted", "user": shaped["envelope"]["sender"]}}
    return {"status": 200, "body": {"ok": True, "envelope": shaped["envelope"]}}


IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def reply_plan(user_id, text, reply_token="", env=None, reply_to=None):
    """a reply token is single use, so this is a plan with a fallback rather than one call."""
    env = env if env is not None else os.environ
    token = env.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        return {"sendable": False, "why": "LINE_CHANNEL_ACCESS_TOKEN unset"}
    messages = [{"type": "text", "text": text}]
    if reply_to:
        # a quote token names the message being answered, and only messages that can be quoted carry one
        messages[0]["quoteToken"] = str(reply_to)
    if reply_token:
        return {"sendable": True, "url": REPLY, "auth": f"Bearer {token}", "method": "POST",
                "body": {"replyToken": reply_token, "messages": messages},
                "means": "answered inside the event's own window, which costs nothing and expires"}
    return {"sendable": True, "url": PUSH, "auth": f"Bearer {token}", "method": "POST",
            "body": {"to": user_id, "messages": messages},
            "means": "a push: the token was gone, so this is the path that still works an hour later"}

def media_plan(user_id, urls, caption="", reply_token="", env=None, reply_to=None):
    """an image or a file is a message object with a url line fetches, and one call carries up to five.

    line's ceiling is on the request rather than the lane: a reply or a push holds at most five message
    objects, so six attachments is two calls and the caller has to decide where the seam goes. images need
    a preview url as well as the original, which is why the plan names both from the one url it was given.
    """
    env = env if env is not None else os.environ
    token = env.get("LINE_CHANNEL_ACCESS_TOKEN")
    if not token:
        return {"sendable": False, "why": "LINE_CHANNEL_ACCESS_TOKEN unset"}
    held = [str(u).strip() for u in (urls or []) if str(u or "").strip()]
    if not held:
        return {"sendable": False, "why": "no attachment to send: a media plan with no url is a text message"}
    if len(held) > 5:
        return {"sendable": False, "why": f"a line request holds 5 message objects and this is {len(held)}",
                "limit": 5}
    messages = []
    for index, url in enumerate(held):
        if url.lower().split("?")[0].endswith(IMAGE_SUFFIXES):
            messages.append({"type": "image", "originalContentUrl": url, "previewImageUrl": url})
        else:
            messages.append({"type": "file", "originalContentUrl": url, "fileName": url.rsplit("/", 1)[-1]})
        if caption and index == 0:
            # a caption is a text message beside the media rather than part of it, so it costs one of the five
            messages.append({"type": "text", "text": caption})
    if reply_to:
        messages[0]["quoteToken"] = str(reply_to)
    if len(messages) > 5:
        return {"sendable": False, "why": "the caption pushed this past the 5 message objects a request holds",
                "limit": 5}
    if reply_token:
        return {"sendable": True, "url": REPLY, "auth": f"Bearer {token}", "method": "POST",
                "body": {"replyToken": reply_token, "messages": messages},
                "means": "attachments answered inside the event's own window, which expires"}
    return {"sendable": True, "url": PUSH, "auth": f"Bearer {token}", "method": "POST",
            "body": {"to": user_id, "messages": messages},
            "means": "attachments pushed: line fetches each url itself, so they have to stay public"}
