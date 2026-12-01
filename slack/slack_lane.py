"""slack: the events api, signed with the same v0 scheme as imessage."""
import os

from comms import gates, media

LANE = {
    "name": "slack", "folder": "slack",
    "carrier": "slack events api (http webhook)",
    "intake": "signed event -> one envelope",
    "relay": "chat.postMessage with a bot token",
    "gate": ("SLACK_SIGNING_SECRET",),
    "media": "wired",
    "state": "built",
    "evidence": "url verification is answered first, an event callback becomes one envelope, and the suite drives both through the catcher; no real event has arrived",
}


def verify(raw_body, headers, env=None):
    env = env if env is not None else os.environ
    return gates.slack(raw_body, headers, env.get("SLACK_SIGNING_SECRET", ""))


def _media(event):
    """slack hands a private url per file, and reading it needs the bot token, so the part says which."""
    out = []
    for item in event.get("files") or []:
        if not isinstance(item, dict):
            continue
        mime = item.get("mimetype")
        out.append(media.part(media.kind_for(mime, item.get("name")),
                              url=item.get("url_private_download") or item.get("url_private"),
                              mime=mime, name=item.get("name") or item.get("title"),
                              size=item.get("size"), id=item.get("id"), auth="bot token"))
    return media.parts(out)


def normalize(payload):
    """one slack event -> the umbrella's envelope, or a refusal that says what it is instead."""
    if not isinstance(payload, dict):
        return {"ok": False, "why": "not an object"}
    if payload.get("type") != "event_callback":
        return {"ok": False, "why": f"{payload.get('type') or 'no type'} is not an event callback"}
    event = payload.get("event") or {}
    kind = event.get("type")
    if kind != "message" or event.get("subtype"):
        said = kind or "no event"
        if event.get("subtype"):
            said += f" {event['subtype']}"
        return {"ok": False, "why": f"{said} is intake too, just not a message"}
    if event.get("bot_id"):
        return {"ok": False, "why": "a bot's own message: answering one is how a loop starts"}
    text = event.get("text") if isinstance(event.get("text"), str) else ""
    held = _media(event)
    if not text.strip() and not held:
        return {"ok": False, "why": "a message with no text and no file: a reaction or a join"}
    stamp = event.get("ts") or payload.get("event_time") or 0
    try:
        at = int(float(stamp))
    except (TypeError, ValueError):
        at = 0
    return {"ok": True, "envelope": {
        "id": f"slack-{payload.get('event_id') or stamp}",
        "channel": "slack",
        "direction": "in",
        "sender": event.get("user"),
        "recipient": event.get("channel"),
        "subject": None,
        "body": text.strip(),
        "media": held,
        "at": at,
        "thread": event.get("channel"),
        "reply_to": event.get("thread_ts"),
        "raw": payload,
    }}


def handle(raw_body, headers, env=None):
    """slack retries anything it does not get a 200 for, so the url check is answered first."""
    env = env if env is not None else os.environ
    ok, why = verify(raw_body, headers, env)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    if '"type":"url_verification"' in raw_body.replace(" ", ""):
        import json, re
        challenge = re.search(r'"challenge"\s*:\s*"([^"]*)"', raw_body)
        return {"status": 200, "body": {"challenge": challenge.group(1) if challenge else ""}}
    try:
        import json
        payload = json.loads(raw_body or "{}")
    except ValueError:
        return {"status": 400, "body": {"error": "not json"}}
    shaped = normalize(payload)
    if not shaped["ok"]:
        return {"status": 200, "body": {"ok": True, "means": shaped["why"]}}
    return {"status": 200, "body": {"ok": True, "envelope": shaped["envelope"]}}


def reply_plan(channel, text, env=None):
    env = env if env is not None else os.environ
    if not env.get("SLACK_BOT_TOKEN"):
        return {"sendable": False, "why": "SLACK_BOT_TOKEN unset"}
    return {"sendable": True, "channel": channel, "text": text, "method": "chat.postMessage"}
