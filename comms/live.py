"""live: one person, two surfaces at once, and neither one interrupts the other.

the failure this module exists for is a small ordinary sentence: you are on a call, the person
speaking says "this is hard to explain, I just sent you the screenshot on whatsapp", and the agent
either does not notice, or notices and stops being on the call to go and look. a human does neither.
they keep talking, they glance at the picture, and they say "got it, the invoice, right".

so this is not a second inbox and it is not a call manager. it is the rule that decides what an
arrival means while a call is open, and the rule is deliberately small:

the person on the call outranks the queue. an arrival from them is said out loud now, because they are
the one who is waiting and they just told you to look. an arrival from anybody else waits, because a
call is one conversation and switching to a second one mid-sentence is how a call gets dropped.

nothing here can drop the call. `arrival` is a pure function of (session, event, cards) and returns a
new answer; it does not hold the call, hang it up, or send on any channel. the one thing it may
produce for the call is a line to say, which is a string, and the rail that speaks it is the caller's.

and it will not pretend to have looked. a person saying "I sent you the picture" is a claim about
their own phone, not a fact about our inbox: the message that arrives may carry no media at all (the
carrier sent a url nobody can fetch, the download failed, whatsapp said hasMedia false). so `look`
answers with what is actually in hand and the sentence to say changes with it. saying "got it, the
invoice" about a picture that never arrived is the worst outcome available here, worse than saying
"one second, it has not come through".

the two surfaces are named the way a person names them: the call, and whatever app the message came
from. no lane is special-cased, because every lane produces the same envelope.
"""
from comms import media
from comms.recognica import cards as cardbook

# a call is one of these. only CONNECTED outranks the queue: while it is ringing the person has not
# started talking yet, and while it is closed there is nothing to protect.
RINGING, CONNECTED, CLOSED = "ringing", "connected", "closed"
CALL_STATES = (RINGING, CONNECTED, CLOSED)

# what an arrival means. say-it-now is the whole point; the rest are honest answers that are not it.
SAY_NOW = "say-it-now"
WAIT = "wait"
READ_LATER = "read-it-when-you-like"

REFUSED = {
    "not-the-call": "the call is with somebody else, so this message is not an interruption, it is a queue",
    "nothing-arrived": "the person said they sent it, but no picture came with the message, so there is nothing to look at",
    "cannot-fetch": "the media is a url this host cannot fetch, so the picture exists on their phone and not here",
    "stranger": "nobody on this call, and nothing in the book matches this sender",
}


def begin(cards, channel, handle, call_state=CONNECTED, at=None, env=None):
    """the session as it stands: who is on the call, and where the call is.

    an unknown caller still gets a session, because "somebody is on the phone and we do not know them"
    is a real state and refusing it would make the agent hang up on strangers. they just have no card.
    """
    known = cardbook.resolve(cards, channel, handle)
    state = str(call_state or CONNECTED).strip().lower()
    if state not in CALL_STATES:
        state = CONNECTED
    return {"person": known.get("card"), "name": known.get("name"), "on": channel,
            "handle": known.get("card") and handle or handle, "call": state,
            "why_no_card": None if known.get("card") else known.get("why"), "at": at}


def _same_person(session, event, cards):
    """is this arrival from the person on the call.

    the card is the answer when both sides have one, and the number is the answer when the card is
    missing on one side, because the number is what a person actually is across apps. two strangers
    with the same number are still the same stranger.
    """
    who = cardbook.resolve(cards, event.get("channel", ""), event.get("sender") or "")
    if session.get("person") and who.get("card"):
        return who.get("card") == session["person"], who
    mine = session.get("handle")
    if mine and event.get("sender"):
        try:
            left = cardbook.canonical(session.get("on", ""), mine)
            right = cardbook.canonical(event.get("channel", ""), event["sender"])
        except ValueError:
            return False, who
        if left and right and left == right:
            return True, who
        left_number = cardbook.number_of(session.get("on", ""), mine)
        right_number = cardbook.number_of(event.get("channel", ""), event["sender"])
        if left_number and right_number and left_number == right_number:
            return True, who
    return False, who


def look(event):
    """what is actually in hand, and the sentence that matches it.

    three answers, and they are different sentences because they are different facts: parts to read,
    a media entry this host cannot fetch, or nothing at all. the caller says one of them out loud.
    """
    held = media.parts((event or {}).get("media"))
    # a part with no url and no id is a kind and nothing else: media.parts keeps it because the envelope is
    # allowed to be lenient, and this is where the leniency stops. a picture we cannot open is not a picture.
    openable = [entry for entry in (held or []) if entry.get("url") or (entry.get("id") and entry.get("auth"))]
    if openable:
        return {"readable": True, "parts": openable, "count": len(openable),
                "say": "I can see it" if len(openable) == 1 else f"I can see all {len(openable)}"}
    if held:
        return {"readable": False, "why": "cannot-fetch", "detail": REFUSED["cannot-fetch"],
                "media": held, "say": "it has not come through on my side, so I have not seen it"}
    raw = (event or {}).get("media") or []
    entries = raw if isinstance(raw, list) else [raw]
    broken = [entry for entry in entries if isinstance(entry, dict) and (entry.get("error") or entry.get("refused"))]
    if broken:
        return {"readable": False, "why": "cannot-fetch", "detail": REFUSED["cannot-fetch"],
                "media": entries, "say": "it has not come through on my side, the link is not one I can open"}
    return {"readable": False, "why": "nothing-arrived", "detail": REFUSED["nothing-arrived"],
            "say": "nothing came through with that message, so I have not seen it"}


def arrival(session, event, cards, env=None):
    """an envelope arrived while this session was open. what does it mean, and does the call survive.

    the return value is the whole answer: whether to speak now, what to say, what there is to look at,
    and the session unchanged. `call: untouched` is not decoration, it is the assertion the suite makes
    on every path, because the failure mode is an agent that goes quiet mid-call to read a file.
    """
    event = event or {}
    state = str((session or {}).get("call") or CLOSED).strip().lower()
    mine, who = _same_person(session or {}, event, cards)
    on = event.get("channel", "")
    said = {"same_person": mine, "from": who.get("card") or event.get("sender"), "on": on,
            "call": "untouched", "session": dict(session or {})}
    if state != CONNECTED:
        return {**said, "interrupt": READ_LATER, "queued": False,
                "why": "no call is connected, so this is an ordinary message and nothing is waiting on it"}
    if not mine:
        return {**said, "interrupt": WAIT, "queued": True, "detail": REFUSED["not-the-call"],
                "means": "the person on the call is still the person on the call; this is answered after"}
    seen = look(event)
    line = f"they just sent you something on {on} while you are on the phone with them: {seen['say']}"
    return {**said, "interrupt": SAY_NOW, "queued": False, "look": seen,
            "say": line, "means": "you are still on the call: say it, and keep talking"}


def acknowledge(session, text, event=None):
    """the line to say on the call. never a message on the surface the picture came from.

    answering on whatsapp would be answering in the wrong room: the person is on the phone, they said
    so out loud, and a text back is a second conversation they did not ask for. so this returns a call
    line and nothing else, and there is no branch here that posts anywhere.
    """
    said = str(text or "").strip()
    if not said:
        return {"ok": False, "why": "an acknowledgement needs words, or it is a pause"}
    if str((session or {}).get("call") or "").strip().lower() != CONNECTED:
        return {"ok": False, "why": "no call is connected, so there is nothing to say it on"}
    answer = {"ok": True, "rail": "call", "text": said, "call": "untouched",
              "means": "spoken on the call that is already open; nothing is sent to any other channel"}
    if event is not None:
        answer["about"] = (event.get("id"), event.get("channel"))
    return answer
