"""messenger: the facebook page webhook, signed with the app secret, replied to as the page.

read from meta's own sample code (fbsamples/messenger-platform-samples, node/app.js) rather than from a
docs page, because the docs pages did not render for this tree: the hub handshake echoes `hub.challenge`
in plaintext when `hub.verify_token` matches, a post is `{object: "page", entry: [{messaging: [...]}]}`,
each event carries `sender.id` (a page-scoped psid, not a person's id anywhere else), an echo of the
page's own message is flagged `is_echo`, and a reply is a post to the graph send api with
`{recipient: {id}, message: {text}}`.

the sample signs with `x-hub-signature`, sha1 over the raw body. meta later added
`x-hub-signature-256`, so both are accepted and sha256 wins when both are present: a page that has been
migrated should not be trusted on the weaker header alone.
"""
import hashlib
import hmac
import json
import os

from comms import envelope, media

LANE = {
    "name": "messenger", "folder": "messenger",
    "carrier": "facebook messenger platform (page webhook, graph send api)",
    "intake": "x-hub-signature-256 or sha1 over the raw body -> one envelope per page event",
    "relay": "graph me/messages as the page, inside the standard 24 hour window",
    "gate": ("MESSENGER_APP_SECRET", "MESSENGER_VERIFY_TOKEN", "MESSENGER_PAGE_TOKEN"),
    "media": "wired: message.attachments[{type,payload.url}], which meta hosts and we only name",
    "state": "built",
    "evidence": "the handshake, the page entry shape, the psid, is_echo, attachments and the send body come "
                "from meta's own sample code (fbsamples/messenger-platform-samples node/app.js); meta's docs "
                "pages did not render for this tree; no real event has arrived",
}

GRAPH = "https://graph.facebook.com/v21.0/me/messages"
REFUSED = {
    "echo": "an echo is the page's own message coming back, so answering it is talking to yourself",
    "object": "a post that is not a page event is somebody else's webhook pointed at this url",
    "batch": "a post can carry several page events and this catcher stores one envelope per post",
}


def _header(headers, name):
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return ""


def _hmac(secret, raw, algo):
    return hmac.new(secret.encode(), raw or b"", algo).hexdigest()


def verify(raw_body, headers, env=None):
    """sha256 when meta sends it, sha1 when it does not, and never a comparison that leaks by timing."""
    env = env if env is not None else os.environ
    secret = env.get("MESSENGER_APP_SECRET", "")
    if not secret:
        return False, "MESSENGER_APP_SECRET unset: the lane is closed, not open"
    if isinstance(raw_body, str):
        raw_body = raw_body.encode()
    strong = str(_header(headers, "x-hub-signature-256") or "")
    weak = str(_header(headers, "x-hub-signature") or "")
    if strong:
        said = strong.split("=", 1)[-1].strip()
        if not hmac.compare_digest(said, _hmac(secret, raw_body, hashlib.sha256)):
            return False, "bad x-hub-signature-256"
        return True, "sha256"
    if weak:
        said = weak.split("=", 1)[1].strip() if "=" in weak else weak.strip()
        if not hmac.compare_digest(said, _hmac(secret, raw_body, hashlib.sha1)):
            return False, "bad x-hub-signature"
        return True, "sha1"
    return False, "no x-hub-signature-256 and no x-hub-signature"


def verify_url(query=None, env=None):
    """the one GET this lane answers: meta checks the url before it will deliver anything."""
    env = env if env is not None else os.environ
    query = query or {}
    wanted = env.get("MESSENGER_VERIFY_TOKEN", "")
    if not wanted:
        return {"status": 403, "body": {"error": "MESSENGER_VERIFY_TOKEN unset: the handshake is closed"}}
    if str(query.get("hub.mode") or "") != "subscribe":
        return {"status": 400, "body": {"error": "hub.mode is not subscribe"}}
    got = str(query.get("hub.verify_token") or "")
    if not got or not hmac.compare_digest(got, wanted):
        return {"status": 403, "body": {"error": "hub.verify_token does not match"}}
    challenge = str(query.get("hub.challenge") or "")
    if not challenge:
        return {"status": 400, "body": {"error": "no hub.challenge to echo"}}
    return {"status": 200, "plain": challenge}


KINDS = {"image": "photo", "video": "video", "audio": "audio", "file": "file"}


def _media(message):
    out = []
    for held in (message.get("attachments") or []):
        payload = held.get("payload") or {}
        url = payload.get("url")
        name = payload.get("title")
        if not (url or name):
            continue
        said = KINDS.get(str(held.get("type") or "").lower())
        out.append(media.part(media.kind_for(None, name, said=said), url=url, name=name,
                              auth="meta hosts it, and the url expires"))
    return media.parts(out)


def _events(payload):
    """meta batches: one post can carry several page events, and each one is a message or an echo."""
    for entry in (payload.get("entry") or []):
        page = str(entry.get("id") or "")
        for event in (entry.get("messaging") or entry.get("standby") or []):
            yield page, event


def handle(raw_body, headers, env=None):
    """401 for a bad signature, 200 for a person, and the psid is the thread because that is what meta answers to."""
    env = env if env is not None else os.environ
    ok, how = verify(raw_body, headers, env)
    if not ok:
        return {"status": 401, "body": {"error": how}}
    try:
        payload = json.loads(raw_body or "{}")
    except (TypeError, ValueError):
        return {"status": 400, "body": {"error": "not json"}}
    if str(payload.get("object") or "") != "page":
        return {"status": 400, "body": {"error": REFUSED["object"]}}
    shaped, seen = None, 0
    for page, event in _events(payload):
        message = event.get("message") or {}
        if message.get("is_echo"):
            continue
        psid = str((event.get("sender") or {}).get("id") or "")
        if not psid:
            continue
        body = message.get("text") or ""
        held = _media(message)
        if not body and not held:
            continue
        seen += 1
        if shaped is not None:
            continue
        shaped = envelope.envelope(
            "messenger", id=str(message.get("mid") or ""),
            sender=psid, recipient=page, subject=None, body=body, media=held,
            at=event.get("timestamp"), thread=psid,
            reply_to=str((message.get("reply_to") or {}).get("mid") or ""))
    if shaped is None:
        return {"status": 200, "body": {"dropped": REFUSED["echo"]}}
    said = {"status": 200, "body": {"ok": True, "envelope": shaped}}
    if seen > 1:
        said["body"]["also"] = seen - 1
        said["body"]["note"] = REFUSED["batch"]
    return said


def reply_plan(psid, text, env=None, reply_to=None):
    """the page answers the psid it was given, inside the standard window."""
    env = env if env is not None else os.environ
    token = env.get("MESSENGER_PAGE_TOKEN", "")
    if not token:
        return {"sendable": False, "why": "MESSENGER_PAGE_TOKEN unset: the page cannot answer as itself"}
    if not str(psid or "").strip():
        return {"sendable": False, "why": "no psid to answer: messenger replies to the sender id the event carried"}
    return {"sendable": True, "url": GRAPH, "method": "POST",
            "headers": {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            "body": {"recipient": {"id": str(psid)}, "messaging_type": "RESPONSE",
                     "message": {"text": text, **_reply_to(reply_to)}},
            "means": "the page answers the person who wrote to it, within the standard 24 hour window"}

ATTACHMENT_KINDS = {"image": "photo", "video": "video", "audio": "audio", "file": "file"}


def _reply_to(mid=None):
    """meta quotes by mid, which is the id the inbound message carried."""
    said = str(mid or "").strip()
    return {"reply_to": {"mid": said}} if said else {}


def media_plan(psid, urls, caption="", env=None, reply_to=None):
    """one attachment per message is meta's rule, so several attachments are several sends.

    the send api takes a single `attachment` object, so a plan for three pictures is not one request and this
    refuses rather than sending the first and reporting a success that covered a third of what was asked.
    """
    env = env if env is not None else os.environ
    token = env.get("MESSENGER_PAGE_TOKEN", "")
    if not token:
        return {"sendable": False, "why": "MESSENGER_PAGE_TOKEN unset: the page cannot answer as itself"}
    if not str(psid or "").strip():
        return {"sendable": False, "why": "no psid to answer: messenger replies to the sender id the event carried"}
    held = [str(u).strip() for u in (urls or []) if str(u or "").strip()]
    if not held:
        return {"sendable": False, "why": "no attachment to send: a media plan with no url is a text message"}
    if len(held) > 1:
        return {"sendable": False,
                "why": f"the send api takes one attachment per message, so {len(held)} attachments is "
                       f"{len(held)} sends and this mouth carries one",
                "needs": "send them one at a time, in order, so the conversation reads as it was meant"}
    url = held[0]
    said = str(url).lower().split("?")[0]
    kind = "image" if said.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")) else (
        "video" if said.endswith((".mp4", ".mov", ".webm")) else "file")
    return {"sendable": True, "url": GRAPH, "method": "POST",
            "headers": {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            "body": {"recipient": {"id": str(psid)}, "messaging_type": "RESPONSE",
                     "message": {"attachment": {"type": kind, "payload": {"url": url, "is_reusable": True}},
                                 **_reply_to(reply_to)}},
            "means": "the page sends meta a url it fetches itself, inside the standard 24 hour window"}
