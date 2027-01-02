"""one mouth: a lane and a target in, one request out, so replying does not mean learning thirteen apis.

intake was already one shape: every carrier normalises to the same envelope, and the catcher stores it.
the other direction was not. seven lanes hand back a plan, three of those plans are named methods rather
than urls, email wants smtp, and nothing turned any of it into a request. so a person replying to a
stored message had to read the lane, find the token, and build the call by hand.

this module is the missing half. it asks the lane for its own plan, because the lane is where the
carrier's rules live, and then normalises what comes back into one of four transports: an http request,
a provider rest call, an smtp message, or a refusal that names why this lane has no mouth.

nothing here sends by itself. `deliver` takes an opener, so the suite drives it without a network and
the command only sends when a human asks for `--live`.
"""
import inspect
import json
import os
import smtplib
import urllib.error
import urllib.request
from urllib.parse import urlparse

from comms import limits, media, registry

# args maps the lane's own parameter names onto the four things a mouth knows: who, what, and the two
# carriers that need a token or a subject. a value that is not one of those is passed as a literal.
MOUTHS = {
    "googlechat": {"plan": "reply_plan", "args": {"space": "to", "text": "text", "thread": "thread"},
                   "media": "media_plan",
                   "target": "a chat space named spaces/..., or a dm's space id"},
    "messenger": {"plan": "reply_plan", "args": {"psid": "to", "text": "text", "reply_to": "reply_to"},
                  "media": "media_plan",
                  "target": "the page-scoped psid the event carried, which is not a phone number"},
    "line": {"plan": "reply_plan", "args": {"user_id": "to", "text": "text", "reply_token": "token",
                                          "reply_to": "reply_to"},
             "media": "media_plan",
             "target": "a line user id, which is the thread on the way in"},
    "viber": {"plan": "reply_plan", "args": {"user_id": "to", "text": "text"},
              "target": "a subscriber id, and only a subscriber can be messaged"},
    "telegram": {"plan": "reply_plan", "args": {"chat_id": "to", "text": "text", "reply_to": "reply_to"},
                 "media": "media_plan",
                 "target": "a chat id, which is the thread on the way in"},
    "slack": {"plan": "reply_plan", "args": {"channel": "to", "text": "text"},
              "target": "a channel id, or a user id to open a direct message"},
    "discord": {"plan": "reply_plan", "args": {"channel_id": "to", "body": "text", "addressed": "addressed"},
                "target": "a channel id, and only one that addressed the agent"},
    "wechat": {"plan": "reply_plan", "args": {"text": "text"},
               "media": "media_plan", "image": False,
               "target": "no person: a wecom robot answers the room its webhook belongs to"},
    "kakaotalk": {"plan": "reply_plan", "args": {"text": "text", "callback_token": "token",
                                                 "image_url": "image", "alt_text": "alt"},
                  "target": "the callback token from the event, which dies in five minutes"},
    "email": {"plan": "relay_plan", "args": {"to": "to", "subject": "subject", "body": "text"},
              "target": "an address, and the lane relays it over smtp"},
    "whatsapp": {"plan": None, "args": {"chat_id": "to", "text": "text"}, "image": True,
                 "target": "a chat id on the session the human already uses"},
}

# a lane with no mouth says why, in the same spirit as route_why: the difference between "the carrier
# has no outbound message" and "nobody wired it" is the difference a reader needs.
MOUTH_WHY = {
    "imessage": "the provider's send endpoint is not written down in this tree: the webhook half was ported "
                "and the send half was not, so this lane plans with its creds and refuses to invent a url",
    "signal": "the mouth is the same signal-cli on the same device: `signal-cli -a <number> send <to> -m <text>`, "
              "run by the session that holds the linked device rather than posted from here",
    "meetings": "the mouth is the call itself: the agent speaks on the connection it already holds, so there is "
                "no message to post",
    "streaming": "the lane publishes, and a human presses go-live; a chat reply would be a bot talking in a room "
                 "it was not asked in",
}

REST = {
    "slack": {"url": "https://slack.com/api/chat.postMessage", "auth": ("Authorization", "Bearer {SLACK_BOT_TOKEN}")},
    "telegram": {"url": "https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"},
    "discord": {"url": "https://discord.com/api/v10/channels/{to}/messages",
                "auth": ("Authorization", "Bot {DISCORD_BOT_TOKEN}")},
}


_TAKES = {}


def _takes(lane, plan_name):
    """which parameter names a lane's own plan accepts, read from the signature rather than a second table."""
    if lane not in _TAKES:
        fn = getattr(registry._load(lane), plan_name, None)
        _TAKES[lane] = set(inspect.signature(fn).parameters) if fn else set()
    return _TAKES[lane]


def mouths():
    """the inventory: every lane, either its mouth or the reason it has none, and whether it takes a picture.

    the image flag is read from the plan's own signature rather than a second table, so a lane that learns to
    carry an image shows up here without anyone remembering to add it, and a lane that does not cannot be
    advertised as if it did.
    """
    rows = {}
    for name in registry.folders():
        if name in MOUTH_WHY:
            rows[name] = {"mouth": False, "why": MOUTH_WHY[name], "image": False}
        elif name in MOUTHS:
            row = MOUTHS[name]
            if "image" in row:
                carries = bool(row["image"])
            elif row.get("media"):
                # a lane with its own media plan carries an attachment; wechat overrides this to False because
                # its plan exists to say what the robot will not accept
                carries = True
            else:
                carries = bool(row["plan"]) and "image_url" in _takes(name, row["plan"])
            rows[name] = {"mouth": True, "target": row["target"], "image": carries}
        else:
            rows[name] = {"mouth": False, "why": "no mouth and no reason: this lane is unwired outbound",
                          "image": False}
    return rows


def _fill(text, env):
    """`{NAME}` becomes the env value, and an unset one becomes the empty string so the url is visibly wrong."""
    for key, value in (env or {}).items():
        text = text.replace("{" + key + "}", str(value))
    return text


MEDIA_ALIASES = {"to": ("to", "chat_id", "user_id", "psid", "space"),
                 "images": ("images", "urls", "files"),
                 "text": ("text", "caption"),
                 "token": ("token", "reply_token"),
                 "reply_to": ("reply_to",),
                 "thread": ("thread",)}


def _from_context(name, context):
    """what a lane's own argument name means, read from the four things a mouth knows."""
    for source, names in MEDIA_ALIASES.items():
        if name in names and source in context:
            return True, context[source]
    return (True, context[name]) if name in context else (False, None)


def _filtered(fn, context):
    """call a lane's own function with the names it declares, so five media plans share one caller.

    each lane names the same four things differently (chat_id, user_id, psid, space), and the aliases above
    are the only place that difference lives. a parameter the table does not know is passed as itself, which
    is how env and caption arrive without an entry.
    """
    params = inspect.signature(fn).parameters
    kwargs = {}
    for name, param in params.items():
        found, value = _from_context(name, context)
        if found:
            kwargs[name] = value
        elif param.default is inspect.Parameter.empty and name != "env":
            return {"sendable": False, "why": f"the plan wants {name} and this caller has no value for it"}
    return fn(**kwargs)


def _ask(lane, row, context, env):
    module = registry._load(lane)
    fn = getattr(module, row["plan"], None)
    if fn is None:
        return {"sendable": False, "why": f"{lane} names {row['plan']} and its module has no such function"}
    kwargs = {}
    for name, source in row["args"].items():
        kwargs[name] = context.get(source, source) if isinstance(source, str) else source
    return fn(env=env, **kwargs)


# waha takes a file either as bytes or as a url it fetches itself (RemoteFile, and its mimetype is required
# rather than guessed by the server). so an image plan is a url plus the two facts waha will not infer.
MIME_BY_SUFFIX = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
    ".webp": "image/webp", ".heic": "image/heic", ".mp4": "video/mp4", ".mov": "video/quicktime",
    ".ogg": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
    ".pdf": "application/pdf", ".txt": "text/plain", ".csv": "text/csv", ".zip": "application/zip",
}


def _suffix(url):
    path = urlparse(str(url or "")).path
    return ("." + path.rsplit(".", 1)[-1].lower()) if "." in path.rsplit("/", 1)[-1] else ""


def _whatsapp(context, env):
    base = str(env.get("WAHA_URL") or "").rstrip("/")
    if not base:
        return {"sendable": False,
                "why": "WAHA_URL unset: waha is self-hosted, so the mouth needs the session's own base url"}
    headers = {"Content-Type": "application/json"}
    if env.get("WAHA_API_KEY"):
        headers["X-Api-Key"] = env["WAHA_API_KEY"]
    session = env.get("WAHA_SESSION") or "default"
    image = str(context.get("image") or "").strip()
    if not image:
        return {"sendable": True, "url": f"{base}/api/sendText", "method": "POST", "headers": headers,
                "body": {"chatId": context.get("to"), "text": context.get("text"), "session": session},
                "means": "a reply leaves from the account the human already uses, so it reads like them"}
    ok, why = media.fetchable(image, who="waha")
    if not ok:
        return {"sendable": False, "why": why}
    mime = MIME_BY_SUFFIX.get(_suffix(image))
    if not mime:
        return {"sendable": False,
                "why": f"waha needs a mimetype for a remote file and \"{image}\" does not say one: give the url a "
                       "suffix, or the picture arrives as an unknown document"}
    body = {"chatId": context.get("to"), "session": session,
            "file": {"url": image, "mimetype": mime, "filename": urlparse(image).path.rsplit("/", 1)[-1]},
            "caption": context.get("text") or ""}
    return {"sendable": True, "url": f"{base}/api/sendImage" if mime.startswith("image/")
            else f"{base}/api/sendFile", "method": "POST", "headers": headers, "body": body,
            "means": "waha fetches the url from its own network and posts the picture as one bubble with the caption"}


def react(lane, to, message_id, emoji, env=None):
    """a reaction is not a reply: it names a stored message and changes nothing about the words.

    only whatsapp is here, because only whatsapp's api was read: PUT /api/reaction takes the chat, the
    message and the emoji, and an empty emoji removes the reaction that is there.
    """
    env = env if env is not None else os.environ
    lane = str(lane or "").strip().lower()
    if lane != "whatsapp":
        return {"sendable": False, "lane": lane,
                "why": f"no reaction api was read for {lane}, and this tree does not invent endpoints"}
    base = str(env.get("WAHA_URL") or "").rstrip("/")
    if not base:
        return {"sendable": False, "lane": lane, "why": "WAHA_URL unset: the mouth needs the session's own base url"}
    if not str(message_id or "").strip():
        return {"sendable": False, "lane": lane, "why": "a reaction names a message, and none was given"}
    headers = {"Content-Type": "application/json"}
    if env.get("WAHA_API_KEY"):
        headers["X-Api-Key"] = env["WAHA_API_KEY"]
    return {"sendable": True, "lane": lane, "transport": "http", "method": "PUT",
            "url": f"{base}/api/reaction", "headers": headers,
            "body": {"session": env.get("WAHA_SESSION") or "default", "chatId": to,
                     "messageId": message_id, "reaction": emoji or ""},
            "means": "an empty emoji takes the reaction off again, which is the same call"}


# a vcard is a text file with rules, and the rules matter because the fields are the person's: a comma, a
# semicolon or a line break in a name ends the property and starts another, so a name carrying a newline can
# forge a second card. that is why the escaping is here rather than left to whoever writes the caller.
VCARD_ESCAPE = (("\\", "\\\\"), (",", "\\,"), (";", "\\;"))


def vcard(contact):
    """one person as a vcard 3.0, from the fields the card actually holds, or the reason it cannot be built."""
    held = contact if isinstance(contact, dict) else {}
    name = str(held.get("name") or held.get("full_name") or held.get("fullName") or "").strip()
    if not name:
        return {"ok": False, "why": "a contact card with no name is a number with a save button"}
    if "\n" in name or "\r" in name:
        return {"ok": False,
                "why": ("a name carrying a line break ends the property and can forge a second card, so it is "
                        "refused rather than escaped: nothing legitimate arrives with a newline in a name")}
    phones = [str(p).strip() for p in (held.get("phones") or ([held["phone"]] if held.get("phone") else []))]
    emails = [str(e).strip() for e in (held.get("emails") or ([held["email"]] if held.get("email") else []))]
    phones = [p for p in phones if p]
    emails = [e for e in emails if e]
    if not phones and not emails:
        return {"ok": False, "why": "a card with no number and no address is a name nobody can reach"}
    org = str(held.get("org") or held.get("organization") or "").strip()
    lines = ["BEGIN:VCARD", "VERSION:3.0", f"FN:{_escape(name)}"]
    if org:
        lines.append(f"ORG:{_escape(org)}")
    for number in phones:
        digits = "".join(ch for ch in number if ch.isdigit())
        # waha's own example carries waid=<digits>:<number as typed>, and the waid is what makes the card
        # offer "message" instead of only "call"
        lines.append(f"TEL;type=CELL;type=VOICE;waid={digits}:{_escape(number)}" if digits
                     else f"TEL;type=VOICE:{_escape(number)}")
    for address in emails:
        lines.append(f"EMAIL;type=INTERNET:{_escape(address)}")
    lines.append("END:VCARD")
    return {"ok": True, "vcard": "\r\n".join(lines), "lines": len(lines),
            "means": ("crlf, because that is what the format says and what every client parses; the waid on a "
                      "tel line is what gives the recipient a message button rather than only a call button")}


def _escape(value):
    """backslash first, or escaping the comma doubles the backslash it just added."""
    out = str(value or "")
    for bad, good in VCARD_ESCAPE:
        out = out.replace(bad, good)
    return out


def share_contact(lane, to, contact, env=None, reply_to=None):
    """a card is a message about somebody else: it goes out as a card, not as their details in a paragraph.

    only whatsapp is here, because only whatsapp's api was read: POST /api/sendContactVcard takes the chat and
    a list of contacts, each either a vcard string or the fields to build one from, read off waha's own
    chatting.dto.ts rather than guessed. photon's SendContact would be the second route and is not wired,
    because that is a different transport and this module builds one request at a time.
    """
    env = env if env is not None else os.environ
    lane = str(lane or "").strip().lower()
    if lane != "whatsapp":
        return {"sendable": False, "lane": lane,
                "why": f"no contact-card api was read for {lane}, and this tree does not invent endpoints"}
    base = str(env.get("WAHA_URL") or "").rstrip("/")
    if not base:
        return {"sendable": False, "lane": lane, "why": "WAHA_URL unset: the mouth needs the session's own base url"}
    if not str(to or "").strip():
        return {"sendable": False, "lane": lane, "why": "a card needs a chat to arrive in, and none was given"}
    built = vcard(contact)
    if not built["ok"]:
        return {"sendable": False, "lane": lane, "why": built["why"]}
    headers = {"Content-Type": "application/json"}
    if env.get("WAHA_API_KEY"):
        headers["X-Api-Key"] = env["WAHA_API_KEY"]
    body = {"session": env.get("WAHA_SESSION") or "default", "chatId": to,
            "contacts": [{"vcard": built["vcard"]}]}
    if reply_to:
        body["reply_to"] = reply_to
    return {"sendable": True, "lane": lane, "transport": "http", "method": "POST",
            "url": f"{base}/api/sendContactVcard", "headers": headers, "body": body,
            "means": ("the card is about somebody else: the number inside it is theirs, not this line's, and "
                      "what the recipient saves is their copy of that person")}


def share_location(lane, to, latitude, longitude, title, env=None, reply_to=None):
    """a pin is a message about a place, and the coordinates are the message.

    only whatsapp is here, because only whatsapp's api was read: POST /api/sendLocation takes the chat, a
    latitude, a longitude and a title, and the title is not optional in WAHA's own dto, which is why this
    refuses a pin without one instead of sending a nameless dot on a map.

    nothing here reads a device's position. a location sent from this module is one somebody typed, which is
    the difference between "here is the shop" and "here is the phone".
    """
    env = env if env is not None else os.environ
    lane = str(lane or "").strip().lower()
    if lane != "whatsapp":
        return {"sendable": False, "lane": lane,
                "why": f"no location api was read for {lane}, and this tree does not invent endpoints"}
    base = str(env.get("WAHA_URL") or "").rstrip("/")
    if not base:
        return {"sendable": False, "lane": lane, "why": "WAHA_URL unset: the mouth needs the session's own base url"}
    if not str(to or "").strip():
        return {"sendable": False, "lane": lane, "why": "a pin needs a chat to arrive in, and none was given"}
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        return {"sendable": False, "lane": lane,
                "why": "a pin is two numbers: latitude and longitude, and one of them is not a number"}
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return {"sendable": False, "lane": lane,
                "why": "outside the globe: latitude is -90 to 90 and longitude is -180 to 180",
                "got": {"latitude": lat, "longitude": lon}}
    name = str(title or "").strip()
    if not name:
        return {"sendable": False, "lane": lane,
                "why": "waha's sendLocation has no optional title, and a nameless dot is not a place"}
    headers = {"Content-Type": "application/json"}
    if env.get("WAHA_API_KEY"):
        headers["X-Api-Key"] = env["WAHA_API_KEY"]
    body = {"session": env.get("WAHA_SESSION") or "default", "chatId": to,
            "latitude": lat, "longitude": lon, "title": name}
    if reply_to:
        body["reply_to"] = reply_to
    return {"sendable": True, "lane": lane, "transport": "http", "method": "POST",
            "url": f"{base}/api/sendLocation", "headers": headers, "body": body,
            "means": ("a place somebody typed, not a device's position: nothing in this tree reads a phone's "
                      "gps, and the title is what the recipient sees before they tap the pin")}


def plan(lane, to=None, text="", env=None, token=None, subject="", addressed=False, image=None, alt=None,
         images=None, reply_to=None, thread=None):
    """the request this lane would make, or the reason it will not. never sends.

    an image is a bubble rather than a second message, so a lane that can carry one says so in its own plan
    signature, and a lane that cannot refuses rather than sending the text alone and letting the caller think
    the picture went with it.
    """
    env = env if env is not None else os.environ
    lane = str(lane or "").strip().lower()
    held = [str(u).strip() for u in (images or []) if str(u or "").strip()]
    if not held and image:
        held = [str(image).strip()]
    if not str(text or "").strip() and not held:
        return {"sendable": False, "lane": lane, "why": "an empty reply is not a reply"}
    if lane in MOUTH_WHY:
        return {"sendable": False, "lane": lane, "why": MOUTH_WHY[lane]}
    row = MOUTHS.get(lane)
    if not row:
        return {"sendable": False, "lane": lane, "why": f"no lane called {lane}",
                "lanes": sorted(set(MOUTHS) | set(MOUTH_WHY))}
    carries = row["image"] if "image" in row else (
        bool(row.get("media")) or (bool(row["plan"]) and "image_url" in _takes(lane, row["plan"])))
    if held and row.get("media"):
        module = registry._load(lane)
        fn = getattr(module, row["media"], None)
        if fn is None:
            return {"sendable": False, "lane": lane,
                    "why": f"{lane} names {row['media']} and its module has no such function"}
        raw = _filtered(fn, {"to": to, "text": text, "token": token, "images": held, "reply_to": reply_to,
                            "thread": thread, "env": env})
        return _normalise(lane, raw, {"to": to, "text": text}, env)
    if held and not carries:
        return {"sendable": False, "lane": lane,
                "why": f"{lane} has no image in its {row['plan'] or 'mouth'}, so the text alone would go and the "
                       "picture would not, which reads as sent",
                "means": "the lane that carries an image today is kakaotalk, through a simpleImage bubble"}
    context = {"to": to, "text": text, "token": token, "subject": subject, "addressed": addressed,
               "image": image, "alt": alt, "reply_to": reply_to, "thread": thread}
    raw = _whatsapp(context, env) if row["plan"] is None else _ask(lane, row, context, env)
    return _normalise(lane, raw, context, env)


def _normalise(lane, raw, context, env):
    if not raw.get("sendable"):
        return {"sendable": False, "lane": lane, "why": raw.get("why"), "means": raw.get("means")}
    headers = dict(raw.get("headers") or {})
    if raw.get("auth"):
        headers["Authorization"] = raw["auth"]
    if raw.get("header"):
        headers[raw["header"][0]] = raw["header"][1]
    if raw.get("url"):
        said = {"sendable": True, "lane": lane, "transport": "http", "method": raw.get("method") or "POST",
                "url": raw["url"], "headers": headers, "body": raw.get("body"), "means": raw.get("means")}
        return {**said, **_notes(raw)}
    rest = REST.get(lane)
    if rest:
        body = dict(raw)
        for drop in ("sendable", "method", "means"):
            body.pop(drop, None)
        if lane == "discord":
            body = {"content": raw.get("body")}
        url = _fill(rest["url"], env).replace("{to}", str(context.get("to")))
        if rest.get("auth"):
            name, value = rest["auth"]
            headers[name] = _fill(value, env)
        headers.setdefault("Content-Type", "application/json")
        return {"sendable": True, "lane": lane, "transport": "rest", "method": "POST", "url": url,
                "headers": headers, "body": body, "means": raw.get("means")}
    if lane == "email":
        if not env.get("SMTP_URL"):
            return {"sendable": False, "lane": lane, "why": "SMTP_URL unset, so the relay lane is closed"}
        return {"sendable": True, "lane": lane, "transport": "smtp", "url": env["SMTP_URL"],
                "mail": {"to": raw.get("to"), "subject": raw.get("subject") or "", "body": raw.get("body")},
                "means": "the lane relays over smtp: no provider api, one url, gated like everything else"}
    return {"sendable": False, "lane": lane, "why": "the lane planned something this mouth cannot carry"}


def _notes(raw):
    """what the lane said about its own plan: a folded text, a cut alt, an image kakao will fetch itself."""
    said = {key: raw[key] for key in ("scraped", "note", "folded", "alt_text_cut") if key in raw}
    return {"plan_notes": said} if said else {}


def deliver(planned, env=None, opener=None, timeout=10):
    """carry the plan out. an opener is injectable so the suite never touches a network.

    the carrier's ceiling is asked first, because a loop that finds out by collecting 429s has already
    burned the allowance it was trying to stay inside. a request that never left gives its slot back.
    """
    env = env if env is not None else os.environ
    if not planned.get("sendable"):
        return {"sent": False, "why": planned.get("why")}
    lane = str(planned.get("lane") or "").strip().lower()
    gate = limits.take(lane, env=env)
    if not gate.get("ok"):
        return {"sent": False, "lane": lane, "why": gate["why"], "quota": gate}
    answer = _carry(planned, env, opener, timeout)
    if not answer.get("sent"):
        limits.refund(lane, env=env)
        answer["quota_refunded"] = True
        if answer.get("status") in (420, 429, 503):
            # the carrier is the authority on its own ceiling, and it just told us something this tree did not know
            waited, asked = limits.asked_back(answer.get("headers") or {})
            seconds = waited if waited is not None else limits.DEFAULT_BACKOFF
            answer["cooldown"] = limits.cooldown(
                lane, seconds, why=f"{answer['status']} from the carrier: {str(answer.get('why') or '')[:120]}",
                asked=asked, env=env)
    answer.setdefault("lane", lane)
    answer["quota_used"] = limits.check(lane, env=env).get("used")
    return answer


def _carry(planned, env, opener, timeout):
    if planned["transport"] == "smtp":
        return _smtp(planned, env)
    request = urllib.request.Request(
        planned["url"], data=json.dumps(planned.get("body") or {}).encode(),
        headers={"Content-Type": "application/json", **{k: v for k, v in planned["headers"].items() if v}},
        method=planned.get("method") or "POST")
    try:
        answer = (opener or urllib.request.urlopen)(request, timeout=timeout)
        text = answer.read().decode(errors="replace")[:400]
        return {"sent": True, "status": getattr(answer, "status", None) or answer.getcode(), "body": text}
    except urllib.error.HTTPError as exc:
        return {"sent": False, "status": exc.code, "why": exc.read().decode(errors="replace")[:300],
                "headers": dict(getattr(exc, "headers", {}) or {})}
    except urllib.error.URLError as exc:
        return {"sent": False, "why": f"the call did not connect: {exc.reason}"}


def _smtp(planned, env):
    url = urlparse(planned["url"])
    mail = planned["mail"]
    message = (f"To: {mail['to']}\r\nSubject: {mail['subject']}\r\n"
               f"Content-Type: text/plain; charset=utf-8\r\n\r\n{mail['body']}")
    try:
        host, port = url.hostname, url.port or (465 if url.scheme == "smtps" else 587)
        client = smtplib.SMTP_SSL(host, port, timeout=15) if url.scheme == "smtps" else smtplib.SMTP(host, port, timeout=15)
        try:
            if url.scheme == "smtp" and port == 587:
                client.starttls()
            if url.username:
                client.login(url.username, url.password or "")
            sender = mail.get("from") or url.username or "agent@localhost"
            client.sendmail(sender, [mail["to"]], message)
        finally:
            client.quit()
        return {"sent": True, "transport": "smtp", "to": mail["to"]}
    except Exception as exc:  # smtp raises a family of errors and every one means the same thing here
        return {"sent": False, "why": f"smtp refused: {exc}"}


def reply_to(entry, text="", env=None, token="", image=None, alt=None):
    """a stored envelope in, the reply that goes back out: the lane and the target are already in it."""
    entry = entry or {}
    lane = str(entry.get("channel") or entry.get("lane") or "").strip().lower()
    if not lane:
        return {"sendable": False, "why": "that message names no channel, so there is nothing to reply on"}
    to = entry.get("sender") if lane == "email" else (entry.get("thread") or entry.get("sender"))
    subject = entry.get("subject") or ""
    return plan(lane, to=to, text=text, env=env, token=token or entry.get("reply_to") or "",
                subject=f"re: {subject}" if subject else "", addressed=True, image=image, alt=alt)
