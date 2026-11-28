"""fdn: fixed dial numbers, a list with no modes and nothing that can widen it.

on a sim, fdn is the list the handset may dial and nothing else, written with pin2 and enforced by the
baseband. a number running on this package has no sim to ask, so the same list is enforced at the door,
on the side the owner asked for: a fixed set of numbers that may reach this line, and everything else
refused whatever the allowlist says. the allowlist is a policy with modes and countries; fdn is one
list, it wins over the allowlist, and that is the whole of its design.

    on         whether the list is in force at all. off by default, like barring, because the
               allowlist is already the closed door
    direction  `incoming` (the default) or `both`. on a real sim it is outgoing; here the incoming
               side is the one a process can actually hold, and `both` is offered because a list that
               restricts what the agent dials is the other half of the same idea
    numbers    e164 only. a shortcode, a brand name or a bare national number is refused at the edit,
               because a fixed list that quietly holds something un-dialable is a list that fails open

two things this file will not pretend. an empty list while `on` admits nobody, which is what "fixed"
means. and this is not the sim's fdn: turning it on here does not stop the handset in somebody's pocket
from dialling, and a carrier that offers real fdn needs pin2 and a provisioning step this package does
not have.
"""
import json
import os
from pathlib import Path

from src.manage import allow

DIRECTIONS = ("incoming", "both")
DEFAULT_DIRECTION = "incoming"

REFUSED = {
    "fdn-is-not-the-sims": "this list is enforced at our door. the handset's own fdn is written with pin2 "
                           "by the carrier and cannot be set from here",
    "a-name-on-a-fixed-list": "fdn holds numbers. a brand or a shortcode is not a number this package "
                              "can dial or match, and admitting it would be a list that fails open",
    "widening-it": "the allowlist cannot add to fdn. a list that another policy can extend is not fixed",
    "an-empty-list-is-not-open": "an empty fdn list while it is on admits nobody. that is what fixed means",
}


def policy_path(path=None):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(path or os.environ.get("HEYPHONY_FDN") or base / "heyphony" / "fdn.json")


def default_policy():
    return {"on": False, "direction": DEFAULT_DIRECTION, "numbers": []}


def _clean(numbers):
    """e164, normalized, first spelling wins, order kept: a list somebody wrote is a list they can read."""
    out = []
    for raw in numbers or []:
        number = allow.normalize_number(raw)
        if number and number not in out:
            out.append(number)
    return out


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
    policy["on"] = bool(policy.get("on"))
    policy["direction"] = policy.get("direction") if policy.get("direction") in DIRECTIONS else DEFAULT_DIRECTION
    policy["numbers"] = _clean(policy.get("numbers"))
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


def in_force(policy, direction):
    """off, or on for the other side of the line, is not in force. nothing else widens it."""
    if not policy.get("on"):
        return False
    if policy.get("direction") == "both":
        return True
    return policy.get("direction") == direction


def decide(sender, direction="incoming", policy=None, path=None):
    """(allowed, why) for one number, asked at the door before the allowlist is even consulted."""
    policy = load(path) if policy is None else policy
    if not in_force(policy, direction):
        return True, "fdn-is-off"
    numbers = policy.get("numbers") or []
    if not numbers:
        return False, "an empty fdn list while it is on admits nobody"
    number = allow.normalize_number(sender)
    if not number:
        return False, "fdn holds numbers, and this sender is not one"
    if number in numbers:
        return True, "on-the-fixed-list"
    return False, f"not on the fixed list of {len(numbers)}"


def barred(number, policy=None, path=None):
    """the outgoing half, for `both`: a target the list does not hold is refused before a call is placed."""
    policy = load(path) if policy is None else policy
    if not in_force(policy, "outgoing"):
        return {"blocked": False, "why": "fdn does not restrict what this line dials"}
    allowed, why = decide(number, "outgoing", policy)
    return {"blocked": not allowed, "why": why, "list": len(policy.get("numbers") or [])}


def apply(policy, action, value=None):
    """the edits, one verb each, and a refusal that names what was wrong instead of storing it."""
    action = (action or "").strip().lower()
    if action in ("on", "off"):
        policy["on"] = action == "on"
        return policy, {"ok": True, "on": policy["on"]}
    if action == "direction":
        wanted = (value or "").strip().lower()
        if wanted not in DIRECTIONS:
            return policy, {"ok": False, "why": f"direction is one of {list(DIRECTIONS)}"}
        policy["direction"] = wanted
        return policy, {"ok": True, "direction": wanted}
    if action in ("add", "remove"):
        number = allow.normalize_number(value)
        if not number:
            return policy, {"ok": False, "why": REFUSED["a-name-on-a-fixed-list"]}
        numbers = policy.get("numbers") or []
        if action == "add":
            policy["numbers"] = _clean(numbers + [number])
            return policy, {"ok": True, "added": number, "list": len(policy["numbers"])}
        policy["numbers"] = [n for n in numbers if n != number]
        return policy, {"ok": True, "removed": number, "list": len(policy["numbers"])}
    if action == "clear":
        policy["numbers"] = []
        return policy, {"ok": True, "list": 0, "means": REFUSED["an-empty-list-is-not-open"]
                        if policy.get("on") else "the list is empty and fdn is off"}
    return policy, {"ok": False, "why": f"no such action: {action}"}


def explain(policy=None):
    policy = load() if policy is None else policy
    if not policy.get("on"):
        return "fdn is off: nothing is fixed, and the allowlist decides alone"
    numbers = policy.get("numbers") or []
    side = "every direction" if policy.get("direction") == "both" else "arrivals"
    if not numbers:
        return f"fdn is on for {side} with an empty list, so nothing gets through"
    return (f"fdn is on for {side}: {len(numbers)} number(s) and nothing else. the allowlist cannot add to "
            f"it, and the handset's own fdn is still the carrier's to set, with pin2")
