"""otp: a verification code in a message, found the way a phone finds one, and treated as what it is.

a phone does this in the notification shade: it reads an sms, decides whether the text is a code, and if it
is it offers the digits instead of the paragraph. that is the whole feature, and the reason it is worth
having here is that a code arriving is a moment with a deadline: the signup is waiting, the code expires,
and an agent that files it as an ordinary message finds it four minutes late.

the hard part is not finding digits, it is not finding the wrong ones. an sms is full of numbers that are
not codes: a phone number, an amount, a tracking number, a date, a year, an order id, a street address. so
the rule is a keyword near the digits, and the digits have to survive a list of shapes that are somebody
else's number. two candidates near one keyword is not a guess to make: it is refused out loud, because
picking wrong here means typing a stranger's phone number into a login form.

and a code is a secret with a short life. `detect` says so, `redacted` is what a log or a digest should
store, and `relay` refuses to carry one anywhere except to the owner who asked for it, because a code
quoted into a group is a code given away.

`open_code` and `use` are the other half, and they exist because a code that is only found is a code somebody
still has to carry: a signup is waiting, and the agent that reads the code is the thing that has to hand it
over. so a code is held for one purpose, for a few minutes, and once. the purpose is part of the key, because
two signups running at once must not swap codes, and a second use is refused rather than replayed, because a
code that works twice is a code that was copied somewhere.
"""
import re

# the words a real code arrives with. kept tight on purpose: "number" and "code" alone are too loose, since
# "your order number" is not a verification code, so the phrases are the ones carriers and services actually use.
KEYWORDS = (
    "verification code", "security code", "one-time code", "one time code", "confirmation code",
    "login code", "log in code", "sign in code", "sign-in code", "access code", "passcode", "password",
    "otp", "2fa", "two-factor", "two factor", "authenticate", "authenticator", "verify your",
    "to verify", "use this code", "your code is", "code is", "code:", "pin is", "pin:", "g-",
    # the bare word, last and loosest: "order code 12345" lands here too, which is why it can only ever
    # make a code likely rather than certain
    "code",
)

# a code is short. anything longer is an order id, a tracking number, or a phone number.
CODE_SHAPES = (
    (re.compile(r"(?<![\d+])\d{4,8}(?![\d])"), "digits"),
    (re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]{5,8}(?![A-Za-z0-9]))(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]+"), "letters-and-digits"),
)

# shapes that are somebody else's number, not a code. checked against the candidate's own neighbourhood.
# a telephone number never gets here: a code shape stops at eight digits, and a number is longer than that
# or written with spaces, so the length bound is what refuses it. these are the shapes that fit inside the
# bound and are still somebody else's number.
NOT_A_CODE = (
    # four digits is a pin far more often than a year, so only a plausible year is refused here
    (re.compile(r"^(19|20)\d{2}$"), "a year"),
    (re.compile(r"^0\d+$"), "a leading-zero id"),
)

# the phrases that make a code certain rather than likely. "code" alone does not, because an order code and
# a coupon code are codes too and neither opens an account.
STRONG_WORDS = ("verification code", "security code", "one-time code", "one time code", "otp", "2fa",
                "two-factor", "two factor", "passcode", "confirmation code", "login code", "sign in code")

WINDOW = 60          # how close the keyword has to be, in characters
SENSITIVE = "a one-time code: it opens an account for a few minutes and it is not a message to forward"


def _windows(body):
    """the spans of text a keyword sits in, so a code is only looked for where a code would be."""
    low = body.lower()
    spans = []
    for word in KEYWORDS:
        start = 0
        while True:
            at = low.find(word, start)
            if at < 0:
                break
            spans.append((max(0, at - WINDOW), min(len(body), at + len(word) + WINDOW)))
            start = at + len(word)
    return spans


def _candidates(body, spans):
    """every short alphanumeric run inside a keyword's window, with why each one might not be a code."""
    found = []
    for shape, kind in CODE_SHAPES:
        for match in shape.finditer(body):
            said = match.group(0)
            if not any(start <= match.start() < end for start, end in spans):
                continue
            why_not = None
            for pattern, reason in NOT_A_CODE:
                if pattern.match(said):
                    why_not = reason
                    break
            # a number glued to a currency sign, a url, or an address is not a code
            before = body[max(0, match.start() - 1):match.start()]
            after = body[match.end():match.end() + 1]
            if before in ("$", "€", "£", "#", "/", "@", ".") or after in ("%", "/", "@"):
                why_not = why_not or "part of an amount, an id or an address"
            found.append({"code": said, "kind": kind, "at": match.start(),
                          "why_not": why_not, "distance": _distance(match.start(), spans)})
    return found


def _distance(at, spans):
    best = 10 ** 6
    for start, end in spans:
        if start <= at < end:
            return 0
        best = min(best, min(abs(at - start), abs(at - end)))
    return best


def detect(body, sender=None, subject=None):
    """the code in this message, or an honest no. never a best guess dressed as an answer."""
    text = f"{subject or ''}\n{body or ''}".strip()
    said = {"found": False, "code": None, "kind": "none", "confidence": "none",
            "sensitive": False, "sender": sender,
            "means": "no code: this reads as an ordinary message"}
    if not text:
        return {**said, "why": "an empty message carries no code"}
    spans = _windows(text)
    if not spans:
        return {**said, "why": "no verification wording, and digits alone are somebody else's number"}
    candidates = _candidates(text, spans)
    usable = [c for c in candidates if not c["why_not"]]
    if not usable:
        return {**said, "why": ("the numbers near the wording are a phone number, an amount, an id or a date, "
                                "so none of them is a code"),
                "rejected": candidates}
    usable.sort(key=lambda c: (c["distance"], c["at"]))
    best = usable[0]
    tied = [c for c in usable[1:] if c["distance"] == best["distance"] and c["code"] != best["code"]]
    if tied:
        return {**said, "why": ("two codes sit as close to the wording as each other, so nothing is picked: "
                                "reading the wrong one means typing it into a login form"),
                "candidates": [c["code"] for c in usable]}
    strong = any(word in text.lower() for word in STRONG_WORDS)
    return {"found": True, "code": best["code"], "kind": best["kind"],
            "confidence": "certain" if strong and best["distance"] == 0 else "likely",
            "sensitive": True, "sender": sender,
            "why": "a code near the wording a code arrives with",
            "means": SENSITIVE}


def redacted(body, code=None, show=2):
    """the body with the code masked, which is what a log, a digest or a shared card should keep."""
    text = str(body or "")
    said = str(code or "").strip()
    if not said:
        return text
    if len(said) <= show:
        return text.replace(said, "*" * len(said))
    masked = said[:show] + "*" * (len(said) - show)
    return text.replace(said, masked)


# a code is good for minutes, not for a session. the number is the one services actually use; it is short on
# purpose, and an expired code is refused rather than offered with a warning.
DEFAULT_TTL = 300
USE_REFUSED = {
    "expired": "the code expired before it was used: the service has already sent another, or will",
    "used": "the code was already used once, and a code that works twice is a code that was copied somewhere",
    "purpose": "this code was read for a different purpose, and swapping two signups is how the wrong account opens",
    "none": "there is no code held for this purpose",
}


def open_code(detected, purpose, now=None, ttl=DEFAULT_TTL):
    """hold a found code for the one thing that asked for it, and hand back the handle rather than the code."""
    import time as _time
    if not (detected or {}).get("found"):
        return {"ok": False, "why": "none", "detail": USE_REFUSED["none"]}
    said = str(purpose or "").strip()
    if not said:
        return {"ok": False, "why": "purpose", "detail": "a code is held for a purpose: name the signup it is for"}
    issued = now if now is not None else int(_time.time())
    return {"ok": True, "purpose": said, "code": detected["code"], "issued_at": int(issued),
            "expires_at": int(issued) + int(ttl), "used": False, "ttl": int(ttl),
            "masked": redacted(detected["code"], detected["code"]),
            "means": "held for one purpose and a few minutes; use() spends it once"}


def use(held, purpose, now=None):
    """spend the held code on the purpose it was opened for. once, before it expires, or not at all."""
    import time as _time
    if not (held or {}).get("ok"):
        return {"ok": False, "why": "none", "detail": USE_REFUSED["none"]}
    if str(purpose or "").strip() != held.get("purpose"):
        return {"ok": False, "why": "purpose", "detail": USE_REFUSED["purpose"]}
    at = now if now is not None else int(_time.time())
    if held.get("used"):
        return {"ok": False, "why": "used", "detail": USE_REFUSED["used"]}
    if at >= int(held.get("expires_at") or 0):
        return {"ok": False, "why": "expired", "detail": USE_REFUSED["expired"]}
    held["used"] = True
    return {"ok": True, "code": held["code"], "purpose": held["purpose"],
            "expires_at": held["expires_at"], "means": "spent: this handle cannot produce it again"}


def relay(detected, channel=None, to=None, owner=None):
    """whether a code may be carried anywhere. it may go to the owner who asked for it and nowhere else."""
    if not (detected or {}).get("found"):
        return {"ok": True, "why": "nothing to protect: this is not a code"}
    said = str(channel or "").strip().lower()
    if said in ("whatsapp", "telegram", "signal", "line", "viber", "discord", "slack") and str(to or "").find("@g.us") >= 0:
        return {"ok": False, "why": "a group is not a place to say a code: everybody in it would have it"}
    if said in ("broadcast", "newsletter"):
        return {"ok": False, "why": "a one-way list is not a place to say a code"}
    if owner is not None and to is not None and str(to) != str(owner):
        return {"ok": False, "why": f"a code goes to {owner} and nobody else, and this is addressed to {to}"}
    return {"ok": True, "why": "the owner asked for it, so it can be said on the surface they are on"}
