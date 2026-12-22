"""googlechat: a chat app endpoint, where the reply is the response and the jwt is the door.

read from google's own sample (googleworkspace/google-chat-samples, python/basic-app): a chat app is a
url google posts to, the body says what happened, and the reply is the body of the response. that last
part is why this lane is short. there is no second call, no token to mint for the reply, and no order
to get wrong, so the answer goes back on the same connection that asked.

the door is a google-signed jwt with this app's audience, and the sample is explicit that the issuer is
`chat@system.gserviceaccount.com`. verifying one needs rsa, which this tree does not vendor, so the
check is delegated to google-auth when it is installed and the lane refuses by name when it is not.
a lane that cannot verify its caller is not open, it is a url anyone can post to.
"""
import json
import os

from comms import envelope, media

LANE = {
    "name": "googlechat", "folder": "googlechat",
    "carrier": "google chat app (http endpoint, google-signed jwt)",
    "intake": "bearer jwt checked against google's issuer -> one envelope, and the reply is the response",
    "relay": "chat api spaces.messages.create, or the response to the event itself",
    "gate": ("GOOGLE_CHAT_AUDIENCE", "GOOGLE_CHAT_ACCESS_TOKEN"),
    "media": "wired: message.attachment[{contentType,downloadUri}], named from the chat api's message resource",
    "state": "built",
    "evidence": "the event shapes, the issuer and the response-as-reply come from google's own sample "
                "(googleworkspace/google-chat-samples python/basic-app), and the suite drives a message, a "
                "refused token, an unadopted room and a bot; no real event has arrived",
}

ISSUER = "chat@system.gserviceaccount.com"
REFUSED = {
    "room": "a google chat room is a group, so it is adopted by name in GOOGLE_CHAT_ALLOWED_SPACES "
            "rather than answered because somebody added the app",
    "bot": "a message from another bot is not a person asking",
    "stranger": "that google account is not in GOOGLE_CHAT_ALLOWED_USERS, which is unset by default and "
                "therefore allows nobody",
}


def _header(headers, name):
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return ""


def _google_checker():
    """google-auth when it is here, and a named refusal when it is not: the tree does not vendor rsa."""
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token
    except Exception:
        return None

    def check(token, audience):
        return id_token.verify_oauth2_token(token, google_requests.Request(), audience)

    return check


def verify(headers, env=None, checker=None):
    """the bearer is a google-signed jwt for this audience. a token we cannot check is not a token."""
    env = env if env is not None else os.environ
    audience = env.get("GOOGLE_CHAT_AUDIENCE", "")
    if not audience:
        return False, "GOOGLE_CHAT_AUDIENCE unset: the lane is closed, not open"
    got = str(_header(headers, "authorization") or "")
    if not got.lower().startswith("bearer "):
        return False, "no bearer token: google sends a jwt in authorization"
    token = got[7:].strip()
    if not token:
        return False, "empty bearer token"
    check = checker or _google_checker()
    if check is None:
        return False, ("the jwt check needs google-auth, which this tree does not vendor: install it, or end "
                       "google's post at a proxy that verifies and forwards the body")
    try:
        claims = check(token, audience)
    except Exception as refused:
        return False, f"the token did not verify: {refused}"
    issuer = str((claims or {}).get("iss") or "")
    if issuer != ISSUER:
        return False, f"the token was not issued by {ISSUER}: {issuer or 'no issuer'}"
    return True, "ok"


def allowed_users(env=None):
    env = env if env is not None else os.environ
    return {u.strip() for u in str(env.get("GOOGLE_CHAT_ALLOWED_USERS", "")).split(",") if u.strip()}


def adopted_spaces(env=None):
    env = env if env is not None else os.environ
    return {s.strip() for s in str(env.get("GOOGLE_CHAT_ALLOWED_SPACES", "")).split(",") if s.strip()}


def _media(message):
    """an attachment is named by its downloadUri, which needs the app's own token to open."""
    out = []
    for held in (message.get("attachment") or message.get("attachments") or []):
        url = held.get("downloadUri") or held.get("thumbnailUri")
        name = held.get("contentName") or held.get("name")
        mime = held.get("contentType")
        if not (url or name):
            continue
        out.append(media.part(media.kind_for(mime, name), url=url, mime=mime, name=name, auth="chat api token"))
    return media.parts(out)


def handle(raw_body, headers, env=None, checker=None):
    """401 for a token that does not verify, 200 with the answer for a person, and a room only by adoption."""
    env = env if env is not None else os.environ
    ok, why = verify(headers, env, checker=checker)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        event = json.loads(raw_body or "{}")
    except (TypeError, ValueError):
        return {"status": 400, "body": {"error": "not json"}}
    kind = str(event.get("type") or "").upper()
    space = event.get("space") or {}
    space_name = str(space.get("name") or "")
    label = str(space.get("displayName") or space_name)
    if kind == "ADDED_TO_SPACE":
        return {"status": 200, "body": {"text": f"hello in {label}"}}
    if kind != "MESSAGE":
        # removed, or a card press this lane does not claim: answered with an empty response rather than
        # an error, because google reads an error as the app being broken
        return {"status": 200, "body": {}}
    message = event.get("message") or {}
    sender = ((message.get("sender") or {}).get("name")
              or (event.get("user") or {}).get("name") or "")
    if str((message.get("sender") or {}).get("type") or "").upper() == "BOT":
        return {"status": 200, "body": {"dropped": REFUSED["bot"]}}
    direct = str(space.get("spaceType") or space.get("type") or "").upper() in ("DM", "DIRECT_MESSAGE")
    if not direct and space_name not in adopted_spaces(env):
        return {"status": 200, "body": {"dropped": REFUSED["room"], "space": space_name}}
    allowed = allowed_users(env)
    if allowed and sender not in allowed:
        return {"status": 200, "body": {"dropped": REFUSED["stranger"], "sender": sender}}
    entry = envelope.envelope(
        "googlechat", id=message.get("name") or "",
        sender=sender, recipient=space_name,
        subject=label, body=message.get("argumentText") or message.get("text") or "",
        media=_media(message), at=event.get("eventTime"),
        thread=space_name, reply_to=_quoted(message) or (message.get("thread") or {}).get("name"))
    return {"status": 200, "envelope": entry,
            "answer": {"text": "", "actionResponse": {"type": "NEW_MESSAGE"}}}


def _quoted(message):
    """the message this one answers, when chat says which. an empty string is "no quote", not a thread."""
    held = (message or {}).get("quotedMessageMetadata") or {}
    meta = held.get("messageMetadata") or {}
    return str(meta.get("name") or "")


def reply_plan(space, text, env=None, thread=None, reply_to=None):
    """the outbound leg: an asynchronous message as the app, which needs its own access token."""
    env = env if env is not None else os.environ
    token = env.get("GOOGLE_CHAT_ACCESS_TOKEN", "")
    if not token:
        return {"sendable": False, "why": "GOOGLE_CHAT_ACCESS_TOKEN unset: the response half needs the app's own token"}
    if not str(space or "").strip().startswith("spaces/"):
        return {"sendable": False, "why": f"a chat space is named spaces/... and {space!r} is not one"}
    return {"sendable": True, "url": f"https://chat.googleapis.com/v1/spaces/{space}/messages",
            "method": "POST", "headers": {"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token}"},
            "body": {"text": text, **_reply_body(thread, reply_to)},
            "means": "the app speaks in the space it was added to, as itself"}

REPLY_OPTION = "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD"


def _reply_body(thread=None, reply_to=None):
    """a thread and a quote, in the shape spaces.messages.create takes them.

    chat replies into a thread rather than at a message: `thread.name` says which, and messageReplyOption says
    what to do when that thread is gone, which is start a new one rather than fail the send.
    """
    body = {}
    name = str(thread or reply_to or "").strip()
    if name:
        body["thread"] = {"name": name}
        body["messageReplyOption"] = REPLY_OPTION
    return body


def media_plan(space, urls, caption="", env=None, thread=None):
    """an attachment is uploaded first and then named by the token that upload returned.

    that is two requests with bytes in the first one, and this mouth carries one request with a url, so the
    honest answer is a refusal that names the step rather than a message claiming a file nobody uploaded.
    a drive file is the one attachment that needs no upload, and that is the shape this accepts.
    """
    env = env if env is not None else os.environ
    token = env.get("GOOGLE_CHAT_ACCESS_TOKEN", "")
    if not token:
        return {"sendable": False, "why": "GOOGLE_CHAT_ACCESS_TOKEN unset: the response half needs the app's own token"}
    held = [str(u).strip() for u in (urls or []) if str(u or "").strip()]
    if not held:
        return {"sendable": False, "why": "no attachment to send: a media plan with no url is a text message"}
    if not str(space or "").strip().startswith("spaces/"):
        return {"sendable": False, "why": f"a chat space is named spaces/... and {space!r} is not one"}
    drive = [u for u in held if str(u).startswith("drive:")]
    if len(drive) != len(held):
        return {"sendable": False,
                "why": "the chat api uploads bytes to spaces/{space}/attachments before it names one, and this "
                       "mouth carries a single request, so a url here would be a message about a file it never sent",
                "needs": "a drive file id, written drive:<id>, or two requests"}
    attachments = [{"driveDataRef": {"driveFileId": u.split(":", 1)[1]}} for u in drive]
    return {"sendable": True, "url": f"https://chat.googleapis.com/v1/spaces/{space}/messages",
            "method": "POST",
            "headers": {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            "body": {"text": caption or "", "attachment": attachments, **_reply_body(thread)},
            "means": "a drive file rides along by reference, which is the one attachment chat accepts without an upload"}
