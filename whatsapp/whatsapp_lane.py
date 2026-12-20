"""whatsapp: a waha session, gated and digits-whitelisted.

ported from tinkrland/prixie.ai routes/webhooks/waha.ts. the session webhook signs
with hmac and says which algorithm in its own header; nothing about that should be
guessed from the body.
"""
import os
import re

from comms import gates

LANE = {
    "name": "whatsapp", "folder": "whatsapp",
    "carrier": "waha session webhook",
    "intake": "hmac webhook -> one envelope",
    "relay": "the same session the human uses",
    "gate": ("WAHA_HMAC_KEY",),
    "media": "wired: payload.hasMedia and payload.media{url,mimetype,filename,error}, shaped in comms/catcher.py because this lane has no handle() yet",
    "state": "built",
    "evidence": "the hmac, the digits whitelist and adopted groups are here, and the suite drives a signed post, a group refusal and an adopted group; no real message has arrived",
}

# the number problem, as data so a card or a plan cannot improvise a different answer.
# the question is not "is it cloud" but "does this country treat a cloud number as a mobile
# number". those that do issue mobile ranges to cloud providers and expect carrier behaviour.
# the us, canada and the +1 countries put did, cloud and softphone in one bucket, which is
# refused. nothing here spoofs anything: the classification is the country's, not a disguise.
NUMBER_TYPES = {
    "googlevoice-like": {"region": "+1", "kind": "voip", "state": "refused"},
    "did": {"region": "+1", "kind": "voip", "state": "refused"},
    "esim-data": {"region": "any", "kind": "data", "state": "not-a-number"},
    "vmn-uk": {"region": "+44", "kind": "virtual mobile number", "state": "works",
               "cost": "more than a us number"},
    "vmn-australia": {"region": "+61", "kind": "virtual mobile number", "state": "works",
                      "cost": "more again than the uk"},
    "vmn-sweden": {"region": "+46", "kind": "virtual mobile number", "state": "works"},
    "vmn-lithuania": {"region": "+370", "kind": "virtual mobile number", "state": "works"},
    "vmn-poland": {"region": "+48", "kind": "virtual mobile number", "state": "works"},
    "vmn-netherlands": {"region": "+31", "kind": "virtual mobile number", "state": "works",
                        "cost": "expensive, and worth it only if the workflow already pays for itself"},
}

# two different jobs, and they are different numbers. fanytel is a web app, so no sip and no
# softphone: it signs an account up once and that is the whole of its use. a provider did in
# the same countries is real sip: it registers on the host, catches its texts and rings.
SIGNUP_NUMBER = {
    "provider": "fanytel",
    "hosted": "web app, not sip",
    "softphone": False,
    "works_for": "one signup, and the otp that comes with it",
    "cannot": "carry a softphone line, or answer when the agent's job is the call itself",
}

PROVIDER_DID = {
    "sip": True,
    "softphone": True,
    "works_for": "the line heyphony holds: registration, inbound texts, calls while the host is up",
    "providers": ["voip.ms", "anveo", "bulkvs", "jmp.chat"],
    "countries": ["+44", "+61", "+46", "+370", "+48", "+31"],
}

SURFACES = {
    "waha": {"what": "an automated session on the number", "state": "wired above"},
    "web.whatsapp.com": {"what": "the linked desktop in the guest's own browser",
                         "state": "supported surface, and the right one for reading"},
}


def room_members(group_id, env=None, opener=None, timeout=10):
    """who is in a waha group, read from the session's own api.

    a group message tells us the member who spoke, and nothing about the rest of the room, so a card stayed
    `seen` for ever. waha keeps the participant list, so this asks for it: GET /api/{session}/groups/{id} on
    the session that already holds the account. each member comes back with an id in `@c.us` or `@lid` form,
    and a `@lid` is not a telephone number, so it is kept whole and never guessed at.
    """
    import json
    import urllib.error
    import urllib.request
    env = env if env is not None else os.environ
    base = str(env.get("WAHA_URL") or "").rstrip("/")
    if not base:
        return {"ok": False, "why": "WAHA_URL unset: waha is self-hosted, so the session's own url is the only one"}
    said = str(group_id or "").strip()
    if "@g.us" not in said:
        return {"ok": False, "why": f"{said or 'no group'} is not a group id: a room ends in @g.us"}
    session = env.get("WAHA_SESSION") or "default"
    url = f"{base}/api/{session}/groups/{said}"
    headers = {}
    if env.get("WAHA_API_KEY"):
        headers["X-Api-Key"] = env["WAHA_API_KEY"]
    opener = opener or urllib.request.urlopen

    def ask():
        request = urllib.request.Request(url, headers=headers, method="GET")
        with opener(request, timeout=timeout) as answer:
            return json.loads(answer.read().decode() or "{}")

    try:
        held = ask()
    except urllib.error.HTTPError as failed:
        return {"ok": False, "why": f"waha answered {failed.code}", "url": url}
    except Exception as failed:  # noqa: BLE001 - the caller wants the reason, not a traceback
        return {"ok": False, "why": f"waha could not be read: {failed}", "url": url}
    members = []
    for row in (held.get("participants") or []):
        ident = str((row or {}).get("id") or "").strip()
        if not ident:
            continue
        members.append({"id": ident, "admin": bool((row or {}).get("isAdmin")),
                        "is_me": bool((row or {}).get("isMe"))})
    return {"ok": True, "group": said, "name": held.get("name") or "",
            "members": members, "count": len(members),
            "means": ("the room's members as waha has them: an @c.us is a number, and an @lid is an id "
                      "this tree will not turn into one")}


def number_plan():
    """which number type can carry this account, and what makes the answer different."""
    return {
        "works": "vmn",
        "regions": ["+44", "+61", "+46", "+370", "+48", "+31"],
        "cheapest_that_works": "+44 uk",
        "why": ("in these countries the numbering plan gives cloud providers mobile ranges and expects "
                "carrier behaviour, so the number is a mobile number by law rather than by disguise"),
        "refused": [k for k, v in NUMBER_TYPES.items() if v["state"] == "refused"],
        "signup_number": SIGNUP_NUMBER,
        "line_number": PROVIDER_DID,
        "cost": "uk costs more than us, australia more again, netherlands is the expensive one",
        "flow": ["one otp at setup, on the vmn, read in the provider's own web app",
                 "finish setup from the app on a warmed up mobile, then park the phone",
                 "connect web.whatsapp.com on the agent desktop by qr or login code",
                 "messages sync while the phone is offline, calls in and out work"],
        "still_not": "an esim, or a +1 number",
        "google": "a uk or australian number tends to work for google too, and it is the same cost question",
        "not_spoofing": ("no vpn, no borrowed identity, no faked location: the number is a mobile number "
                         "because the country issues it as one"),
        "verified": False,
        "evidence": "uk classification is the regulator's own category; nothing here has been signed up",
    }


def verify(raw_body, headers, env=None):
    env = env if env is not None else os.environ
    return gates.waha(raw_body, headers, env.get("WAHA_HMAC_KEY", ""))


def whitelisted(chat_id, env=None, participant=None):
    """a person by digits, or a group that was adopted, with the speaker still checked.

    a group used to be refused outright, on the rule that a room is not somebody asking. that rule was right
    about strangers and wrong about the case people actually have: a group the human already runs with the
    agent, where a member asks it something. so a group is admitted by being named in
    HEYPHONY_WHATSAPP_GROUPS, and the person speaking inside it still has to pass the digits whitelist,
    because the group being known does not make every member known.
    """
    env = env if env is not None else os.environ
    digits = lambda s: re.sub(r"\D", "", s or "")
    said = str(chat_id or "")
    if "@broadcast" in said or "@newsletter" in said:
        return False, "a broadcast list is one-way and a channel is not a conversation"
    if "@g.us" in said:
        adopted = [digits(g) for g in (env.get("HEYPHONY_WHATSAPP_GROUPS") or "").split(",") if digits(g)]
        if digits(said) not in adopted:
            return False, ("this group was not adopted: name it in HEYPHONY_WHATSAPP_GROUPS, because a room "
                           "the human did not adopt is not a room the agent answers in")
        if not participant:
            return False, "a group message has to name the member who sent it"
        raw = env.get("HEYPHONY_WHATSAPP_WHITELIST")
        if not raw:
            return False, "whitelist unset, so no number is allowed"
        allowed = [digits(p) for p in raw.split(",")]
        if digits(participant) not in allowed:
            return False, f"a member who is not on the whitelist: {participant}"
        return True, "adopted group, and the speaker is whitelisted"
    raw = env.get("HEYPHONY_WHATSAPP_WHITELIST")
    if not raw:
        return False, "whitelist unset, so no number is allowed"
    allowed = [digits(p) for p in raw.split(",")]
    return (True, "ok") if digits(chat_id) in allowed else (False, f"unlisted sender: {chat_id}")
