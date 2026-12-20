"""the card: one person, every lane, and the conversation they already had.

this module lives under recognica, the contact book, because a card is an entry in somebody's
address book rather than a feature of a catcher. the shelves decide more than storage: an entry
under humans/owner is the person the agent serves, an entry under humans/people is somebody it
talks to, and an entry under agents is a peer that is also software. a single flat list cannot tell
those apart, and delegation means the difference matters more than the message.

the reason this module exists is a small failure everybody has lived through: the same person writes
on email, then on telegram, then on a slack dm, and each arrival lands as a stranger. the agent asks
what was already answered, the human pastes the other chat in, and the whole point of having one
agent collapses into being nine inboxes with one memory.

a card fixes that at the seam rather than in a prompt. it is a small record of a person - a name, the
handles they use per carrier, an optional note - and because every lane produces the same envelope,
a message from any handle resolves to the same card. the digest is then the thing the human was doing
by hand: the last few things said across all of them, in one order.

three rules keep it honest, and they are all about not inventing a person:

a handle belongs to one card. a second card claiming it is a merge, and a merge needs its name typed,
because merging the wrong two people is impersonation with extra steps.
an unknown sender is not a card yet. intake stores the message; nothing about a stranger implies they
are somebody we already know.
a card is state, not a secret, so it lives where the lane lives: on the host, out of the burn lane.
"""
import functools
import json
import os
import pathlib
import re
import time

# the number's own rails. every carrier is a channel as well, and that list comes from the tree rather than
# from a tuple here: this was nine names typed once, so a handle on line or viber linked and then never
# matched in the digest, which is the worst shape of wrong because nothing said so.
#
# the family is the channels where a handle can BE a phone number. a number is the same person wherever it
# arrives, so these share one namespace: somebody texts from a number and then writes on whatsapp from the
# same number, and the card has to be one card. telegram's numeric chat ids and line's user ids are numbers
# too, which is exactly why they are not here: a chat id is a chat, not a telephone.
NUMBER_FAMILY = ("phone", "sms", "whatsapp", "imessage", "signal")
NUMBER_RAILS = NUMBER_FAMILY

# a whatsapp id is a number with a domain glued on, except when it is a lid, a group, a broadcast list or a
# channel. the first is the same person, the rest are not people at all, and guessing would merge a group
# into somebody's card.
WHATSAPP_NUMBER_DOMAINS = ("@c.us", "@s.whatsapp.net", "@s.whatsapp.net", "@wa.me")
WHATSAPP_NOT_A_PERSON = ("@g.us", "@broadcast", "@newsletter", "@lid")
SCHEMES = ("tel:", "mailto:", "sip:", "sips:", "whatsapp:", "sms:")


@functools.lru_cache(maxsize=1)
def channels():
    """every lane the tree carries, plus the number's rails: a new lane is linkable the day its folder lands."""
    from comms import registry
    return tuple(sorted(set(registry.lanes()) | set(NUMBER_RAILS)))

REFUSED = {
    "silent-merge": "two cards with the same handle is impersonation with extra steps; merge needs its name typed",
    "stranger-card": "an unknown sender is stored, not stitched: being messaged does not make somebody known",
    "group-card": "a group is a room, not a person, so it does not get a card",
    "no-such-lane": "a handle on a lane that does not exist links and never matches, so the channel has to be one the tree carries",
}


def _digits(handle):
    return re.sub(r"[^\d+]", "", str(handle))


def _e164(digits):
    """one number, one spelling: no spaces, no dashes, no 00, and a plus that means what it says."""
    said = str(digits or "").strip()
    if said.startswith("00"):
        said = "+" + said[2:]
    if not said.startswith("+"):
        said = "+" + said
    return said


def _strip_scheme(raw):
    low = raw.lower()
    for scheme in SCHEMES:
        if low.startswith(scheme):
            return raw[len(scheme):].strip()
    return raw


def canonical(channel, handle):
    """the same person writes their number four ways; one of them has to win.

    this is the seam the whole card rests on, so it is the one place that knows the shapes people arrive
    in: a number typed with spaces, the same number with 00 instead of +, a whatsapp jid that is a number
    with a domain on the end, a telegram or whatsapp username with the @ still on it, an address with a
    trailing dot from a bad paste, and tel:/mailto: from a phone's share sheet.
    """
    raw = _strip_scheme(str(handle or "").strip())
    if not raw:
        raise ValueError("empty handle")
    if channel == "email":
        return raw.lower().rstrip(".")
    low = raw.lower()
    if channel == "whatsapp":
        for domain in WHATSAPP_NOT_A_PERSON:
            if low.endswith(domain):
                return raw  # a lid or a room: kept whole, because it is not a telephone
        for domain in WHATSAPP_NUMBER_DOMAINS:
            if low.endswith(domain):
                user = raw[: -len(domain)]
                if re.fullmatch(r"[\d\s+()\-]+", user):
                    return _e164(_digits(user))
                return user.lower()  # a username on whatsapp, not a number
        if re.fullmatch(r"[\d\s+()\-]+", raw):
            return _e164(_digits(raw))
        return raw.lstrip("@")  # a whatsapp username is stored as it is spelled, like every other handle
    if channel in ("phone", "sms"):
        return _e164(_digits(raw))
    if channel == "imessage":
        return raw.lower().rstrip(".") if "@" in raw else _e164(_digits(raw))
    if channel == "signal":
        # signal has three shapes and they must not be confused: a uuid (never re-spelled as a number),
        # a number (a telephone), and a username like ada.42, which is neither and keeps its own spelling
        if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", raw):
            return raw.lower()
        if re.fullmatch(r"[+\d\s()\-]+", raw):
            return _e164(_digits(raw))
        return low.lstrip("@")
    if channel == SLACK_SCOPED:
        said = raw.lstrip("@").replace(":", "/").upper()
        if re.fullmatch(SLACK_KEY, said):
            return said
        if re.fullmatch(r"[UW][A-Z0-9]{2,}", said):
            return said  # a user id with no workspace: kept, and refused as a key when linking
        return said
    if channel in ID_ONLY_CHANNELS:
        said = raw.lstrip("@")
        if not re.fullmatch(DISCORD_ID, said):
            raise ValueError(
                f"{channel} is keyed by the account id, not the username: {said!r} can be changed by its owner "
                "and would point at nobody after a rename, so give the numeric id")
        return said
    if channel in CASE_INSENSITIVE_HANDLES:
        return low.lstrip("@")  # a username nobody can tell apart by case
    return raw.lstrip("@")  # an exact id: slack's U024BE7LH and line's U1234 are not lower case names


def number_of(channel, handle):
    """the telephone number this handle is, or None. only the number family has one."""
    if channel not in NUMBER_FAMILY:
        return None
    try:
        said = canonical(channel, handle)
    except ValueError:
        return None
    return said if re.fullmatch(r"\+\d{6,15}", said) else None


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-") or "card"


KIND_HUMAN = "human"
KIND_AGENT = "agent"
ROLE_OWNER = "owner"
ROLE_CONTACT = "contact"


def unique_id(cards, name):
    """two people called sam are two people. the id is the identity, so a collision gets a number rather
    than silently overwriting the first card's file."""
    base = _slug(name)
    taken = {card.get("id") for card in (cards or [])}
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def new(name, handles=None, note="", now=None, kind=KIND_HUMAN, role=ROLE_CONTACT, cards=None):
    """a new card is a contact, not the owner. whoever the agent serves is named, never inferred."""
    card = {"id": unique_id(cards, name), "name": str(name).strip(), "handles": {}, "note": note,
            "kind": kind, "role": role if kind == KIND_HUMAN else None,
            "created_at": now if now is not None else int(time.time())}
    for channel, values in (handles or {}).items():
        channel = str(channel).strip().lower()
        if channel not in channels():
            raise ValueError(f"no such lane: {channel!r}; known are {', '.join(channels())}")
        for value in ([values] if isinstance(values, str) else values):
            card["handles"].setdefault(channel, []).append(canonical(channel, value))
    return card


def _holds(card, channel, want):
    return want in card.get("handles", {}).get(channel, [])


def owners_of(cards, channel, handle):
    """every card that already holds this handle. a list, because two cards holding one handle is a fault
    worth naming rather than a race the first match wins."""
    want = canonical(channel, handle)
    return [card for card in cards if _holds(card, channel, want)]


def owner_of(cards, channel, handle):
    """which card already holds this handle, if any. the merge check reads this."""
    held = owners_of(cards, channel, handle)
    return held[0] if held else None


def held_by_a_number(cards, channel, handle):
    """the same telephone number on any other rail, which is the same person writing from another app."""
    number = number_of(channel, handle)
    if number is None:
        return []
    found = []
    for card in cards:
        for rail in NUMBER_FAMILY:
            if any(number_of(rail, value) == number for value in card.get("handles", {}).get(rail, [])):
                found.append(card)
                break
    return found


def link(cards, card_id, channel, handle):
    """add a handle, or say exactly why not. returns (cards, result)."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"linked": False, "why": f"no card {card_id!r}"}
    channel = str(channel or "").strip().lower()
    if channel not in channels():
        return cards, {"linked": False, "why": "no-such-lane", "detail": REFUSED["no-such-lane"],
                       "known": list(channels())}
    try:
        want = canonical(channel, handle)
    except ValueError as refused:
        return cards, {"linked": False, "why": "handle-not-a-key", "detail": str(refused)}
    if channel == SLACK_SCOPED and not re.fullmatch(SLACK_KEY, want):
        return cards, {"linked": False, "why": "handle-not-a-key",
                       "detail": (f"a slack user id is scoped to its workspace, and two workspaces hand out "
                                  f"{want} to two different people: give T<workspace>/U<user>")}
    held = [c for c in owners_of(cards, channel, want) if c["id"] != card["id"]]
    if held:
        return cards, {"linked": False, "why": "silent-merge", "detail": REFUSED["silent-merge"],
                       "held_by": held[0]["id"], "also_held_by": [c["id"] for c in held[1:]],
                       "how": f"comms card --merge {card['id']} {held[0]['name']}"}
    card.setdefault("handles", {}).setdefault(channel, []).append(want)
    return cards, {"linked": True, "card": card["id"], "handle": want}


def resolve(cards, channel, handle):
    """the whole point: any lane, one person. an unknown sender resolves to nothing, out loud.

    the lookup runs twice on purpose. first the handle on the channel it arrived on, because a username is
    exact. then, when that misses and the handle is a number, the same number on every rail in the family,
    because somebody who texts from a number and then writes on whatsapp from it is one person and the card
    should not need both handles typed in before it agrees.
    """
    try:
        held = owners_of(cards, channel, handle)
        by_number = [] if held else held_by_a_number(cards, channel, handle)
    except ValueError as refused:
        return {"card": None, "why": "handle-not-a-key", "detail": str(refused)}
    if not held and channel == SLACK_SCOPED and re.fullmatch(r"[UW][A-Z0-9]{2,}", str(handle or "").upper()):
        # an inbound slack event names the workspace in its own envelope, but a card read on its own may not
        # have it. so a bare user id matches every card whose key ends in it, and two workspaces means two.
        bare = str(handle or "").lstrip("@").upper()
        held = [card for card in cards
                if any(str(value).split("/")[-1] == bare for value in card.get("handles", {}).get(channel, []))]
    found = held or by_number
    if not found:
        return {"card": None, "why": "stranger-card", "detail": REFUSED["stranger-card"]}
    if len({card["id"] for card in found}) > 1:
        return {"card": None, "why": "ambiguous-card",
                "detail": "two cards claim this handle, so nothing is picked and nothing is linked",
                "held_by": sorted({card["id"] for card in found}),
                "how": "merge them by name, or fix whichever card is wrong"}
    card = found[0]
    said = {"card": card["id"], "name": card["name"], "channels": sorted(card.get("handles", {}))}
    if by_number:
        said["met_on"] = channel
        said["because"] = ("this number is on the card already, so the same person writing from another "
                           "app is the same person")
    return said


def rename(cards, card_id, name):
    """the name is a label and the id is the identity, so renaming never moves a card to a new file."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"renamed": False, "why": f"no card {card_id!r}"}
    said = str(name or "").strip()
    if not said:
        return cards, {"renamed": False, "why": "a card needs a name"}
    was = card["name"]
    card["name"] = said
    return cards, {"renamed": True, "card": card_id, "was": was, "now": said,
                   "means": "the id did not change, because the id is what every stored message points at"}


def merge(cards, keep_id, drop_id, confirm):
    """two cards becoming one, with the dropped card's name typed. never a side effect."""
    keep = next((c for c in cards if c["id"] == keep_id), None)
    drop = next((c for c in cards if c["id"] == drop_id), None)
    if keep is None or drop is None:
        return cards, {"merged": False, "why": "one of those cards does not exist"}
    if str(confirm or "").strip().lower() != drop["name"].strip().lower():
        return cards, {"merged": False, "why": "type the dropped card's name to merge",
                       "detail": REFUSED["silent-merge"], "needs": drop["name"]}
    for channel, values in drop.get("handles", {}).items():
        for value in values:
            if value not in keep.setdefault("handles", {}).setdefault(channel, []):
                keep["handles"][channel].append(value)
    keep["note"] = " / ".join(x for x in (keep.get("note", ""), drop.get("note", "")) if x)
    return [c for c in cards if c["id"] != drop["id"]], {"merged": True, "into": keep["id"], "dropped": drop["id"]}


# a person is not a list of handles, it is a few things they are reachable at, and the three kinds behave
# differently. a number is the same number on five rails, an address is the same address on two, and a
# platform handle is exact and belongs to one app. grouping them this way is what makes a card readable
# at a glance instead of a wall of channel names.
EMAIL_FAMILY = ("email", "imessage")

# a handle is stored the way the platform spells it. folding case is a claim about the platform, and only a
# number gets re-spelled here: slack's U024BE7LH, line's U1234 and a telegram username are all exact, and
# lowercasing one of them is how a card stops matching the thing it was linked to.
CASE_INSENSITIVE_HANDLES = ()

# discord is the exception the other way round: a username can be changed by its owner, so storing one means
# storing a pointer that will point at nobody after a rename. the account id is the key.
ID_ONLY_CHANNELS = ("discord",)
DISCORD_ID = r"\d{15,21}"

# a slack user id is scoped to its workspace: two workspaces hand out the same U... to two different people,
# so the workspace is part of the key and a bare user id is not one. stored as T<team>/U<user>.
SLACK_SCOPED = "slack"
SLACK_KEY = r"T[A-Z0-9]+[/:][UW][A-Z0-9]+"


def _stated(card):
    """the handles somebody actually typed onto the card, by channel."""
    return {channel: list(values) for channel, values in (card.get("handles") or {}).items() if values}


def _identifiers(card):
    """the card's handles, sorted into the three shapes a person has.

    one pass, because a channel does not decide the shape: a signal contact can be a number or a username,
    a whatsapp contact can be a jid or a username, and an imessage contact can be an address or a number.
    so each stored value is classified by what it is, not by where it was typed.
    """
    numbers, emails, handles = {}, {}, {}
    for rail, values in _stated(card).items():
        for value in values:
            number = number_of(rail, value)
            if number:
                row = numbers.setdefault(number, {"number": number, "on": [], "could_reach": []})
                if rail not in row["on"]:
                    row["on"].append(rail)
                continue
            try:
                said = canonical(rail, value)
            except ValueError:
                said = str(value).strip()  # stored before the rule: shown as it is, and it will not match
            # the channel decides: an address on imessage or email is an address. an @ on a platform
            # channel is a username, and canonical already took the punctuation off it.
            if rail in EMAIL_FAMILY:
                address = canonical("email", said)
                row = emails.setdefault(address, {"address": address, "on": [], "could_reach": []})
                if rail not in row["on"]:
                    row["on"].append(rail)
                continue
            handles.setdefault(rail, [])
            if said not in handles[rail]:
                handles[rail].append(said)
    for row in list(numbers.values()) + list(emails.values()):
        row["on"].sort()
    for row in numbers.values():
        # whatsapp, imessage and signal verify by number, so a number is reachable there as a capability.
        # it is not an account anybody has seen, and claiming one would be inventing a presence.
        row["could_reach"] = [rail for rail in NUMBER_FAMILY if rail not in row["on"]]
    for row in emails.values():
        row["could_reach"] = [rail for rail in EMAIL_FAMILY if rail not in row["on"]]
    return ([numbers[key] for key in sorted(numbers)], [emails[key] for key in sorted(emails)],
            {rail: sorted(values) for rail, values in sorted(handles.items())})


def person(cards, card_id, events=None, limit=12, project=None):
    """the card as a person: what they are reachable at, and what was already said, whichever app it came on.

    this is the answer to "who is this" that a surface needs before it says anything. the three groups are
    the three shapes a person has (numbers, addresses, exact handles), the rails each one is stored on are
    kept apart from the rails it could be reached on, and the context is the note plus the last exchange
    across every surface, so picking the thread up somewhere else does not start the conversation again.
    """
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return {"card": None, "why": f"no card {card_id!r}"}
    said = {"card": card["id"], "name": card.get("name"), "kind": card.get("kind"),
            "role": card.get("role"), "note": card.get("note") or "",
            "numbers": _identifiers(card)[0], "emails": _identifiers(card)[1],
            "handles": _identifiers(card)[2],
            "surfaces": sorted(_stated(card)),
            "part_of": part_of(card, events),
            "means": ("one person, whatever they are reachable at: the rails under `on` are stored, the "
                      "ones under `could_reach` are where that number or address can hold an account")}
    buckets = {}
    if events is not None:
        for event in events:
            pid = project_of(card, event)
            row = buckets.setdefault(pid, {"project": pid, "count": 0, "last": 0.0})
            row["count"] += 1
            row["last"] = max(row["last"], _when(event))
        said["projects"] = [
            {"project": pid,
             "name": ((card.get("projects") or {}).get(pid) or {}).get("name") or ("unsorted" if pid == UNSORTED else pid),
             "threads": list(((card.get("projects") or {}).get(pid) or {}).get("threads") or []),
             "note": ((card.get("projects") or {}).get(pid) or {}).get("note") or "",
             "count": row["count"], "last": int(row["last"])}
            for pid, row in sorted(buckets.items(), key=lambda kv: -kv[1]["last"])]
    if project is not None:
        pid = _slug(project)
        scoped = [event for event in (events or []) if project_of(card, event) == pid]
        said["scope"] = pid
        said["context"] = digest(cards, card_id, scoped, limit=limit)
        said["means"] = (f"this is what was said with {card.get('name')} about {pid} and nothing else: the same "
                         "person's other threads are in their own buckets")
    elif events is not None:
        said["context"] = digest(cards, card_id, events, limit=limit)
    return said


def attach(cards, card_id, handles):
    """link several handles at once, or none of them.

    half a person is worse than an unlinked one: a card that took the email and refused the number looks
    complete and quietly is not, and the next arrival from the number opens a second stranger. so the whole
    batch is checked against the book first, and one conflict means nothing is written.
    """
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"attached": False, "why": f"no card {card_id!r}"}
    pairs = []
    for channel, values in (handles or {}).items():
        channel = str(channel).strip().lower()
        if channel not in channels():
            return cards, {"attached": False, "why": "no-such-lane", "detail": REFUSED["no-such-lane"],
                           "channel": channel, "known": list(channels())}
        for value in ([values] if isinstance(values, str) else values):
            try:
                want = canonical(channel, value)
            except ValueError as refused:
                return cards, {"attached": False, "why": "handle-not-a-key", "channel": channel,
                               "detail": str(refused),
                               "means": "nothing was written: a handle that cannot be a key is not stored"}
            held = [c for c in owners_of(cards, channel, want) if c["id"] != card["id"]]
            if held:
                return cards, {"attached": False, "why": "silent-merge", "detail": REFUSED["silent-merge"],
                               "channel": channel, "handle": want, "held_by": held[0]["id"],
                               "how": f"comms card --merge {card['id']} {held[0]['name']}",
                               "means": "nothing was written: a half-linked person reads as a whole one"}
            pairs.append((channel, want))
    added = []
    for channel, want in pairs:
        if want not in card.setdefault("handles", {}).setdefault(channel, []):
            card["handles"][channel].append(want)
            added.append({"channel": channel, "handle": want})
    return cards, {"attached": True, "card": card["id"], "added": added,
                   "already": len(pairs) - len(added)}


# a person is not one conversation. the same human is a group chat about project one, a dm about something
# else, and two email threads that never meet, and mixing them is how an agent answers the wrong question
# confidently. a project bucket is that separation held on the card: a name, the threads that belong to it,
# and its own note. an event finds its bucket by its own project field first, then by its thread.
UNSORTED = "unsorted"


def bucket(cards, card_id, project, name=None, note=None, now=None):
    """a project on a card, created if it is new. the id is a slug, and it never moves."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"ok": False, "why": f"no card {card_id!r}"}
    said = str(project or "").strip()
    if not said:
        return cards, {"ok": False, "why": "a bucket needs a name, or it is the same as no bucket"}
    pid = _slug(said)
    projects = card.setdefault("projects", {})
    row = projects.setdefault(pid, {"name": said, "threads": [], "note": "",
                                    "created_at": now if now is not None else int(time.time())})
    if name:
        row["name"] = str(name).strip()
    if note is not None:
        row["note"] = str(note)
    return cards, {"ok": True, "card": card["id"], "project": pid, "row": row,
                   "means": "this person now has a bucket for that subject, and its threads stay in it"}


def bind(cards, card_id, thread, project):
    """say which bucket a thread belongs to, so every later message on it lands in the same one."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"ok": False, "why": f"no card {card_id!r}"}
    pid = _slug(project)
    row = (card.get("projects") or {}).get(pid)
    if row is None:
        return cards, {"ok": False, "why": f"no bucket {pid!r} on {card['id']}",
                       "known": sorted((card.get("projects") or {}))}
    said = str(thread or "").strip()
    if not said:
        return cards, {"ok": False, "why": "a thread has to be named, or nothing can be routed to it"}
    for other, held in (card.get("projects") or {}).items():
        if other != pid and said in held.get("threads", []):
            return cards, {"ok": False, "why": "thread-already-bound", "project": other,
                           "means": "a thread in two buckets is the same bleed the buckets exist to stop"}
    if said not in row["threads"]:
        row["threads"].append(said)
    return cards, {"ok": True, "card": card["id"], "project": pid, "thread": said}


def project_of(card, event):
    """which bucket an event belongs to: its own project first, then the thread it arrived on."""
    said = str((event or {}).get("project") or "").strip()
    if said:
        return _slug(said)
    thread = str((event or {}).get("thread") or "").strip()
    if thread:
        for pid, row in (card.get("projects") or {}).items():
            if thread in row.get("threads", []):
                return pid
    return UNSORTED


# a group is a room with an id the carrier owns, and the id looks different per lane: whatsapp ends @g.us,
# telegram's is a negative number, signal's is a group id, and a lane that says so on the event is believed.
GROUP_SHAPES = {
    "whatsapp": lambda said: str(said).endswith("@g.us"),
    "telegram": lambda said: str(said).startswith("-"),
    "signal": lambda said: bool(re.fullmatch(r"[A-Za-z0-9+/=_-]{16,}", str(said))),
}


def is_group(channel, thread, event=None):
    """whether this thread is a room rather than one person, from the lane's own shape or the event's word."""
    if event is not None and event.get("group") is True:
        return True
    shape = GROUP_SHAPES.get(str(channel or "").strip().lower())
    return bool(shape and thread and shape(thread))


def join(cards, card_id, channel, group, name=None):
    """record that this person is in a group on that lane. the id is the carrier's, and it is required."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"ok": False, "why": f"no card {card_id!r}"}
    channel = str(channel or "").strip().lower()
    if channel not in channels():
        return cards, {"ok": False, "why": "no-such-lane", "detail": REFUSED["no-such-lane"],
                       "channel": channel, "known": list(channels())}
    said = str(group or "").strip()
    if not said:
        return cards, {"ok": False, "why": "a group needs the carrier's own id, or the row names nothing"}
    rows = card.setdefault("groups", [])
    row = next((g for g in rows if g.get("channel") == channel and str(g.get("id")) == said), None)
    if row is None:
        row = {"channel": channel, "id": said, "name": str(name or "").strip()}
        rows.append(row)
    elif name:
        row["name"] = str(name).strip()
    return cards, {"ok": True, "card": card["id"], "part_of": row,
                   "means": "this person is in that room, and the row shows on their card"}


def leave(cards, card_id, channel, group):
    """they left, or the room was deleted: the row goes, and nothing else about them changes."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return cards, {"ok": False, "why": f"no card {card_id!r}"}
    channel = str(channel or "").strip().lower()
    said = str(group or "").strip()
    before = len(card.get("groups") or [])
    card["groups"] = [g for g in (card.get("groups") or [])
                      if not (g.get("channel") == channel and str(g.get("id")) == said)]
    return cards, {"ok": len(card["groups"]) != before, "card": card["id"],
                   "why": None if len(card["groups"]) != before else "they were not in that room"}


def adopt_room(cards, channel, group, members, name=None):
    """say who is in a room, for the people this book already knows, and name the ones it does not.

    a participant list is a list of strangers as much as members: being in a room with somebody does not make
    them a card, so this states membership only where a card exists and returns the rest as `unknown`. that is
    the difference between filling a page in and inventing a person, and the unknown list is what an agent
    would need to ask about.
    """
    said = str(group or "").strip()
    if not said:
        return cards, {"ok": False, "why": "a room needs its carrier id"}
    channel = str(channel or "").strip().lower()
    if channel not in channels():
        return cards, {"ok": False, "why": "no-such-lane", "detail": REFUSED["no-such-lane"], "channel": channel}
    stated, unknown = [], []
    for member in members or []:
        handle = str((member or {}).get("id") if isinstance(member, dict) else member or "").strip()
        if not handle:
            continue
        try:
            held = owners_of(cards, channel, handle)
        except ValueError:
            unknown.append({"handle": handle, "why": "not a key on this lane"})
            continue
        if not held:
            unknown.append({"handle": handle, "why": "no card: being in a room does not make somebody known"})
            continue
        for card in held:
            rows = card.setdefault("groups", [])
            row = next((g for g in rows if g.get("channel") == channel and str(g.get("id")) == said), None)
            if row is None:
                row = {"channel": channel, "id": said, "name": str(name or "").strip()}
                rows.append(row)
            elif name and not row.get("name"):
                row["name"] = str(name).strip()
            stated.append({"card": card["id"], "handle": handle})
    return cards, {"ok": True, "group": said, "channel": channel, "stated": stated,
                   "unknown": unknown, "count": len(stated),
                   "means": ("membership was written onto the cards that already existed, and the rest were "
                             "named rather than created")}


def part_of(card, events=None):
    """the rooms this person is in, per lane: the ones the card states, and the ones they were seen in.

    the two are kept apart in `how`, because they are different facts. `stated` means somebody put them in
    that room. `seen` means they spoke there and the card was never told, which is evidence and not
    membership: a person who left yesterday was still seen last week.
    """
    rows = {}
    for held in card.get("groups") or []:
        key = (held.get("channel"), str(held.get("id")))
        rows[key] = {"channel": held.get("channel"), "group": str(held.get("id")),
                     "name": held.get("name") or "", "how": "stated", "last": None}
    for event in events or []:
        channel = event.get("channel")
        thread = event.get("thread")
        if not thread or not is_group(channel, thread, event):
            continue
        key = (channel, str(thread))
        row = rows.setdefault(key, {"channel": channel, "group": str(thread),
                                    "name": event.get("group_name") or "", "how": "seen", "last": 0.0})
        if row["how"] == "seen":
            row["last"] = max(row.get("last") or 0.0, _when(event))
    return sorted(rows.values(), key=lambda row: (row["channel"] or "", row["group"]))


def _when(event):
    at = event.get("at")
    if isinstance(at, (int, float)):
        return float(at)
    try:
        return float(str(at))
    except (TypeError, ValueError):
        return 0.0


def digest(cards, card_id, events, limit=12, preview=88):
    """what the human was doing by hand: the last things said, across every lane, in one order."""
    card = next((c for c in cards if c["id"] == card_id), None)
    if card is None:
        return {"card": None, "why": f"no card {card_id!r}"}
    handles = card.get("handles", {})
    known = channels()
    mine = []
    for event in events:
        channel = event.get("channel", "")
        sender = event.get("sender", "")
        thread = event.get("thread", "")
        possibles = set(handles.get(channel, []))
        if channel in NUMBER_FAMILY:
            # one number, every rail it can arrive on: the digest is the paste somebody would do by hand
            for rail in NUMBER_FAMILY:
                possibles |= set(handles.get(rail, []))
        try:
            hit = canonical(channel, sender) in possibles if channel in known and sender else False
        except ValueError:
            hit = False
        if not hit and thread:
            try:
                hit = canonical(channel, thread) in possibles
            except ValueError:
                hit = False
        if hit:
            row = dict(event)
            row["preview"] = (event.get("body") or "")[:preview]
            mine.append(row)
    mine.sort(key=_when, reverse=True)
    recent = mine[:limit]
    return {"card": card["id"], "name": card["name"],
            "across": sorted({e.get("channel", "") for e in recent}),
            "count": len(mine), "recent": recent,
            "note": "one person, every carrier, one order: this is the paste somebody would have done by hand"}


SHELVES = {
    "owner": "humans/owner",
    "people": "humans/people",
    "agents": "agents",
}


def root(env=None):
    env = env if env is not None else os.environ
    where = env.get("COMMS_RECOGNICA_PATH") or env.get("COMMS_CARDS_PATH")
    if where:
        return pathlib.Path(where)
    return pathlib.Path.home() / ".local" / "share" / "comms" / "recognica"


def shelf(card):
    """which shelf a card sits on. agents are not people, and the owner is not just a contact."""
    if card.get("kind") == KIND_AGENT:
        return SHELVES["agents"]
    return SHELVES["owner"] if card.get("role") == ROLE_OWNER else SHELVES["people"]


def path(env=None):
    """kept for callers that expect one file: the old single-file store, if it exists."""
    where = root(env)
    if (where / "cards.json").is_file():
        return where / "cards.json"
    return where / SHELVES["people"] / "cards.json"


def load(env=None):
    """every shelf, or the old single file when that is all there is."""
    where = root(env)
    legacy = where / "cards.json"
    if legacy.is_file():
        try:
            return json.loads(legacy.read_text())
        except (json.JSONDecodeError, OSError):
            return []
    cards = []
    for name in SHELVES.values():
        folder = where / name
        if not folder.is_dir():
            continue
        for item in sorted(folder.glob("*.json")):
            if item.name == "cards.json":
                continue
            try:
                card = json.loads(item.read_text())
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(card, dict) and card.get("id"):
                cards.append(card)
    return cards


def save(cards, env=None):
    """write each card onto its own shelf, 0600, and drop files for cards that are gone.

    who talks to whom is personal: the shelf folders are readable only by their owner, and a card
    that moved between shelves does not leave a stale copy behind claiming the old role.
    """
    where = root(env)
    written = []
    keep = set()
    for card in cards:
        folder = where / shelf(card)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{card['id']}.json"
        target.write_text(json.dumps(card, indent=2, sort_keys=True))
        os.chmod(target, 0o600)
        keep.add(target)
        written.append(target)
    if where.is_dir():
        for folder in [where / name for name in SHELVES.values()]:
            if not folder.is_dir():
                continue
            for item in folder.glob("*.json"):
                if item not in keep:
                    item.unlink()
    return written[0] if len(written) == 1 else (written or where / SHELVES["people"])


def tree(cards):
    """what the book looks like: how many on each shelf, and which one is the owner."""
    owner = next((c for c in cards if c.get("role") == ROLE_OWNER and c.get("kind") != KIND_AGENT), None)
    humans = [c for c in cards if c.get("kind") != KIND_AGENT]
    agents = [c for c in cards if c.get("kind") == KIND_AGENT]
    people = [c for c in humans if c.get("role") != ROLE_OWNER]
    return {"root": "humans/{owner,people} and agents",
            "owner": ({"card": owner["id"], "name": owner["name"]} if owner else None),
            "counts": {"owner": 1 if owner else 0, "people": len(people), "agents": len(agents)},
            "shelves": {
                SHELVES["owner"]: [c["id"] for c in humans if c.get("role") == ROLE_OWNER],
                SHELVES["people"]: [c["id"] for c in people],
                SHELVES["agents"]: [c["id"] for c in agents],
            },
            "note": "the owner is a shelf, not a tag: a card is a contact until somebody says otherwise"}
