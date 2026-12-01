"""viber: a bot api that authenticates us and does not authenticate itself.

viber is the lane where the direction of trust is asymmetric, and saying so is the whole point of this file.
outbound, every call carries X-Viber-Auth-Token, so viber knows it is us. inbound, a callback carries no
signature at all: the carrier's documentation offers no hmac, no shared header, nothing over the body. a lane
that described itself as "verified callbacks" would be lying.

so this lane does the two things it can. it requires an unguessable path secret that only the webhook url knows,
and it names the residual risk rather than hiding it: anybody who learns that url can post a fake message, which
is why the sender whitelist is the second lock and not a formality.

read from developers.viber.com on 2026-11-30: set_webhook for the callback registration, send_message for the
reply, and the callback event objects. one fact worth carrying forward: since february 2024 viber bots can only
be created on commercial terms, so this lane has a signup conversation in front of it that line and telegram do
not.
"""
import hmac
import json
import os

from comms import media

SEND = "https://chatapi.viber.com/pa/send_message"
SET_WEBHOOK = "https://chatapi.viber.com/pa/set_webhook"

LANE = {
    "name": "viber", "folder": "viber",
    "carrier": "viber rest bot api (unsigned callback, auth token on every send)",
    "intake": "path secret plus a sender whitelist -> one envelope per message callback",
    "relay": "send_message, one subscriber at a time",
    "gate": ("VIBER_AUTH_TOKEN", "VIBER_WEBHOOK_SECRET"),
    "media": "wired",
    "state": "built",
    "evidence": "the send path, the callback shape and the whitelist are here, read from the carrier's own page "
                "on 2026-11-30, and the suite drives a message, a stranger and a bad path secret; no real "
                "callback has arrived",
}


def _header(headers, name):
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return ""


def verify(headers, path="", env=None):
    """viber does not sign a callback, so this checks the only secret in the exchange: ours, in the path."""
    env = env if env is not None else os.environ
    if not env.get("VIBER_AUTH_TOKEN"):
        return False, "VIBER_AUTH_TOKEN unset: the lane is closed, not open"
    secret = env.get("VIBER_WEBHOOK_SECRET", "")
    if not secret:
        return False, "VIBER_WEBHOOK_SECRET unset: an unsigned callback with no path secret is an open door"
    if not hmac.compare_digest(str(path or ""), secret):
        return False, "path secret does not match: this callback did not come to the url we registered"
    return True, "ok (viber signs nothing, so this is a door and not a signature)"


def allowed_users(env=None):
    env = env if env is not None else os.environ
    return {u.strip() for u in (env.get("VIBER_ALLOWED_USERS") or "").split(",") if u.strip()}


def _media(message):
    """viber hands a url, and the part keeps it as it came."""
    kind = {"picture": "photo", "video": "video", "file": "file", "sticker": "sticker"}
    said = kind.get(message.get("type"))
    if not said:
        return None
    return media.parts([media.part(said, url=message.get("media"), name=message.get("file_name"),
                                   size=message.get("size"))])


def normalize(callback):
    """one callback -> the umbrella's envelope, or a refusal with its reason."""
    event = (callback or {}).get("event")
    if not event:
        return {"ok": False, "why": "no event in this callback"}
    if event != "message":
        return {"ok": False, "why": f"event {event} is intake too, just not a message"}
    sender = (callback or {}).get("sender") or {}
    message = (callback or {}).get("message") or {}
    held = _media(message)
    body = message.get("text") or ""
    return {"ok": True, "envelope": {
        "id": f"viber:{callback.get('message_token')}",
        "channel": "viber",
        "direction": "in",
        "sender": sender.get("id") or "",
        "recipient": "bot",
        "subject": "",
        "body": body,
        "media": held,
        "at": callback.get("timestamp"),
        "thread": sender.get("id") or "",
        "reply_to": "",
        "raw": callback,
    }}


def handle(raw_body, headers, env=None, path=""):
    """401 for a wrong path secret, 403 for a stranger, 200 for a subscriber who asked."""
    env = env if env is not None else os.environ
    ok, why = verify(headers, path, env)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        callback = json.loads(raw_body or "{}")
    except json.JSONDecodeError:
        return {"status": 400, "body": {"error": "not json"}}
    if callback.get("event") == "webhook":
        return {"status": 200, "body": {"ok": True, "means": "the availability probe viber sends when a webhook is set"}}
    shaped = normalize(callback)
    if not shaped["ok"]:
        return {"status": 200, "body": {"ok": True, "means": shaped["why"]}}
    if shaped["envelope"]["sender"] not in allowed_users(env):
        return {"status": 403, "body": {"error": "user not whitelisted", "user": shaped["envelope"]["sender"]}}
    return {"status": 200, "body": {"ok": True, "envelope": shaped["envelope"]}}


def reply_plan(user_id, text, env=None):
    """one call, one token in a header, and the name and avatar a subscriber will see."""
    env = env if env is not None else os.environ
    token = env.get("VIBER_AUTH_TOKEN")
    if not token:
        return {"sendable": False, "why": "VIBER_AUTH_TOKEN unset"}
    if not str(user_id or "").strip():
        return {"sendable": False, "why": "a viber send needs a subscriber id, and there is no api to fetch one"}
    return {"sendable": True, "url": SEND, "method": "POST", "header": ("X-Viber-Auth-Token", token),
            "body": {"receiver": user_id, "type": "text", "text": text,
                     "sender": {"name": env.get("VIBER_BOT_NAME") or "agent"}},
            "means": "only a subscriber can be messaged, and the subscriber id comes from their own first message"}


def webhook_plan(url, env=None):
    """the registration call, because a webhook that was never set is a lane that will never hear anything."""
    env = env if env is not None else os.environ
    token = env.get("VIBER_AUTH_TOKEN")
    if not token:
        return {"sendable": False, "why": "VIBER_AUTH_TOKEN unset"}
    if not str(url or "").startswith("https://"):
        return {"sendable": False, "why": "viber refuses a webhook that is not https with a trusted certificate"}
    return {"sendable": True, "url": SET_WEBHOOK, "method": "POST", "header": ("X-Viber-Auth-Token", token),
            "body": {"url": url, "send_name": True, "send_photo": True},
            "means": "viber answers status 0 for ok, and probes the url before it takes it"}
