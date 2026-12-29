"""hold: the sound a caller hears when the agent put them there, and nothing when it did not.

a live call has three kinds of quiet and only one of them is a hold. a tool call is the agent working, and the
caller should hear the agent's own line stay open rather than a tone that says "you have been parked". a hold is
a decision the agent made out loud. a transfer is a third person being dialled, and that has its own sound.

this file exists because the two got conflated: whatever the audio stack plays while a tool runs is not a hold,
and the fix is not to make it prettier. it is to keep the three apart, and to refuse to let the agent's thinking
become the caller's waiting.
"""

MAX_HOLD_SECONDS = 45          # the ring policy's caller patience; past this the agent owes them a sentence
TOOL_PATIENCE_SECONDS = 6      # a tool call is expected back inside this, or it should have been a hold
HOLD_TICK_SECONDS = 4          # how often a hold says it is still there, in words, not only in tone

SOUNDS = {
    "silence": {"what": "nothing added to the room",
                "when": "the agent is inside a tool call, which is not a hold"},
    "hold": {"what": "a quiet loop into the room, low enough to talk over",
             "when": "the agent has said it would be a moment and meant it"},
    "ringback": {"what": "a quiet ringback tone",
                 "when": "a second person is being dialled for a transfer or a conference"},
}

REFUSES = {
    "thinking-noise-as-hold": "a tool call is the agent working, not the caller waiting: it gets silence, not a tone",
    "hold-without-saying-so": "the hold is announced first, in words, or the caller hears music from nowhere",
    "hold-past-patience": "past the caller's patience the agent comes back and says something, even if it has nothing",
    "music-first": "the first thing a caller hears is a voice, because a tone answers nothing",
    "hold-after-hangup": "nothing plays into a call that has ended",
    "hold-instead-of-an-answer": "a hold is a pause inside an answer, never the answer itself",
}


def decide(kind, seconds=0, said_it=False, first_turn=False, hung_up=False, env=None):
    """what to play, and what to say first. kind is tool, hold or transfer."""
    problems = []
    kind = str(kind or "").strip().lower()
    try:
        seconds = int(seconds or 0)
    except (TypeError, ValueError):
        problems.append({"why": "a hold is measured in whole seconds", "got": seconds})
        seconds = 0

    if hung_up:
        problems.append({"why": REFUSES["hold-after-hangup"], "kind": kind})
    if kind not in ("tool", "hold", "transfer"):
        problems.append({"why": "one of tool, hold or transfer", "got": kind})
    if kind == "hold":
        if not said_it:
            problems.append({"why": REFUSES["hold-without-saying-so"], "kind": kind})
        if first_turn:
            problems.append({"why": REFUSES["music-first"], "kind": kind})
        if seconds > MAX_HOLD_SECONDS:
            problems.append({"why": REFUSES["hold-past-patience"], "seconds": seconds,
                             "max": MAX_HOLD_SECONDS})
    if kind == "tool" and seconds > TOOL_PATIENCE_SECONDS:
        problems.append({"why": "a tool call this long is a hold that was never announced",
                         "seconds": seconds, "max": TOOL_PATIENCE_SECONDS,
                         "means": "say it out loud and take the hold sound, or the caller is listening to nothing"})

    sound = {"tool": "silence", "hold": "hold", "transfer": "ringback"}.get(kind, "silence")
    say_first = None
    if sound == "hold":
        say_first = "one moment, I am still with you"
    elif sound == "ringback":
        say_first = None  # the dialling is the explanation; the agent speaks when the guest answers or fails
    return {
        "ok": not problems,
        "kind": kind,
        "sound": sound,
        "says_first": say_first,
        "every_seconds": HOLD_TICK_SECONDS if sound == "hold" else None,
        "backs_off_at": MAX_HOLD_SECONDS if sound == "hold" else None,
        "problems": problems,
        "refuses": REFUSES,
        "honest": {"verified": False,
                   "why": "the sound is a plan: no call has played it, and the audio path is the client's"},
    }
