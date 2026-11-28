"""barring: what this number refuses, by class, by number and by the kind of line it is.

the allowlist is an admission policy: who may reach the agent at all, closed until a human says
otherwise. barring sits on top of it and answers the other question, the one a phone has carried since
before any of this: which kinds of calls and texts are not welcome here.

    classes    all_outgoing, international, international_except_home, premium_rate, all_incoming,
               incoming_roaming, blocklist, by_type
    numbers    an exact list, normalized the way the allowlist normalizes, so a format cannot slip past
    types      a line type from src/lookup/line_type.py, so "no voip numbers" is a rule a person can set
    virtual    one bit for the ranges a regulator designates for services rather than for a line

two honesty rules shape the file. barring is opt-in and the default bars nothing, because the allowlist
already closes the door and a second closed door on the same hinge is how somebody gets locked out of
their own number. and a class that this build cannot enforce says so instead of appearing to work:
`premium_rate` needs a premium range in the market table, and where the table has none the class is
declared and reported as unenforced rather than quietly doing nothing.

enforcement is asked in two places and nowhere else: the catcher asks before an arrival is stored, and
the outgoing rails ask before a call or a text leaves. one policy, one answer, no component remembering
to filter.
"""
import json
import os
from pathlib import Path

from src.lookup import line_type
from src.manage import allow

CLASSES = ("all_outgoing", "international", "international_except_home", "premium_rate",
           "all_incoming", "incoming_roaming", "blocklist", "by_type")
DIRECTIONS = ("incoming", "outgoing")

MEANS = {
    "all_outgoing": "nothing leaves this number: no text, no call, no voicemail",
    "international": "no number outside the home country, in the direction it applies to",
    "international_except_home": "as international, but a home-country number dialled in international "
                                 "format is allowed",
    "premium_rate": "no premium-rate range, which needs a market table that names one",
    "all_incoming": "nothing arrives: the door the allowlist guards is shut before the allowlist is asked",
    "incoming_roaming": "incoming calls while this host is registered abroad, which is a carrier fact "
                        "this build cannot see",
    "blocklist": "the exact numbers on `block_numbers`",
    "by_type": "the line types on `block_types`, plus every range designated for services when "
               "`block_virtual` is on",
}

REFUSED = {
    "bar-by-default": ("barring bars nothing until a human turns a class on. the allowlist already closes "
                       "the door, and two closed doors on one hinge is how a number locks itself out"),
    "guess-a-type": "a number whose market has no table is never barred by type, because unknown is not a type",
    "bar-as-consent": "barring is a rule about kinds of traffic, never a claim about who somebody is",
    "silent-class": "a class this build cannot enforce is reported as unenforced, not as working",
}


def policy_path(path=None):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(path or os.environ.get("HEYPHONY_BARRING") or base / "heyphony" / "barring.json")


def default_policy():
    return {"classes": [], "block_numbers": [], "block_types": [], "block_virtual": False,
            "home": None, "allow_listed": True}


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
    policy["classes"] = [c for c in policy.get("classes") or [] if c in CLASSES]
    policy["block_types"] = [t for t in policy.get("block_types") or [] if t in line_type.LINE_TYPES]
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


def _home(policy):
    return policy.get("home") or "NANP"


def barred(number, direction="incoming", policy=None, answer=None, klass=None, path=None):
    """the one question the catcher and the outgoing rails both ask.

    `answer` is a line_type.type_of result when one has already been read, and `klass` is the lookup's
    own class when the caller has it (premium and non-geographic come from there).
    """
    policy = policy or load(path)
    out = {"number": number, "direction": direction, "blocked": False, "class": None, "why": None,
           "policy": {"classes": policy.get("classes"), "block_types": policy.get("block_types"),
                      "block_virtual": policy.get("block_virtual")}}
    if direction not in DIRECTIONS:
        out["why"] = "direction must be one of {}".format(", ".join(DIRECTIONS))
        return out
    if policy.get("allow_listed", True) and policy.get("allow_numbers") and number in policy["allow_numbers"]:
        out["why"] = "this number is on the allowlist, and a listed number is never barred"
        return out
    classes = policy.get("classes") or []

    # the exact list first: a person who typed this number in meant it
    if "blocklist" in classes or policy.get("block_numbers"):
        if allow.normalize_number(number) in [allow.normalize_number(n) for n in policy.get("block_numbers") or []]:
            out.update({"blocked": True, "class": "blocklist",
                        "why": "this exact number is on the blocklist"})
            return out

    # then the kind of line, which needs the table and never guesses
    if "by_type" in classes and (policy.get("block_types") or policy.get("block_virtual")):
        answer = answer if answer is not None else line_type.type_of(number)
        if answer.get("line_type") and answer["line_type"] in (policy.get("block_types") or []):
            out.update({"blocked": True, "class": "by_type",
                        "why": "the {} table says this range is {}".format(answer.get("market"),
                                                                           answer["line_type"])})
            return out
        if policy.get("block_virtual") and line_type.is_virtual(answer):
            out.update({"blocked": True, "class": "by_type",
                        "why": "the range is designated for location-independent services"})
            return out
        if not answer.get("line_type"):
            out["type_unknown"] = answer.get("withheld", {}).get("line_type")

    # then the carrier-service classes
    if "premium_rate" in classes and klass == "premium":
        out.update({"blocked": True, "class": "premium_rate", "why": "the lookup classifies this number as premium"})
        return out
    if direction == "outgoing":
        if "all_outgoing" in classes:
            out.update({"blocked": True, "class": "all_outgoing", "why": MEANS["all_outgoing"]})
            return out
        if "international" in classes or "international_except_home" in classes:
            country = allow.country_of(number)
            if country and country != _home(policy):
                out.update({"blocked": True, "class": "international",
                            "why": "this number is {}, and the home country here is {}".format(country, _home(policy))})
                return out
    else:
        if "all_incoming" in classes:
            out.update({"blocked": True, "class": "all_incoming", "why": MEANS["all_incoming"]})
            return out
    out["why"] = "nothing on this policy bars it"
    return out


def apply(policy, action, value=None):
    policy = json.loads(json.dumps(policy))
    if action in ("class", "unclass") and value in CLASSES:
        classes = list(policy.get("classes") or [])
        if action == "class" and value not in classes:
            classes.append(value)
        if action == "unclass":
            classes = [c for c in classes if c != value]
        policy["classes"] = classes
        return policy, {"ok": True, "changed": "classes", "to": classes}
    if action in ("block", "unblock"):
        number = allow.normalize_number(value)
        if not number:
            return policy, {"ok": False, "why": "not a number this file can read: {}".format(value)}
        numbers = list(policy.get("block_numbers") or [])
        if action == "block" and number not in numbers:
            numbers.append(number)
        if action == "unblock":
            numbers = [n for n in numbers if n != number]
        policy["block_numbers"] = numbers
        return policy, {"ok": True, "changed": "block_numbers", "to": numbers}
    if action in ("block-type", "unblock-type"):
        if value not in line_type.LINE_TYPES:
            return policy, {"ok": False, "why": "not a line type here: {} (types: {})".format(
                value, ", ".join(line_type.LINE_TYPES))}
        types = list(policy.get("block_types") or [])
        if action == "block-type" and value not in types:
            types.append(value)
        if action == "unblock-type":
            types = [t for t in types if t != value]
        policy["block_types"] = types
        if types and "by_type" not in policy["classes"]:
            policy["classes"] = list(policy.get("classes") or []) + ["by_type"]
        return policy, {"ok": True, "changed": "block_types", "to": types,
                        "means": "barring by type is on, because a type with no class behind it is a note"}
    if action == "block-virtual" and str(value) in ("on", "off", "true", "false"):
        policy["block_virtual"] = str(value) in ("on", "true")
        if policy["block_virtual"] and "by_type" not in policy.get("classes", []):
            policy["classes"] = list(policy.get("classes") or []) + ["by_type"]
        return policy, {"ok": True, "changed": "block_virtual", "to": policy["block_virtual"]}
    if action == "home" and value:
        country = allow.region(value)
        if not country:
            return policy, {"ok": False, "why": "not a country this file can read: {}".format(value)}
        policy["home"] = country
        return policy, {"ok": True, "changed": "home", "to": country}
    if action == "allow-listed" and str(value) in ("on", "off", "true", "false"):
        policy["allow_listed"] = str(value) in ("on", "true")
        return policy, {"ok": True, "changed": "allow_listed", "to": policy["allow_listed"]}
    return policy, {"ok": False, "why": "no such action: {} (classes: {})".format(action, ", ".join(CLASSES))}


def unenforced(policy=None):
    """the classes that are on and cannot actually be enforced here, with the reason."""
    policy = policy or load()
    out = []
    if "premium_rate" in (policy.get("classes") or []):
        out.append({"class": "premium_rate",
                    "why": ("no market table here names a premium range, so this class only bites when the "
                            "lookup's own classifier says premium")})
    if "incoming_roaming" in (policy.get("classes") or []):
        out.append({"class": "incoming_roaming",
                    "why": "whether this host is registered abroad is a carrier fact this build cannot see"})
    return out


def explain(policy=None):
    policy = policy or load()
    classes = policy.get("classes") or []
    if not classes:
        said = "nothing is barred: barring is opt-in, and the allowlist is the door that starts closed"
    else:
        said = "barred: " + "; ".join(MEANS.get(c, c) for c in classes)
    types = policy.get("block_types") or []
    if types:
        said += ". line types refused: {}".format(", ".join(types))
    if policy.get("block_virtual"):
        said += ". ranges designated for location-independent services are refused"
    numbers = policy.get("block_numbers") or []
    if numbers:
        said += ". {} exact number{} on the list".format(len(numbers), "" if len(numbers) == 1 else "s")
    gaps = unenforced(policy)
    if gaps:
        said += ". on but not enforceable here: " + "; ".join(g["class"] for g in gaps)
    return said
