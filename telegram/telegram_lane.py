"""telegram: a bot api webhook, signed by a header instead of a body hmac.

telegram is the easiest lane here and that is worth saying plainly rather than treating as a
suspicious shortcut: one https endpoint, one header it echoes back, no dashboard archaeology, no
unofficial bridge. the cost is that a bot is a bot, who it may speak to is a whitelist, and a group
chat is a room rather than a person, so it is never whitelisted.
"""
import hmac
import json
import os

from comms import media

LANE = {
    "name": "telegram", "folder": "telegram",
    "carrier": "telegram bot api (http webhook)",
    "intake": "secret-token header -> one envelope, and a button press answered in the response",
    "relay": "sendmessage, one chat at a time",
    "gate": ("TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET"),
    "media": "wired",
    "state": "built",
    "evidence": "one endpoint, one header, a group refusal and a button press answered from the webhook's own response, and the suite drives a good post, a 401, a group and a press; no real update has arrived",
}


def _header(headers, name):
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return ""


def verify(headers, env=None):
    """telegram sets the header we told it to set at setwebhook time. compare, do not parse."""
    env = env if env is not None else os.environ
    secret = env.get("TELEGRAM_WEBHOOK_SECRET", "")
    if not secret:
        return False, "TELEGRAM_WEBHOOK_SECRET unset: the lane is closed, not open"
    got = _header(headers, "x-telegram-bot-api-secret-token")
    if not got:
        return False, "missing x-telegram-bot-api-secret-token"
    if not hmac.compare_digest(got, secret):
        return False, "bad secret token"
    return True, "ok"


def allowed_chats(env=None):
    env = env if env is not None else os.environ
    raw = env.get("TELEGRAM_ALLOWED_CHATS", "")
    return {c.strip() for c in raw.split(",") if c.strip()}


def _media(msg):
    """telegram hands file ids, not urls: the part carries the id and the token that fetches it."""
    out = []
    photos = msg.get("photo") or []
    if photos:
        biggest = max(photos, key=lambda p: (p.get("width") or 0) * (p.get("height") or 0))
        out.append(media.part("photo", id=biggest.get("file_id"), size=biggest.get("file_size"),
                              auth="bot token"))
    for field, kind in (("document", "file"), ("voice", "voice"), ("audio", "audio"),
                        ("video", "video"), ("video_note", "video"), ("sticker", "sticker")):
        item = msg.get(field)
        if isinstance(item, dict):
            out.append(media.part(kind, id=item.get("file_id"), mime=item.get("mime_type"),
                                  name=item.get("file_name"), size=item.get("file_size"),
                                  auth="bot token"))
    return media.parts(out)


def normalize(update):
    """one update -> the umbrella's envelope, or a refusal with its reason."""
    press = (update or {}).get("callback_query")
    if press:
        return _press(update, press)
    msg = (update or {}).get("message") or (update or {}).get("edited_message") or {}
    if not msg:
        return {"ok": False, "why": "no message in this update (receipts, joins and channel posts are not somebody "
                                    "asking; a button press is, and arrives as callback_query)"}
    chat = msg.get("chat") or {}
    kind = chat.get("type", "")
    if kind in ("group", "supergroup", "channel"):
        return {"ok": False, "why": "group-reply", "detail": "a group chat is a room, not somebody asking"}
    who = msg.get("from") or {}
    sender = who.get("username") or str(who.get("id", ""))
    text = msg.get("text") or msg.get("caption") or ""
    held = _media(msg)
    if not text and not held:
        return {"ok": False, "why": "no text and no media: a service message, not somebody asking"}
    return {"ok": True, "envelope": {
        "media": held,
        "id": f"telegram:{update.get('update_id')}",
        "channel": "telegram",
        "direction": "in",
        "sender": sender,
        "recipient": "bot",
        "subject": "",
        "body": text,
        "at": msg.get("date"),
        "thread": str(chat.get("id", "")),
        # the message being answered: a reply in telegram carries the whole message it answers, and an
        # ordinary message carries nothing, so this is empty rather than its own id
        "reply_to": str((msg.get("reply_to_message") or {}).get("message_id") or ""),
        "raw": update,
    }}


def _press(update, press):
    """a button press is somebody answering, and the payload is what they chose.

    telegram gives the press no timestamp of its own, so the envelope carries the date of the message the
    buttons hang off. that is the only clock telegram offers, and pretending the press happened now would be
    inventing one.

    the client shows a progress bar until answercallbackquery is called, so every press gets an answer even
    when the press itself is dropped: a spinning button is worse than a refusal.
    """
    answer = {"method": "answerCallbackQuery", "callback_query_id": press.get("id")}
    msg = press.get("message") or {}
    chat = msg.get("chat") or {}
    if not chat and press.get("inline_message_id"):
        # bot api 10.5 lets the press arrive from an inline message, which carries no chat and so no whitelist
        # can be checked. the press is answered and dropped rather than guessed at.
        return {"ok": False, "why": "inline-message", "answer": answer,
                "detail": "a press from an inline message has no chat, so nobody can be checked against the list"}
    if chat.get("type", "") in ("group", "supergroup", "channel"):
        return {"ok": False, "why": "group-reply", "answer": answer,
                "detail": "a button in a room is still a room talking"}
    who = press.get("from") or {}
    return {"ok": True,
            "envelope": {
                "id": f"telegram:{update.get('update_id')}",
                "channel": "telegram",
                "direction": "in",
                "sender": who.get("username") or str(who.get("id", "")),
                "recipient": "bot",
                "subject": "",
                # a game button carries a short name instead of data, and it is still somebody pressing
                "body": press.get("data") or press.get("game_short_name") or "",
                "at": msg.get("date"),
                "thread": str(chat.get("id", "")),
                # a press answers the message its button sat on, which is the thing the person is looking at
                "reply_to": str(msg.get("message_id", "")),
                "raw": update,
            },
            "answer": answer}


def handle(raw_body, headers, env=None):
    """401 for a bad signature, 403 for a stranger, 200 for a person who asked."""
    env = env if env is not None else os.environ
    ok, why = verify(headers, env)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        update = json.loads(raw_body or "{}")
    except json.JSONDecodeError:
        return {"status": 400, "body": {"error": "not json"}}
    shaped = normalize(update)
    if not shaped["ok"]:
        said = {"status": 403, "body": {"error": shaped["why"], "detail": shaped.get("detail", "")}}
        if shaped.get("answer"):
            # a press that is refused is still a press: the client is waiting for the spinner to stop, so the
            # answer rides along and the refusal keeps its 200 rather than a 403 telegram would retry.
            said = {"status": 200, "body": {"dropped": shaped["why"], "detail": shaped.get("detail", "")},
                    "answer": shaped["answer"]}
        return said
    chat_id = shaped["envelope"]["thread"]
    if chat_id not in allowed_chats(env):
        if shaped.get("answer"):
            # the press is answered and dropped: a stranger's button should stop spinning, and a 403 would make
            # telegram retry a press we already decided not to take.
            return {"status": 200, "body": {"dropped": "chat not whitelisted", "chat": chat_id},
                    "answer": shaped["answer"]}
        return {"status": 403, "body": {"error": "chat not whitelisted", "chat": chat_id}}
    said = {"status": 200, "body": {"ok": True, "envelope": shaped["envelope"]}}
    if shaped.get("answer"):
        said["answer"] = shaped["answer"]
    return said


def reply_plan(chat_id, text, env=None, reply_to=None):
    """sendmessage, and `reply_parameters` when this answers a particular message.

    telegram named the field `reply_to_message_id` and later added `reply_parameters` beside it; the newer one
    is what a quote rides on now, so a plan carries the newer name and lets telegram fill in the rest.
    """
    env = env if env is not None else os.environ
    if not env.get("TELEGRAM_BOT_TOKEN"):
        return {"sendable": False, "why": "TELEGRAM_BOT_TOKEN unset"}
    said = {"sendable": True, "chat_id": chat_id, "text": text, "method": "sendMessage"}
    target = str(reply_to or "").strip()
    if target:
        if not target.isdigit():
            return {"sendable": False, "why": f"telegram replies to a message id, and {reply_to!r} is not one"}
        said["reply_parameters"] = {"message_id": int(target), "allow_sending_without_reply": True}
    return said


IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp")


def media_plan(chat_id, urls, caption="", env=None, reply_to=None):
    """one picture is sendphoto, several are sendmediagroup, which is telegram's own album call.

    an album is 2 to 10 items and they must be one kind, which is telegram's rule rather than a preference:
    documents and audio can only be grouped with their own kind. the album call has no reply parameter, so a
    quoted album is refused instead of being sent as an album that visibly answers nothing.
    """
    env = env if env is not None else os.environ
    if not env.get("TELEGRAM_BOT_TOKEN"):
        return {"sendable": False, "why": "TELEGRAM_BOT_TOKEN unset"}
    held = [str(u).strip() for u in (urls or []) if str(u or "").strip()]
    if not held:
        return {"sendable": False, "why": "no attachment to send: a media plan with no url is a text message"}
    kinds = ["photo" if u.lower().split("?")[0].endswith(IMAGE_SUFFIXES) else "document" for u in held]
    target = str(reply_to or "").strip()
    if target and not target.isdigit():
        return {"sendable": False, "why": f"telegram replies to a message id, and {reply_to!r} is not one"}
    if len(held) == 1:
        said = {"sendable": True, "chat_id": chat_id,
                "method": "sendPhoto" if kinds[0] == "photo" else "sendDocument",
                "caption": caption or "", kinds[0]: held[0]}
        if target:
            said["reply_parameters"] = {"message_id": int(target), "allow_sending_without_reply": True}
        return said
    if len(set(kinds)) > 1:
        return {"sendable": False,
                "why": "an album groups one kind: telegram groups photos with photos and documents with documents",
                "kinds": kinds}
    if len(held) > 10:
        return {"sendable": False, "why": f"an album is 2 to 10 items and this is {len(held)}", "limit": 10}
    if target:
        return {"sendable": False,
                "why": "sendmediagroup has no reply parameter, so an album cannot also answer a particular message"}
    media = [{"type": kinds[0], "media": url} for url in held]
    if caption:
        media[0]["caption"] = caption
    return {"sendable": True, "chat_id": chat_id, "method": "sendMediaGroup", "media": media}
