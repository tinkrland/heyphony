"""a receipt is how a lane leaves `built`, and it is a stored message rather than a claim.

every lane on this branch sits at `built` for one reason: the gate and the intake are here and the suite
drives them, and no message from the real carrier has crossed. `verified` is the next rung up and it means
exactly one thing, one real message arrived and was stored, so the way to claim it is to point at the
message. a receipt is that pointer: the envelope's id, the inbox it lives in, and where a human can see it.

the point is to make the rung cheap to reach honestly and impossible to reach by editing a dict. the
`LANE` dict cannot say `verified`, because a lane that could would say it without a message. `state_for`
only returns `verified` when a receipt loads and the envelope it names is still in the inbox, so deleting
the message un-verifies the lane, which is the behaviour you want from evidence.
"""
import hashlib
import json
import os
import time
from pathlib import Path

RECEIPT_DIR = "HEYPHONY_RECEIPTS"
LADDER = ("built", "verified")


def receipt_dir(env=None):
    env = env if env is not None else os.environ
    if env.get(RECEIPT_DIR):
        return Path(env[RECEIPT_DIR])
    base = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "telephony" / "receipts"


def path_for(lane, env=None):
    return receipt_dir(env) / f"{lane}.json"


def _digest(entry):
    blob = json.dumps(entry, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def record(lane, envelope_id, evidence, env=None, inbox_path=None, known=None, now=None):
    """record one stored message as a lane's proof. refuses rather than guesses."""
    from comms import number
    if known is not None and lane not in known:
        return {"ok": False, "why": f"no lane called {lane}", "lanes": sorted(known)}
    if not str(envelope_id or "").strip():
        return {"ok": False, "why": "a receipt names the message it points at, so it needs an id"}
    if not str(evidence or "").strip():
        return {"ok": False,
                "why": "a receipt names where a human can see the message: a url, a screenshot path, or a date and carrier"}
    try:
        rows = number.inbox().read(path=inbox_path) if inbox_path else number.inbox().read()
    except ImportError as exc:
        return {"ok": False, "why": str(exc)}
    entry = next((r for r in rows if str(r.get("id")) == str(envelope_id).strip()), None)
    if entry is None:
        return {"ok": False,
                "why": f"no stored message with id {envelope_id}: a receipt points at the inbox, not at a hope"}
    channel = entry.get("channel") or entry.get("lane")
    if channel != lane:
        return {"ok": False,
                "why": f"that message is on {channel or 'no channel'}, and this receipt is for {lane}"}
    said = {"lane": lane, "envelope_id": str(entry.get("id")), "channel": channel,
            "sender": entry.get("sender"), "at": entry.get("at"), "direction": entry.get("direction"),
            "evidence": str(evidence).strip(), "digest": _digest(entry),
            "recorded_at": int(now if now is not None else time.time())}
    target = path_for(lane, env)
    if target.is_file():
        try:
            old = json.loads(target.read_text())
        except ValueError:
            old = {}
        if old.get("envelope_id") == said["envelope_id"]:
            return {"ok": True, "already": True, "receipt": old,
                    "means": "this message was already the lane's receipt, so nothing changed"}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(said, indent=2, sort_keys=True) + "\n")
    return {"ok": True, "receipt": said, "path": str(target),
            "means": f"{lane} is verified: one real message is stored and the receipt names where to see it"}


def load(lane, env=None):
    """the receipt on file for a lane, or None. a torn file reads as no receipt rather than as verified."""
    target = path_for(lane, env)
    if not target.is_file():
        return None
    try:
        said = json.loads(target.read_text())
    except ValueError:
        return None
    return said if isinstance(said, dict) and said.get("envelope_id") else None


def all_receipts(env=None, lanes=None):
    names = sorted(lanes) if lanes is not None else sorted(
        p.stem for p in receipt_dir(env).glob("*.json")) if receipt_dir(env).is_dir() else []
    out = {}
    for lane in names:
        said = load(lane, env)
        if said:
            out[lane] = said
    return out


def still_stored(receipt, env=None, inbox_path=None):
    """a receipt is only as good as the message it points at. True, False, or None when it cannot be checked.

    None is not a quiet False: without the number on the path the message cannot be re-read, and dropping a
    real receipt because the other half of the repo is missing would turn a verified lane into a built one.
    """
    from comms import number
    try:
        rows = number.inbox().read(path=inbox_path) if inbox_path else number.inbox().read()
    except ImportError:
        return None
    entry = next((r for r in rows if str(r.get("id")) == str(receipt.get("envelope_id"))), None)
    if entry is None:
        return False
    return _digest(entry) == receipt.get("digest")
