"""voicemail: one call, one person, a message you wrote, left without anybody picking up.

telephony went inbound first on purpose, and the outbound lane that exists is the narrow one: one
message at a time, at human pace. leaving a voicemail is the same kind of act as that message, so it
belongs on the same terms. a call is placed, a machine answers, the message is spoken, the call ends.

**how the call exists at all.** this repo does not own a pstn leg. livekit owns one, and the path is
documented: a room is created, a sip participant dials out through a trunk you made in livekit that
points at the carrier that terminates your did, and the audio comes from a track in that room. the
speaking half is a python agent (`livekit-agents`, apache-2.0) that joins the same room and says the
text. heyphony writes that agent, bakes the message into it, and prints the command, because a call
that only exists while a service worker is running deserves to be visible rather than magic.

what this will not do, in the order the checks run:

- **one recipient.** a number, not a list. a loop over numbers is a robocall, and this file has no
  shape that expresses one.
- **nothing dials unless the gate is open and the caller said so.** `HEYPHONY_CALL=allowed` in the
  environment plus `--send`. either alone is a plan, printed in full.
- **nothing dials without a trunk.** a livekit project with no outbound trunk terminates nowhere, and
  the refusal names the missing pieces instead of authenticating as nobody.
- **nothing long.** 60 seconds of speech is already a long voicemail.

**the honest limit, and it is a real one.** there is no answering-machine detection here. livekit does
not do it, and a naive attempt at it is how an agent ends up talking over a person. so the plan waits a
fixed number of seconds after the call is answered and then speaks. if a human answers, a human hears
the message. that is the truth about this rail, and it is why the wait is a flag rather than a promise.
"""
import json
import os
import pathlib
import time

GATE = "HEYPHONY_CALL"
GATE_OPEN = "allowed"
MAX_CHARS = 1200
MAX_SPOKEN_SECONDS = 60
WORDS_PER_SECOND = 2.6
DEFAULT_WAIT = 18
ENV = {"url": "LIVEKIT_URL", "key": "LIVEKIT_API_KEY", "secret": "LIVEKIT_API_SECRET",
       "trunk": "LIVEKIT_SIP_TRUNK"}

REFUSES = {
    "answering-machine-detection": "no amd on this rail, so the wait is fixed and a person may answer",
    "more-than-one": "one number, one call. a list is a robocall, not a voicemail",
    "bulk-or-scheduled": "no queue, no retries, no quiet-hours engine: dial when a human asked",
    "recording": "nothing is recorded here, and whether the far end records is theirs",
}


# the agent's own words, kept so a voicemail is a message somebody set rather than a string retyped at
# 2am. it is stored beside the rest of the state because it is a preference, not a secret, and it is
# written 0600 because what an agent says on a stranger's voicemail is nobody else's business.
DEFAULT_MESSAGE = ("Hi, this is the assistant on this number. I missed your call. Leave your name, "
                   "what you need and the best number for you, and a text to this line reaches me "
                   "faster than a call back.")
GREETING_ENV = "HEYPHONY_VOICEMAIL"

# the voice was baked into the worker as "alloy", which is the agent's own voice, so a caller who rings back
# hears one identity. that is the right default and a bad hardcode: named here, movable with an env var.
DEFAULT_VOICE = "alloy"
VOICE_ENV = "HEYPHONY_VOICE"


def voice(env=None):
    """the voice the greeting speaks in, and whether somebody chose it."""
    env = env or os.environ
    chosen = str(env.get(VOICE_ENV) or "").strip()
    return {"id": chosen or DEFAULT_VOICE, "source": "set" if chosen else "default",
            "means": ("the same voice a call speaks in, because a person who rings back should hear one "
                      "identity; HEYPHONY_VOICE names another")}


def greeting_path(env=None):
    env = env or os.environ
    where = env.get(GREETING_ENV)
    if where:
        return pathlib.Path(where).expanduser()
    return pathlib.Path.home() / ".config/heyphony/voicemail.json"


def greeting(env=None):
    """the message a voicemail says when nobody passed one, and where it came from."""
    env = env or os.environ
    path = greeting_path(env)
    said = {"message": DEFAULT_MESSAGE, "source": "default", "path": str(path),
            "means": "the agent's own words, set with --greeting or shipped as the default"}
    if not path.exists():
        return said
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        message = str((held or {}).get("message") or "").strip()
    except (OSError, ValueError):
        said["source"] = "default"
        said["means"] = ("the stored greeting could not be read, so the default is used rather than a "
                         "call placed with an empty message")
        return said
    if not message:
        return said
    said.update({"message": message, "source": "set", "set_at": (held or {}).get("set_at")})
    return said


def set_greeting(message, env=None):
    """store the message a voicemail says by default. refuses what plan() would refuse, at the edit."""
    env = env or os.environ
    text = str(message or "").strip()
    if not text:
        return {"ok": False, "why": "an empty greeting is a silent voicemail",
                "refuses": REFUSES}
    if len(text) > MAX_CHARS:
        return {"ok": False, "why": "too long to be a voicemail", "chars": len(text), "max": MAX_CHARS,
                "means": "refused rather than cut: a truncated greeting ends mid-sentence at a stranger"}
    path = greeting_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"message": text, "set_at": _stamp()}, indent=1), encoding="utf-8")
    os.chmod(path, 0o600)
    return {"ok": True, "message": text, "chars": len(text), "path": str(path),
            "spoken_seconds": spoken_seconds(text), "means": "every voicemail without --message says this"}


def _stamp():
    """utc, because a greeting's date is read on another machine than the one that set it."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def spoken_seconds(message):
    """a rough length, because "how long is this" decides whether it is a voicemail or a speech."""
    words = len([w for w in str(message or "").split() if w.strip()])
    return max(1, round(words / WORDS_PER_SECOND))


def missing(env=None):
    env = env or os.environ
    return [name for name in ENV.values() if not env.get(name)]


def gate(env=None):
    env = env or os.environ
    return (env.get(GATE) or "").strip().lower() == GATE_OPEN


def room_for(to):
    digits = "".join(ch for ch in str(to or "") if ch.isdigit())[-6:]
    return "voicemail-" + (digits or "unknown") + "-" + str(int(time.time()))


def agent_script(message, wait=DEFAULT_WAIT, spoken_as=None):
    """the worker that says the text, written out so it can be read, edited, and run."""
    return f'''"""say one thing into one call, then hang up. generated by `heyphony voicemail`."""
import asyncio, os
from livekit import rtc
from livekit.agents import AutoSubscribe, JobContext, WorkerOptions, cli, llm
from livekit.agents.pipeline import VoicePipelineAgent
from livekit.plugins import openai

MESSAGE = {json.dumps(str(message or ""))}
WAIT = {int(wait)}


async def entrypoint(ctx: JobContext):
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    agent = VoicePipelineAgent(
        vad=None,
        stt=None,
        llm=llm.ChatContext() if False else None,
        tts=openai.TTS(voice={json.dumps(str(spoken_as or DEFAULT_VOICE))}),
    )
    agent.start(ctx.room)
    await asyncio.sleep(WAIT)          # no amd on this rail: wait, then speak
    await agent.say(MESSAGE, allow_interruptions=False)
    await asyncio.sleep(1.5)
    await ctx.room.disconnect()


if __name__ == "__main__":
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
'''


def plan(to, message, wait=DEFAULT_WAIT, env=None):
    """everything a person needs to decide before a stranger's phone rings."""
    env = env or os.environ
    from src.manage.outgoing import caller_id, send as outbox
    problems = []
    if not outbox.one_recipient(to):
        problems.append({"why": "one recipient: a single e164 number, never a list or a loop",
                         "got": to})
    if not str(message or "").strip():
        held = greeting(env)
        message = held["message"]
        said_greeting = held["source"]
    else:
        said_greeting = "flag"
    seconds = spoken_seconds(message)
    if len(str(message or "")) > MAX_CHARS:
        problems.append({"why": "too long to be a voicemail", "chars": len(str(message or "")),
                         "max": MAX_CHARS})
    if seconds > MAX_SPOKEN_SECONDS:
        problems.append({"why": "longer than a minute of speech", "seconds": seconds,
                         "max": MAX_SPOKEN_SECONDS})
    absent = missing(env)
    return {
        "ok": not problems and not absent and gate(env),
        "to": to,
        "room": room_for(to),
        "chars": len(str(message or "")),
        "greeting": said_greeting,
        "voice": {"id": voice(env)["id"], "source": voice(env)["source"]},
        "caller_id": caller_id.plan(to, env),
        "spoken_seconds": seconds,
        "wait_after_answer": int(wait),
        "gate": {"env": GATE, "value": GATE_OPEN, "open": gate(env)},
        "needs": [{"env": name, "what": what} for what, name in
                  (("the livekit project url", ENV["url"]), ("the api key", ENV["key"]),
                   ("the api secret", ENV["secret"]),
                   ("an outbound sip trunk id pointing at your carrier", ENV["trunk"]))],
        "missing": absent,
        "problems": problems,
        "steps": [
            "a room exists for this call and a sip participant dials the number through your trunk",
            "the call is answered by whatever answers: a machine, or a person",
            f"{int(wait)} seconds after the call is answered the message is spoken, whether a "
            f"machine or a person picked up",
            "the room closes when the message ends",
        ],
        "agent": {"written_by": "heyphony voicemail --send", "runs": "python <state>/voicemail_agent.py dev",
                  "why": "the speaking half is a worker on your machine, not a heyphony process"},
        "refuses": REFUSES,
        "honest": {"verified": False,
                   "why": "no call has been placed through this rail, so every step above is a plan"},
    }


def leave(to, message, wait=DEFAULT_WAIT, allow=False, env=None, opener=None):
    """dial once and speak once, if the gate is open and a trunk exists."""
    answer = plan(to, message, wait=wait, env=env)
    answer["sent"] = False
    if not allow or not answer["gate"]["open"]:
        answer["why"] = (f"draft: pass --send and set {GATE}={GATE_OPEN} to place the call")
        return answer
    if answer["missing"]:
        answer["why"] = "refused: missing " + ", ".join(answer["missing"])
        return answer
    if answer["problems"]:
        answer["why"] = "refused: the message or the number does not pass"
        return answer
    request = dial_request(env, to, answer["room"])
    answer["request"] = {"method": request["method"], "url": request["url"],
                         "sip_call_to": request["body"]["sip_call_to"],
                         "room": request["body"]["room_name"]}
    try:
        reply = (opener or _post)(request)
    except Exception as error:  # a refused dial is a fact, not a crash
        answer["why"] = f"the dial failed: {type(error).__name__}: {error}"
        return answer
    answer["sent"] = bool(reply.get("ok"))
    answer["response"] = reply
    answer["why"] = ("dialed; the agent has to be running to speak the message"
                     if answer["sent"] else "the dial was refused by livekit")
    return answer


def dial_request(env, to, room):
    """livekit's documented sip dial, as a request rather than a library call."""
    from src.manage.outgoing import caller_id
    url = (env.get(ENV["url"]) or "").rstrip("/")
    if url.startswith("wss://"):
        url = "https://" + url[len("wss://"):]
    elif url.startswith("ws://"):
        url = "http://" + url[len("ws://"):]
    return {
        "method": "POST",
        "url": url + "/twirp/livekit.SIP/CreateSIPParticipant",
        "headers": {"content-type": "application/json",
                    "authorization": "Bearer <jwt signed with " + ENV["secret"] + ">"},
        "body": caller_id.apply({"sip_trunk_id": env.get(ENV["trunk"]), "sip_call_to": to,
                                 "room_name": room, "participant_identity": "heyphony-voicemail",
                                 "participant_name": "voicemail", "wait_until_answered": True}, env),
    }


def as_curl(request):
    """the same request as a line somebody can paste, without the secret in it."""
    body = json.dumps(request["body"])
    return (f"curl -sS -X {request['method']} '{request['url']}' "
            f"-H 'content-type: application/json' "
            f"-H \"authorization: Bearer $LIVEKIT_JWT\" -d '{body}'")


def _post(request):
    import urllib.error
    import urllib.request
    data = json.dumps(request["body"]).encode()
    req = urllib.request.Request(request["url"], data=data, method=request["method"])
    for key, value in request["headers"].items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return {"ok": True, "status": response.status,
                    "body": response.read().decode("utf-8", "replace")[:2000]}
    except urllib.error.HTTPError as error:
        return {"ok": False, "status": error.code,
                "body": error.read().decode("utf-8", "replace")[:2000]}
