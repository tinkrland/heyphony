"""hold: the sound a caller hears when the agent put them there, and nothing when it did not.

a live call has three kinds of quiet and only one of them is a hold. a tool call is the agent working, and the
caller should hear the agent's own line stay open rather than a tone that says "you have been parked". a hold is
a decision the agent made out loud. a transfer is a third person being dialled, and that has its own sound.

this file exists because the two got conflated: whatever the audio stack plays while a tool runs is not a hold,
and the fix is not to make it prettier. it is to keep the three apart, and to refuse to let the agent's thinking
become the caller's waiting.
"""

import pathlib

MAX_HOLD_SECONDS = 45          # the ring policy's caller patience; past this the agent owes them a sentence
TOOL_PATIENCE_SECONDS = 6      # a tool call is expected back inside this, or it should have been a hold
HOLD_TICK_SECONDS = 4          # how often a hold says it is still there, in words, not only in tone

# the track that plays while a caller waits. elevator music is the default on purpose: a caller on hold should
# hear something with a tune rather than a beep, and a tune is less alarming than the silence it replaces. it is
# still quiet enough to talk over, and the agent still speaks every four seconds, so the music is a floor under
# the conversation and never a substitute for it.
DEFAULT_TRACK = "elevator"
AUDIO_DIR = pathlib.Path(__file__).resolve().parent / "audio"

TRACKS = {
    "elevator": {"what": "soft canned jazz, looped, mixed low enough to talk over",
                 "why": "the default: a hold with a tune is a hold somebody meant, and a beep sounds like a fault",
                 "file": "audio/elevator.mp3",
                 "length_s": 188.92,
                 "fade_in_ms": 600, "fade_out_ms": 400,
                 "loop": "from the top, and the fade out is what ends it, so a hold never cuts mid-phrase",
                 "provenance": ("supplied by the owner on 2026-12-31 as viacheslavstarostin-elevator-"
                                "elevator-music-647794.mp3, re-encoded to 96k mono because a hold is mixed "
                                "under a voice; no licence file came with it, which is the one thing to fix "
                                "before this ships"),
                 "bitrate": 96},
    "tone": {"what": "a single quiet tone repeating",
             "why": "for a line where music reads as a call centre, or where the caller asked for none",
             "length_s": 8},
    "silence": {"what": "nothing at all",
                "why": "only when the agent is coming straight back: a silent hold with no promise is a dropped call",
                "length_s": 0},
}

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
    "hold-without-a-promise": "a silent hold with nothing coming back is a dropped call with better manners",
}


def track_file(name):
    """the track as the player needs it: a path on disk, and whether that path is really there."""
    row = dict(TRACKS[name])
    rel = row.get("file")
    if rel:
        row["path"] = str(AUDIO_DIR / pathlib.Path(rel).name)
        row["present"] = pathlib.Path(row["path"]).is_file()
    return row


def decide(kind, seconds=0, said_it=False, first_turn=False, hung_up=False, track=None, env=None):
    """what to play, and what to say first. kind is tool, hold or transfer; track names the hold music."""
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

    chosen = str(track or DEFAULT_TRACK).strip().lower()
    if kind == "hold" and chosen not in TRACKS:
        problems.append({"why": "one of the tracks this rail plays", "got": track,
                         "tracks": sorted(TRACKS)})
    if kind == "hold" and chosen == "silence":
        problems.append({"why": REFUSES["hold-without-a-promise"], "got": track})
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
        "track": ({"name": chosen, **track_file(chosen)} if sound == "hold" and chosen in TRACKS else None),
        "backs_off_at": MAX_HOLD_SECONDS if sound == "hold" else None,
        "problems": problems,
        "refuses": REFUSES,
        "honest": {"verified": False,
                   "why": "the sound is a plan: no call has played it, and the audio path is the client's"},
    }
