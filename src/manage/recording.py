"""recording: the audio a call leaves, kept only when somebody turned it on.

off by default, and that is the whole design. a number that records unless told otherwise records people
who never agreed to it, and the switch that turns this on is the same switch that makes a transcript
storable: `decide` says whether this call is being kept, and `transcript.consent` reads that answer rather
than guessing it.

what this does not do is record anything itself. the capture belongs to the client that already holds the
call (the far end on the monitor the ear reads, or the app's own recorder), and this module owns the two
things a person cares about: whether it happens, and where the file lands.
"""

import json
import os
import re
from pathlib import Path

FORMATS = ("wav",)
DEFAULT_MINUTES = 60

# the file name is built from the call id, so a provider id full of slashes cannot walk out of the folder
SAFE = re.compile(r"[^A-Za-z0-9._-]+")

REFUSED = {
    "record-by-default": "a number that records unless told otherwise records people who did not agree",
    "overwrite-a-file": "a second call with the same id gets its own file rather than replacing the first",
    "keep-forever": "recordings age out with the transcripts: this store keeps a window, not an archive",
    "record-the-mouth": "the agent's own voice is not the call, and a recording of it proves nothing",
    "silent-claim": "the file existing is not a claim that anybody was told, so nothing here says they were",
}


def policy_path(path=None):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(path or os.environ.get("HEYPHONY_RECORDING") or base / "heyphony" / "recording.json")


def default_policy():
    return {"on": False, "dir": None, "max_minutes": DEFAULT_MINUTES, "format": "wav"}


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
    if policy.get("format") not in FORMATS:
        policy["format"] = "wav"
    if not isinstance(policy.get("max_minutes"), int) or policy["max_minutes"] <= 0:
        policy["max_minutes"] = DEFAULT_MINUTES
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


def base_dir(policy=None):
    policy = policy or default_policy()
    if policy.get("dir"):
        return Path(policy["dir"]).expanduser()
    return Path.home() / ".local" / "share" / "heyphony" / "recordings"


def safe_name(call_id):
    """no slashes, no dots that could be read as a step, nothing empty: a provider id is not a path."""
    name = SAFE.sub("-", str(call_id or "call"))
    while ".." in name:
        name = name.replace("..", "-")
    name = name.strip("-.").strip()
    return name or "call"


def path_for(call_id, at, policy=None):
    """where this call's audio goes, dated by the day it happened, never replacing an existing file."""
    policy = policy or default_policy()
    day = Path(base_dir(policy)) / str(at).split("T")[0][:10] if "T" in str(at) else Path(base_dir(policy))
    day = day if day.name[:4].isdigit() else Path(base_dir(policy))
    stem = safe_name(call_id)
    target = day / (stem + "." + policy.get("format", "wav"))
    n = 2
    while target.exists():
        target = day / f"{stem}-{n}.{policy.get('format', 'wav')}"
        n += 1
    return target


def decide(call_id, at, policy=None):
    """whether this call is kept, and where, as one answer the client and the transcript both read."""
    policy = policy or default_policy()
    if not policy.get("on"):
        return {"record": False, "why": "recording is off: nothing is kept and nothing is claimed",
                "path": None, "max_minutes": policy.get("max_minutes")}
    return {"record": True, "why": "recording is on for this number",
            "path": str(path_for(call_id, at, policy)), "max_minutes": policy.get("max_minutes")}


def plan(policy=None):
    """the lever is the client's capture, because this package does not hold the audio."""
    policy = policy or default_policy()
    return {"on": bool(policy.get("on")), "dir": str(base_dir(policy)),
            "lever": "the client that holds the call captures the far end; the ear reads the same stream",
            "same_capture": "recording and transcription share one capture, so a call is not decoded twice",
            "max_minutes": policy.get("max_minutes"),
            "not_claimed": "a recorder built into the sip client itself is the client's feature, not this one",
            "refused": REFUSED}


def explain(policy=None):
    policy = policy or default_policy()
    if not policy.get("on"):
        return ("recording is off, which is the default: nothing is captured, and a transcript of this "
                "number is not storable because no call said it was recorded")
    return (f"recording is on: files land under {base_dir(policy)}, one per call, up to "
            f"{policy.get('max_minutes')} minutes each, and they age out with the transcripts")


def apply(policy, action, value=None):
    policy = dict(policy)
    if action == "on":
        policy["on"] = True
        return policy, {"ok": True, "on": True}
    if action == "off":
        policy["on"] = False
        return policy, {"ok": True, "on": False}
    if action == "dir":
        policy["dir"] = str(value) if value else None
        return policy, {"ok": True, "dir": policy["dir"]}
    if action == "max":
        try:
            minutes = int(value)
        except (TypeError, ValueError):
            return policy, {"ok": False, "why": "max needs a number of minutes", "refused": REFUSED}
        if minutes <= 0:
            return policy, {"ok": False, "why": "a maximum of zero minutes is recording off", "refused": REFUSED}
        policy["max_minutes"] = minutes
        return policy, {"ok": True, "max_minutes": minutes}
    return policy, {"ok": False, "why": f"no such action: {action}",
                    "actions": ["on", "off", "dir", "max"]}
