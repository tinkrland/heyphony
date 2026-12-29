"""handoff: a person gets the first chance to answer, and the agent only takes the call if nobody does.

the shape is inkbox's answer_delay_seconds, read off their hosted-call-agent docs on 2026-12-29: a whole number
of seconds from 1 to 20 that makes an incoming call ring before the voice agent answers, for the case where a
person's line rings at the same time. null answers immediately, which is their default. it dials nobody, it is
not forwarding, and minutes only start once the agent answers. their own warning is the useful part: keep the
delay shorter than the other line's voicemail timeout or the voicemail answers first.

the second half is the handoff inside a call: transfer the caller to a person and leave, or add a person and
stay. while that person is being dialled the caller hears a quiet ringback, and if nobody joins the agent comes
back at once, says it could not connect them, and does not redial unless asked.
"""

MIN_DELAY_SECONDS = 1
MAX_DELAY_SECONDS = 20
CONNECT_LAG_SECONDS = 3      # their docs: the caller hears about the delay plus a few seconds of ringing

REFUSES = {
    "assume-they-picked-up": "nothing here detects an answer on the other line: the delay is a bet, stated",
    "delay-dials-anyone": "an answer delay dials nobody and is not forwarding, so a plan must not imply a call",
    "delay-past-the-voicemail": "a delay longer than the other line's voicemail lets the voicemail answer first",
    "agent-listens-silently": "an agent that stays on a handed-off call says it is there, or it is a wiretap",
    "redial-without-asking": "a guest who never joined is reported, not redialled",
    "handoff-with-no-person": "a handoff needs a number or a person, or it is a hold with a nicer name",
    "handoff-on-a-shared-line": "a shared line cannot transfer or add a guest, so the plan refuses rather than fails",
}


def person_first(delay=None, other_voicemail_s=None, line="pstn", env=None):
    """how long the line rings before the agent answers, and what that costs."""
    problems = []
    if delay is None:
        delay = 0
    try:
        delay = int(delay)
    except (TypeError, ValueError):
        problems.append({"why": "a delay is a whole number of seconds", "got": delay})
        delay = 0
    if delay and not (MIN_DELAY_SECONDS <= delay <= MAX_DELAY_SECONDS):
        problems.append({"why": "outside the range a hosted agent accepts", "got": delay,
                         "min": MIN_DELAY_SECONDS, "max": MAX_DELAY_SECONDS})
    if str(line or "").strip().lower() in ("imessage", "shared"):
        problems.append({"why": REFUSES["handoff-on-a-shared-line"], "line": line})
    earliest = delay + CONNECT_LAG_SECONDS if delay else CONNECT_LAG_SECONDS
    if other_voicemail_s is not None:
        try:
            if earliest >= int(other_voicemail_s):
                problems.append({"why": REFUSES["delay-past-the-voicemail"], "agent_answers_at": earliest,
                                 "other_voicemail_s": int(other_voicemail_s)})
        except (TypeError, ValueError):
            problems.append({"why": "the other line's voicemail timeout is seconds or nothing",
                             "got": other_voicemail_s})
    return {
        "ok": not problems,
        "rings_for_s": delay,
        "agent_answers_at_earliest_s": earliest,
        "if_answered_elsewhere": "the agent never answers",
        "if_caller_hangs_up": "the agent never answers",
        "billed": "call minutes start when the agent answers, not while it rings",
        "dials_nobody": True,
        "problems": problems,
        "refuses": REFUSES,
        "honest": {"verified": False,
                   "why": "no call has rung this way: the delay is a plan, and nothing detects who picked up"},
    }


def handoff(to, brief=None, stay=False, joined=None, line="pstn", env=None):
    """inside a live call: leave the caller with a person, or add one and stay.

    joined is None while the person is still being dialled, True when they answered, False when the attempt
    failed. the caller hears ringback until it is not None.
    """
    problems = []
    number = str(to or "").strip()
    if not number:
        problems.append({"why": REFUSES["handoff-with-no-person"]})
    if str(line or "").strip().lower() in ("imessage", "shared"):
        problems.append({"why": REFUSES["handoff-on-a-shared-line"], "line": line})
    if stay and joined:
        problems.append({"why": REFUSES["agent-listens-silently"],
                         "means": "an agent that stays says it is there before the person is connected"})
    sound = "ringback" if joined is None else "silence"
    outcome = {None: "dialling", True: ("conference" if stay else "transferred"),
               False: "nobody_joined"}.get(joined, "unknown")
    return {
        "ok": not problems and bool(number),
        "to": number,
        "brief": str(brief or "").strip() or None,
        "stays": bool(stay),
        "outcome": outcome,
        "sound": sound,
        "on_failure": ("the agent comes back at once, says it could not connect them, offers a message, and "
                       "does not redial unless asked"),
        "problems": problems,
        "refuses": REFUSES,
        "honest": {"verified": False, "why": "no transfer has been placed: this is the shape, not a call"},
    }
