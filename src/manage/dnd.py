"""dnd: do not disturb, and the honest split between what a carrier can do and what we can.

dnd is incoming only. it does not touch a call we place or a text we send, and it is not a second
allowlist: the allowlist decides who may reach the agent at all, and dnd decides whether this hour is a
bad time for the ones who may.

the split that matters is the one nobody likes. two levers exist and only one of them works while the
host is asleep:

    carrier   forward to voicemail at the carrier, or use the carrier's own do-not-disturb. the phone
              stops ringing, the caller hears voicemail, and the host can be off. needs a forwarding
              rule or a carrier feature, which is `new`'s territory rather than this file's.
    ours      we do not answer and we do not notify. the caller still hears ringback until the carrier
              gives up, because a program that is not running cannot tell a switchboard anything.

so the default action is `carrier`, the `refuse` action is offered for a host that is awake and wants
the caller to hear a polite no, and the queue action stores the message without waking anybody. every
answer names which lever it used.
"""
import datetime
import json
import os
from pathlib import Path

MODES = ("off", "all", "unknown", "hours")
CHANNELS = ("calls", "texts", "voicemail")
ACTIONS = ("carrier", "queue", "refuse")
DEFAULT_MODE = "off"

MEANS = {
    "off": "nothing is held back",
    "all": "everyone in scope is held back, listed numbers included unless `allow_listed` says otherwise",
    "unknown": "a sender who is not on the allowlist is held back, so the people you know still reach you",
    "hours": "held back between `from` and `to` in the host's own clock, wrapping midnight when from > to",
}

REFUSED = {
    "silent-drop": "a held-back text is stored or refused out loud, never dropped without a record",
    "dnd-on-outbound": "dnd is incoming only: a call the agent places is the agent's own decision",
    "ring-while-asleep": ("a sleeping host cannot stop a phone ringing, so the carrier lever is named "
                          "instead of being implied"),
    "dnd-as-consent": "being on the allowlist is consent to be reachable, not consent to be woken",
}


def policy_path(path=None):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(path or os.environ.get("HEYPHONY_DND") or base / "heyphony" / "dnd.json")


def default_policy():
    return {"mode": DEFAULT_MODE, "channels": list(CHANNELS), "from": "22:00", "to": "07:00",
            "action": "carrier", "allow_listed": True}


def load(path=None):
    target = policy_path(path)
    policy = default_policy()
    if not target.is_file():
        return policy
    try:
        stored = json.loads(target.read_text())
    except (ValueError, OSError):
        policy["broken"] = True
        return policy
    if isinstance(stored, dict):
        policy.update({k: v for k, v in stored.items() if k in policy})
    if policy.get("mode") not in MODES:
        policy["mode"] = DEFAULT_MODE
        policy["broken_mode"] = True
    return policy


def save(policy, path=None):
    target = policy_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(policy, indent=1, sort_keys=True) + "\n")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def _minutes(text):
    try:
        hours, _, mins = str(text).partition(":")
        return int(hours) * 60 + int(mins or 0)
    except (TypeError, ValueError):
        return None


def in_hours(policy, now=None):
    """inside the window, wrapping midnight when from is later than to."""
    start, end = _minutes(policy.get("from")), _minutes(policy.get("to"))
    if start is None or end is None:
        return False
    now = now or datetime.datetime.now()
    minute = now.hour * 60 + now.minute
    if start == end:
        return False
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def decide(sender, channel="texts", policy=None, now=None, listed=None):
    """is this arrival held back, and by which lever. `listed` is the allowlist's answer when known."""
    policy = policy or load()
    answer = {"sender": sender, "channel": channel, "active": False, "action": "let it through",
              "why": MEANS.get(policy.get("mode"), MEANS["off"]), "lever": None, "mode": policy.get("mode")}
    if policy.get("mode") == "off":
        return answer
    if channel not in (policy.get("channels") or []):
        answer["why"] = "this mode holds back {} only, and {} is not one of them".format(
            ", ".join(policy.get("channels") or []), channel)
        return answer
    if policy.get("allow_listed", True) and listed:
        answer["why"] = "this sender is on the allowlist, and a listed number is not held back by dnd"
        return answer
    mode = policy.get("mode")
    if mode == "unknown" and listed is not False:
        answer["why"] = "unknown mode needs the allowlist's answer to know who is a stranger"
        return answer
    if mode == "hours" and not in_hours(policy, now):
        answer["why"] = "outside the window {} to {}".format(policy.get("from"), policy.get("to"))
        return answer
    action = policy.get("action") or "carrier"
    answer.update({"active": True, "action": action, "lever": "carrier" if action == "carrier" else "ours"})
    answer["why"] = {
        "carrier": "held back at the carrier: the phone does not ring and the host can be asleep",
        "queue": "stored without waking anybody, so it is answered when the host next runs",
        "refuse": "refused out loud by a host that is awake, which a sleeping host cannot do",
    }[action]
    return answer


def apply(policy, action, value=None):
    """one edit, and the answer says what changed."""
    policy = dict(policy)
    if action == "mode" and value in MODES:
        policy["mode"] = value
        return policy, {"ok": True, "changed": "mode", "to": value}
    if action == "action" and value in ACTIONS:
        policy["action"] = value
        return policy, {"ok": True, "changed": "action", "to": value}
    if action == "hours" and value and ":" in str(value):
        start, _, end = str(value).partition("-")
        if _minutes(start) is None or _minutes(end) is None:
            return policy, {"ok": False, "why": "hours wants HH:MM-HH:MM"}
        policy["from"], policy["to"] = start.strip(), end.strip()
        return policy, {"ok": True, "changed": "hours", "to": "{} to {}".format(policy["from"], policy["to"])}
    if action == "channel" and value in CHANNELS:
        channels = list(policy.get("channels") or [])
        if value in channels:
            channels.remove(value)
        else:
            channels.append(value)
        policy["channels"] = channels
        return policy, {"ok": True, "changed": "channels", "to": channels}
    if action == "allow-listed" and value in ("on", "off", True, False):
        policy["allow_listed"] = str(value) in ("on", "True", "true")
        return policy, {"ok": True, "changed": "allow_listed", "to": policy["allow_listed"]}
    return policy, {"ok": False, "why": "no such action: {} (modes: {}, actions: {})".format(
        action, ", ".join(MODES), ", ".join(ACTIONS))}


def explain(policy=None):
    policy = policy or load()
    said = "dnd is {}: {}".format(policy.get("mode"), MEANS.get(policy.get("mode"), ""))
    if policy.get("mode") == "hours":
        said += " ({} to {})".format(policy.get("from"), policy.get("to"))
    said += "; channels: {}; action: {}".format(", ".join(policy.get("channels") or []) or "none",
                                                policy.get("action"))
    if policy.get("broken"):
        said += "; the stored file could not be read, so this is the default and nothing is held back"
    return said
