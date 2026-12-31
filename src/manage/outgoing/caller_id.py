"""caller id: the number the far end sees, which is the carrier's fact rather than ours.

three different things get called caller id and only the first is ours to set.

the **number** presented on an outbound call is asked for by the sip invite and allowed by the trunk: livekit's
CreateSIPParticipantRequest carries `sip_number` for exactly this, read off their protocol protobuf on
2026-12-31 rather than guessed. a carrier will present a number your account owns and will quietly substitute
the trunk's own number for one you do not, which is why the tree refuses to invent one rather than letting a
call go out with a number that is not yours.

the **name** beside that number is CNAM, registered with the carrier, not a header a program sets. there is no
field here for it because there is no field to set.

and the **identity** the agent speaks as is not the caller id at all. a person who calls the presented number
back reaches whoever owns it, which is the point of a shared line and also the trap: inkbox states it plainly
for their own rail, that a callback reaches the number's owner and not the agent, and that the agent's texts
still come from its own number. the same is true here.

inkbox's `default_caller_id` is the shape worth copying: a number your organization has already verified, null
meaning the line's own number, a per-call `caller_id` overriding it, a 422 `caller_id_not_verified` when it is
not yours, and the default cleared when the number stops being verified.
"""

import os

ENV = {"caller_id": "HEYPHONY_CALLER_ID", "own": "HEYPHONY_NUMBER"}

# livekit's field, from CreateSIPParticipantRequest in livekit/protocol (field 15)
FIELD = "sip_number"

REFUSES = {
    "invent-a-number": "a presented number has to be one the trunk is allowed to present, or the carrier substitutes",
    "spoof-a-name": "the name beside a number is CNAM, registered with the carrier, not a field a caller sets",
    "caller-id-as-identity": "the number is the line: a callback reaches its owner, not the agent",
    "verified-means-verified": "inkbox answers 422 caller_id_not_verified for a number the org has not verified",
    "present-the-target": "presenting the number being dialled is not a caller id, it is a forged invite",
}


def presented(env=None):
    """the number an outbound call will present, and where that decision came from."""
    env = env or os.environ
    chosen = str(env.get(ENV["caller_id"]) or "").strip()
    own = str(env.get(ENV["own"]) or "").strip()
    if chosen:
        return {"number": chosen, "source": "set", "field": FIELD,
                "why": (f"{ENV['caller_id']} asks the trunk to present this number; the carrier presents it only "
                        "if the account owns it")}
    if own:
        return {"number": own, "source": "line", "field": FIELD,
                "why": "the line's own number, which is what a trunk presents when nothing overrides it"}
    return {"number": None, "source": "trunk", "field": FIELD,
            "why": ("nothing names a number here, so the trunk presents whatever it presents: set "
                    f"{ENV['own']} or {ENV['caller_id']} to say it out loud")}


def plan(to, env=None):
    """what the far end will see, and what this rail will not pretend about it."""
    env = env or os.environ
    said = presented(env)
    problems = []
    target = str(to or "").strip()
    if said["number"] and target and said["number"] == target:
        problems.append({"why": REFUSES["present-the-target"], "number": said["number"]})
    return {
        "ok": not problems,
        "presents": said["number"],
        "source": said["source"],
        "field": FIELD,
        "display_name": None,
        "name_why": REFUSES["spoof-a-name"],
        "callback_reaches": "the number's owner, not the agent",
        "per_call_override": True,
        "problems": problems,
        "refuses": REFUSES,
        "honest": {"verified": False,
                   "why": ("no call has presented a number from here, and which numbers a trunk may present is "
                           "the carrier's answer, not this file's")},
    }


def apply(body, env=None):
    """the dial body, with the number to present in it only when somebody named one."""
    said = presented(env)
    if not said["number"]:
        return dict(body)
    out = dict(body)
    out[FIELD] = said["number"]
    return out
