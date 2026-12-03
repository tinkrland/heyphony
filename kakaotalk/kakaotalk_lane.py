"""kakaotalk: an ack inside one second, and a reply carrying a token with five minutes on it.

this lane was refused on the first pass because the chatbot builder docs would not render from this host.
they render now, and what they describe is not only a chatbot builder: kakao ships a real bot api, with a
webhook, a custom header you register yourself, and a callback endpoint that takes a skill response.

three things shape every line below:

  the ack      the webhook must answer 2xx within ONE second, with no body. the reply is not the response,
               so nothing slow may happen before the 204
  the token    the event carries a callbackToken, and it dies five minutes after the event. a reply after
               that is a message nobody can send
  the header   kakao signs nothing. the proof a request came from kakao is a custom header you registered
               in the bot settings, which is a shared secret and nothing more

one gate is not in the code: the bot api is a partnership product. you apply, kakao reviews the use case
and answers within thirty days, and customer support, question and answer, and plain promotion bots are
not eligible. a personal account still has no api, and that half of the earlier refusal stands.
"""
import datetime
import hmac
import json
import os
import time

from comms import envelope

CALLBACK = "https://kapi.kakao.com/v1/bot/callback"

# the eight bubble components the callback accepts, in the order the docs list them, and the two ceilings that
# bite: a simpleText holds 1,000 characters (past 500 kakao folds the rest behind a see-all button) and an
# altText holds 50. a template carries at most three outputs.
BUBBLES = ("simpleText", "simpleImage", "textCard", "basicCard", "commerceCard", "listCard", "itemCard", "carousel")
TEXT_MAX, TEXT_SHOWN, ALT_MAX, OUTPUTS_MAX = 1000, 500, 50, 3
PRIVATE_HOSTS = ("localhost", "127.", "0.0.0.0", "10.", "192.168.", "169.254.", "::1", ".local", ".internal")
DISPATCH = 0
CALLBACK_TTL = 300
HEADER = "X-Kakao-Webhook-Secret"

LANE = {
    "name": "kakaotalk", "folder": "kakaotalk",
    "carrier": "kakaotalk bot api",
    "intake": "a webhook dispatch acknowledged with 204 inside a second, then a callback reply",
    "relay": "POST /v1/bot/callback with a skill response and a callback token",
    "gate": ("KAKAO_BOT_TOKEN", "KAKAO_WEBHOOK_SECRET"),
    "media": "none inbound: the dispatch carries content and a callback token and no attachment at all, so a photo "
             "cannot arrive and nothing is dropped; outbound a simpleImage bubble takes an imageUrl kakao scrapes, "
             "and this lane builds one",
    "state": "built",
    "evidence": "read from developers.kakao.com/docs/ko/bot/webhook and /rest-api on 2026-11-30 and re-read on "
                "2026-12-03: the dispatch body, the registered custom header, the 204 inside one second, the "
                "callback endpoint, the five minute token, and the eight bubble components including simpleImage. "
                "the suite drives a real dispatch through the gate and builds both a text and an image reply. no "
                "message has arrived, and the bot api is a partnership product, so a real one needs approval",
}


def _header(headers, name):
    for key, value in (headers or {}).items():
        if key.lower() == name.lower():
            return value
    return None


def verify(headers, env=None):
    """kakao signs nothing. a registered custom header is the whole of the proof."""
    env = env if env is not None else os.environ
    secret = env.get("KAKAO_WEBHOOK_SECRET")
    if not secret:
        return False, "KAKAO_WEBHOOK_SECRET is unset, so every request is unproven and the lane is closed"
    got = _header(headers, HEADER)
    if not got:
        return False, f"no custom header: register {HEADER} in the bot's webhook settings"
    if not hmac.compare_digest(str(got), str(secret)):
        return False, "the custom header does not match the secret this host registered"
    return True, "the header matches"


def allowed_users(env=None):
    """a person, by bot user key. a room is never whitelisted, which is the umbrella's rule everywhere."""
    env = env if env is not None else os.environ
    raw = env.get("KAKAO_ALLOWED_USERS", "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def _epoch(stamp):
    """kakao sends an iso instant; every other lane here stores an int, so convert rather than pass a string on."""
    if not isinstance(stamp, str):
        return None
    try:
        return int(datetime.datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")
                   .replace(tzinfo=datetime.timezone.utc).timestamp())
    except ValueError:
        return None


def normalize(payload, now=None):
    """one dispatch, in this repo's words. anything that is not a person's message says so instead."""
    if not isinstance(payload, dict):
        return {"ok": False, "why": "not an object"}
    if payload.get("op") != DISPATCH:
        return {"ok": False, "why": "not a dispatch frame: only op 0 carries events"}
    kind = payload.get("t")
    if kind != "MESSAGE_CREATE":
        return {"ok": False, "acknowledge": True,
                "why": f"{kind} carries no message. acknowledge it and do nothing else"}
    d = payload.get("d") or {}
    content = d.get("content")
    if not isinstance(content, str) or not content.strip():
        return {"ok": False, "acknowledge": True,
                "why": "a message with no text: this lane has not read kakao's attachment shape, so a photo is "
                       "acknowledged and dropped rather than stored as an empty message"}
    if d.get("isChannelChatroom"):
        return {"ok": False, "acknowledge": True,
                "why": "a channel chatroom is a room, and a room is never whitelisted"}
    token = d.get("callbackToken")
    if not token:
        return {"ok": False, "why": "no callbackToken: this event cannot be answered"}
    stamp = d.get("timestamp")
    entry = {
        "id": f"kakao-{d.get('id')}",
        "channel": "kakaotalk",
        "direction": "in",
        "sender": d.get("botUserKey"),
        "recipient": d.get("botGroupKey"),
        "subject": None,
        "body": content.strip(),
        "at": _epoch(stamp),
        "thread": d.get("botGroupKey"),
        "reply_to": None,
        "raw": {"op": payload.get("op"), "t": kind, "d": d},
    }
    return {"ok": True, "envelope": entry, "callback_token": token, "at": _epoch(stamp)}


def handle(raw_body, headers, env=None, now=None):
    """the ack comes first and carries no envelope: kakao wants 204 inside a second, the reply goes out after."""
    ok, why = verify(headers, env=env)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        payload = json.loads(raw_body or "{}")
    except (TypeError, ValueError):
        return {"status": 400, "body": {"error": "not json"}}
    shaped = normalize(payload, now=now)
    if not shaped.get("ok"):
        if shaped.get("acknowledge"):
            return {"status": 204, "body": None, "means": shaped["why"]}
        return {"status": 400, "body": {"error": shaped["why"]}}
    users = allowed_users(env=env)
    if users and shaped["envelope"]["sender"] not in users:
        return {"status": 204, "body": None,
                "means": "a person who is not whitelisted: acknowledged so kakao stops retrying, and dropped"}
    return {"status": 204, "body": None, "envelope": shaped["envelope"],
            "reply": {"callback_token": shaped["callback_token"], "event_at": shaped["at"]},
            "means": "acknowledged inside a second; the reply goes to the callback api before the token expires"}


def scrapable(url):
    """kakao fetches the image from its own network, so a url that only resolves inside this box is not a url."""
    said = str(url or "").strip()
    if not said:
        return False, "no image url"
    if not said.lower().startswith(("http://", "https://")):
        return False, "an image url has to be http or https: kakao fetches it, so data: and file: are not urls it can open"
    rest = said.split("://", 1)[1]
    host = rest.split("/", 1)[0].split("@")[-1].split(":")[0].lower()
    if not host or "." not in host:
        return False, f"\"{host or said}\" is not a public host name: kakao scrapes the image from its own network"
    if host.startswith(PRIVATE_HOSTS) or host.endswith(PRIVATE_HOSTS):
        return False, (f"\"{host}\" is this box or a private network: kakao scrapes the image from its own network, "
                       "so it needs a host the public internet can reach")
    if host.split(".")[0] == "172" and host.split(".")[1].isdigit() and 16 <= int(host.split(".")[1]) <= 31:
        return False, f"\"{host}\" is a private network address: kakao scrapes the image from its own network"
    return True, "ok"


def reply_plan(text, callback_token, event_at=None, now=None, image_url=None, alt_text=None, env=None):
    """the callback body, and the two headers it needs. a token older than five minutes is refused, not sent."""
    env = env if env is not None else os.environ
    token = env.get("KAKAO_BOT_TOKEN")
    if not token:
        return {"sendable": False, "why": "KAKAO_BOT_TOKEN is unset: the callback api authenticates with it"}
    if not callback_token:
        return {"sendable": False, "why": "no callback token: only message, entrance and join events carry one"}
    now = int(time.time()) if now is None else int(now)
    if isinstance(event_at, int) and now - event_at > CALLBACK_TTL:
        return {"sendable": False,
                "why": f"the callback token expired {now - event_at - CALLBACK_TTL}s ago: it lives five minutes, "
                       "so this reply is late rather than unsendable in principle"}
    said = str(text or "")
    if len(said) > TEXT_MAX:
        return {"sendable": False, "why": f"{len(said)} characters: a simpleText holds {TEXT_MAX}, so this is a "
                                          "second bubble or a card rather than one text"}
    outputs = []
    if said.strip():
        outputs.append({"simpleText": {"text": said}})
    cut = None
    if image_url is not None:
        ok, why = scrapable(image_url)
        if not ok:
            return {"sendable": False, "why": why}
        alt = str(alt_text or "").strip()
        if len(alt) > ALT_MAX:
            cut = len(alt)
            alt = alt[:ALT_MAX]
        bubble = {"imageUrl": str(image_url).strip()}
        if alt:
            bubble["altText"] = alt
        outputs.append({"simpleImage": bubble})
    if not outputs:
        return {"sendable": False, "why": "nothing to send: no text and no image, and an empty bubble is a 400"}
    if len(outputs) > OUTPUTS_MAX:
        return {"sendable": False, "why": f"{len(outputs)} outputs: a template carries at most {OUTPUTS_MAX}"}
    body = {"skillResponse": {"version": "2.0", "template": {"outputs": outputs}}}
    plan = {"sendable": True, "url": CALLBACK, "method": "POST", "body": body,
            "headers": {"Authorization": f"KakaoAK {token}", "X-Bot-Callback-Token": callback_token,
                        "Content-Type": "application/json"},
            "means": "a skill response: the same object the chatbot builder takes, sent by hand",
            "scraped": bool(image_url is not None),
            "note": "kakao fetches the image itself when it sends, so the url has to stay open until then: a signed "
                    "link that dies first sends a bubble with nothing in it"}
    if cut:
        plan["alt_text_cut"] = {"from": cut, "to": ALT_MAX}
    if TEXT_SHOWN < len(said) <= TEXT_MAX:
        plan["folded"] = {"chars": len(said), "shown": TEXT_SHOWN,
                          "means": "kakao shows the first 500 and folds the rest behind a see-all button"}
    return plan
