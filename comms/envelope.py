"""one envelope, many carriers. the umbrella's only real idea.

each folder at the branch root is a lane: it knows its own carrier, its own gate
and its own honest state. this module is what they have in common - the shape a
message has after it arrives, the refusal list nobody may improvise around, and
the rule that unset credentials close a lane instead of opening it.

state values, defined once and used everywhere:
  verified  tested live, with the evidence named
  designed  the shape exists, nothing has run
  closed    credentials unset. unset is closed, never open
  refused   a real blocker stands and wiring will not remove it
"""
import os

KEYS = ("id", "channel", "direction", "sender", "recipient", "subject",
        "body", "media", "at", "thread", "reply_to", "raw")

REFUSED = {
    "otp-by-did": "a voip did is refused as a verification channel, so no lane may promise otherwise",
    "sms-over-sip": "carriers do not hand texts to a sip endpoint; texts arrive as provider events",
    "group-reply": "a group is never whitelisted: the agent answers people who asked it, not a room that did not",
    "social-reply": "a monitoring lane with a mouth is a spam bot; watching is intake, replying is a human decision",
    "api-for-free": "no official api and no paid access means no lane, not a scraper wearing borrowed cookies",
}

RULES = [
    "unset credentials close a lane, they never open it",
    "a config file is not proof; a lane is proven by one real message",
    "text-is-not-the-message; a photo with no caption is still somebody asking",
    "renders, never publishes, except streaming where the human presses go live",
]


def envelope(channel, **fields):
    """the one shape. unknown fields stay in raw rather than being dropped.

    an id the caller names is the id, because a carrier's own id is the only one that survives a retry: the
    generated fallback is `channel:at:sender`, which collides for two messages from one person in one second.
    """
    known = {k: fields.pop(k, None) for k in KEYS[1:] if k in fields}
    named = fields.pop("id", None)
    known.setdefault("direction", "inbound")
    known.setdefault("raw", fields or None)
    known["channel"] = channel
    known["id"] = named or f"{channel}:{known.get('at')}:{str(known.get('sender'))[:32]}"
    return {"id": known.pop("id"), **{k: known.get(k) for k in KEYS if k != "id"}}


def gates(spec):
    g = spec.get("gate") or ()
    return (g,) if isinstance(g, str) else tuple(g)


# the ladder, weakest to strongest. `built` is the rung this page was missing: the gate and the
# intake are in this tree and the suite drives them, and no message from the real carrier has arrived.
# without it every implemented lane had to call itself `designed`, which reads as "not set up yet"
# to anybody who did not write the vocabulary.
STATES = ("designed", "built", "verified", "closed", "refused")
MEANS = {
    "designed": "the gate and the payload shape were read from the carrier's own documentation",
    "built": "the gate and the intake are here, and this branch's suite drives them; no real message yet",
    "verified": "one real message arrived and was stored, and the evidence is named",
    "closed": "the secret is unset. unset is closed, never open",
    "refused": "this carrier cannot be reached this way, and the reason is the refusal",
}


def state_for(spec, env=None, receipt=None):
    """closed when the gate is unset. a lane nobody opened is not 'ready'.

    `verified` is not a rung a LANE dict can claim: it needs a receipt, which is a stored message with an
    id, so the rung is earned by evidence rather than asserted by the lane that wants it.
    """
    claimed = spec.get("state", "designed")
    if claimed not in STATES:
        raise ValueError(f"{spec.get('name')} claims state {claimed!r}; the rungs are {', '.join(STATES)}")
    if claimed == "verified":
        raise ValueError(f"{spec.get('name')} claims verified in its dict; a receipt earns that rung, not a claim")
    env = env if env is not None else os.environ
    if claimed == "refused":
        return {"lane": spec.get("name"), "state": "refused", "why": spec.get("evidence")}
    missing = [g for g in gates(spec) if not env.get(g)]
    if missing:
        said = {"lane": spec.get("name"), "state": "closed", "missing": missing,
                "why": "credentials unset. unset is closed, never open"}
        if receipt:
            said["receipt"] = {"envelope_id": receipt.get("envelope_id"), "evidence": receipt.get("evidence")}
            said["why"] += "; a receipt is on file, so the gate closing now is not the same as never having run"
        return said
    if receipt:
        return {"lane": spec.get("name"), "state": "verified", "envelope_id": receipt.get("envelope_id"),
                "evidence": receipt.get("evidence"), "means": MEANS["verified"],
                "why": f"one real message is stored as {receipt.get('envelope_id')} and the receipt names where to see it"}
    return {"lane": spec.get("name"), "state": claimed, "evidence": spec.get("evidence"),
            "means": MEANS[claimed]}
