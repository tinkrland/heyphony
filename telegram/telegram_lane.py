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
        "reply_to": "",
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


def reply_plan(chat_id, text, env=None):
    env = env if env is not None else os.environ
    if not env.get("TELEGRAM_BOT_TOKEN"):
        return {"sendable": False, "why": "TELEGRAM_BOT_TOKEN unset"}
    return {"sendable": True, "chat_id": chat_id, "text": text, "method": "sendMessage"}
