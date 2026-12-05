"""signal: the lane that gets cheap once a number exists.

signal has no bot api. the honest shape is signal-cli (unofficial) or its rest
wrapper, linked as a secondary device, and the number question answered by heyphony
rather than by this module.
"""
import json
import os

from comms import envelope as shapes
from comms import media

LANE = {
    "name": "signal", "folder": "signal",
    "carrier": "signal-cli or signal-cli-rest-api",
    "intake": "the linked device's own message stream",
    "relay": "same device, same cli",
    "gate": ("SIGNAL_CLI_URL",),
    "route": None,
    "route_why": "signal-cli holds the socket as a linked device; the carrier posts nowhere, so the stream is read rather than received",
    "media": "wired: dataMessage.attachments[] carries contentType, filename, id, size, width, height, a caption "
             "and isVoiceNote, read from signal-cli's own JsonAttachment; there is no url to fetch, because "
             "signal-cli has already written the file into its data dir under attachments/<id>. a sticker carries "
             "a pack and is still unread. two compromises are named rather than hidden: a view-once photo is "
             "stored anyway, because signal-cli has already written it to disk, and a disappearing message is "
             "kept past its expiry, because the copy is ours",
    "state": "built",
    "evidence": "the stream line shaped into an envelope, a group and a reaction refused by name, attachments and "
                "voice notes read, and the suite drives a whole stream through it; nothing has been linked",
    "bootstrap": "heyphony get signal",
}

# signal-cli's json receive prints one object per line, and these are the fields it prints, read from
# src/main/java/org/asamk/signal/json/JsonMessageEnvelope.java and JsonAttachment.java on 2026-12-05.
NOT_A_MESSAGE = {
    "receiptMessage": "a read receipt says somebody saw a message, and it is not one",
    "typingMessage": "typing is a state, not a message",
    "callMessage": "a call is a room this lane cannot join, so the ring is recorded and not answered",
    "syncMessage": "a sync message is this account's own send from another device: storing it would make the "
                   "agent answer itself",
    "editMessage": "an edit points at a message already stored, and this lane does not rewrite one",
    "storyMessage": "a story goes to a list rather than to the agent",
}

NOT_IN_A_DATA_MESSAGE = {
    "reaction": "a reaction names a message already stored rather than saying anything new",
    "remoteDelete": "a delete names a message to remove, and this lane does not remove one",
    "pollCreate": "a poll is a question with buttons, and this lane has not read that shape",
    "pollVote": "a vote answers a poll this lane never stored",
    "pinMessage": "a pin is housekeeping in a thread",
    "unpinMessage": "an unpin is housekeeping in a thread",
    "adminDelete": "an admin delete names a message to remove",
    "groupCallUpdate": "a group call update is a room's state, not somebody asking",
    "isEndSession": "a session reset is protocol, not a message",
    "isProfileKeyUpdate": "a profile key update is protocol, not a message",
}

ATTACHMENTS_WHERE = ("no url: signal-cli downloads the file into its data dir under attachments/<id>, so the part "
                     "carries the id and the name and a reader opens it on the machine that linked the device")


def _at(stamp):
    """signal-cli prints milliseconds since the epoch; the envelope holds a second."""
    try:
        count = int(stamp)
    except (TypeError, ValueError):
        return None
    return count // 1000 if count > 10 ** 11 else count


def _media(dm):
    """an attachment is an id and a file already on disk; a voice note says so itself."""
    out = []
    for item in dm.get("attachments") or []:
        if not isinstance(item, dict):
            continue
        kind = "voice" if item.get("isVoiceNote") else media.kind_for(item.get("contentType"), item.get("filename"))
        out.append(media.part(kind, mime=item.get("contentType"), name=item.get("filename"),
                              size=item.get("size"), id=item.get("id"), auth=ATTACHMENTS_WHERE))
    return media.parts(out)


def normalize(line, env=None):
    """one line of signal-cli's json stream -> the envelope, or a refusal with its reason.

    a group is a room and a reaction is not a message, so both are refused by name rather than stored as
    something empty. the sender is whichever of name, number or uuid the carrier gave, because a sealed
    sender arrives with no number at all.
    """
    env = env if env is not None else os.environ
    if isinstance(line, (bytes, bytearray)):
        line = line.decode("utf-8", "replace")
    if isinstance(line, str):
        try:
            said = json.loads(line)
        except ValueError:
            return {"ok": False, "why": "not json: signal-cli's -o json prints one object per line"}
    elif isinstance(line, dict):
        said = line
    else:
        return {"ok": False, "why": "not an object"}
    if not isinstance(said, dict):
        return {"ok": False, "why": "not an object"}
    head = said.get("envelope") if isinstance(said.get("envelope"), dict) else said
    for key, why in NOT_A_MESSAGE.items():
        if head.get(key):
            return {"ok": False, "why": why, "kind": key}
    dm = head.get("dataMessage")
    if not isinstance(dm, dict):
        return {"ok": False, "why": "no dataMessage: this line carries something other than a message"}
    for key, why in NOT_IN_A_DATA_MESSAGE.items():
        if dm.get(key):
            return {"ok": False, "why": why, "kind": key}
    group = dm.get("groupInfo")
    if isinstance(group, dict) and group.get("groupId"):
        kind = str(group.get("type") or "").upper()
        return {"ok": False, "why": "a group is a room, and a room is never whitelisted",
                "detail": f"{group.get('groupName') or group.get('groupId')} ({kind or 'no type'})",
                "kind": "group"}
    sender = str(head.get("sourceName") or head.get("sourceNumber") or head.get("sourceUuid") or "").strip()
    if not sender:
        return {"ok": False, "why": "no sender on this line: a row with nobody in it is not somebody asking"}
    at = _at(head.get("timestamp") if head.get("timestamp") is not None else dm.get("timestamp"))
    if at is None:
        return {"ok": False, "why": "no timestamp on this message, and a row with no event time is a guess"}
    held = _media(dm)
    body = dm.get("message")
    if not isinstance(body, str) or not body.strip():
        caption = next((item.get("caption") for item in dm.get("attachments") or []
                        if isinstance(item, dict) and item.get("caption")), None)
        body = caption if isinstance(caption, str) else ""
    if not str(body).strip() and not held:
        return {"ok": False, "why": "no text and no media: a system event rather than somebody asking"}
    return {"ok": True, "envelope": shapes.envelope(
        "signal", id=f"signal:{head.get('sourceUuid') or head.get('sourceNumber') or sender}:{at}",
        sender=sender, recipient="agent", body=body, media=held, at=at, thread=sender,
        reply_to=str((dm.get("quote") or {}).get("id") or "") or None, raw=said)}


def allowed_senders(env=None):
    """the whitelist, as a list. unset is empty, and empty means nobody, which is the rule everywhere here."""
    env = env if env is not None else os.environ
    raw = env.get("SIGNAL_ALLOWED_SENDERS") or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


def _digits(text):
    return "".join(ch for ch in str(text or "") if ch.isdigit())


def permitted(who, allowed):
    """an allowlist entry is a whole sender, never a fragment of one.

    a number arrives with spaces and a country code, so numbers compare on their digits; a uuid or a name
    compares exactly and case-insensitively. the substring match this replaced let "+91" whitelist every
    indian number, which is the one mistake a whitelist cannot make.
    """
    who = str(who or "").strip()
    if not who:
        return False
    for item in allowed or []:
        item = str(item or "").strip()
        if not item:
            continue
        if item.lower() == who.lower():
            return True
        want, got = _digits(item), _digits(who)
        if want and got and want.lstrip("0") == got.lstrip("0"):
            return True
    return False


def read_stream(path, env=None):
    """a whole stream, line by line: what shaped, what was refused, and why each refusal happened.

    the whitelist is applied here rather than in normalize, the same split telegram uses: shaping is a
    function of the line, and who may speak to the agent is a decision about the environment.
    """
    env = env if env is not None else os.environ
    allowed = allowed_senders(env)
    rows, refused = [], []
    # a killed signal-cli leaves a half-written line, and one bad byte should cost that line rather than the run
    with open(path, encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            said = normalize(line, env=env)
            if not said.get("ok"):
                refused.append({"line": number, "why": said.get("why")})
                continue
            who = said["envelope"]["sender"]
            if not allowed:
                refused.append({"line": number, "why": "SIGNAL_ALLOWED_SENDERS is unset, so no sender is allowed"})
                continue
            if not permitted(who, allowed):
                refused.append({"line": number, "why": f"{who} is not in SIGNAL_ALLOWED_SENDERS"})
                continue
            rows.append(said["envelope"])
    return {"ok": True, "envelopes": rows, "refused": refused, "count": len(rows),
            "means": "a stored row is one message from a whitelisted sender, and every other line says why not"}


PATHS = {
    "phone-signup": {
        "needs": ["a durable but idle android spawnable", "the did, whose sms heyphony catches"],
        "needs_number_of_its_own": True,
        "command": "heyphony get signal --path phone-signup",
        "note": "the phone is the identity of record and does not have to stay awake; the code is read from heyphony's inbox on the desktop, which is the trick in one sentence",
    },
    "link-desktop": {
        "needs": ["a phone that already owns the account", "a qr scan, a human act"],
        "needs_number_of_its_own": False,
        "command": "heyphony get signal --path link-desktop",
        "note": "one identity, two devices: the phone stays primary, the agent's desktop is the secondary device a laptop would be",
    },
    "register-number": {
        "needs": ["a number whose sms we can receive", "a captcha if signal asks for one"],
        "needs_number_of_its_own": True,
        "command": "heyphony get signal --path register-number",
        "note": "no device of record behind it, so it is the weakest of the three even though signal is far less strict about voip than whatsapp or google",
    },
}

REFUSALS = {
    "bot-api": "signal has no bot or app api. a lane that claims one is lying",
    "bulk": "signal treats automation-heavy accounts as spam, so this lane is for people who talk to the agent",
}


def registration_plan(path="phone-signup", env=None):
    env = env if env is not None else os.environ
    if path not in PATHS:
        return {"possible": False, "why": f"not a signal path: {path}"}
    spec = PATHS[path]
    have_number = bool(env.get("HEYPHONY_SIP_DID"))
    missing = []
    if spec["needs_number_of_its_own"] and not have_number:
        missing.append("HEYPHONY_SIP_DID (the number whose sms we receive)")
    return {"path": path, "possible": not missing, "missing": missing, "steps": spec["needs"],
            "one_command": "heyphony get signal",
            "needs_number_of_its_own": spec["needs_number_of_its_own"], "command": spec["command"],
            "note": spec["note"], "refusals": REFUSALS}
