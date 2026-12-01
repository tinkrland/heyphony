"""a retried webhook is not a second message.

every carrier here retries. slack tries three times in half an hour, telegram for an hour, whatsapp for most of
a day, and each retry carries the same message because the first answer was slow, or lost, or arrived after a
timeout the carrier had already given up on. the inbox is an append-only jsonl, so a retry that lands twice is
two messages, two cards resolved, and an agent that answers the same question twice in a row.

so intake keeps a short memory of what it has already taken. the key is the carrier's own identity where it has
one: the lane, the thread and the message id, because telegram's message ids are unique per chat rather than
globally and a key of the id alone would swallow the second chat's first message. when a carrier gives no id,
the key is a hash of lane, thread, sender, timestamp and body, and the honest limit of that is written below.

the memory is bounded on purpose. a carrier retries for hours, not for weeks, so a key older than a day is
dropped: a person who genuinely sends the same words the next morning gets a message rather than silence. the
price of that window is named rather than hidden: a duplicate arriving a day later is stored as new.
"""
import fcntl
import hashlib
import json
import os
import time
from pathlib import Path

from comms import media, number

WINDOW = 86400  # carriers retry for hours; a key older than a day is not a retry any more
CAP = 5000      # and the file stays small enough to read on every post

REFUSED = {
    "id-alone": "a message id without its lane and thread: telegram numbers messages per chat, so the id alone "
                "swallows the first message of every other chat",
    "no-window": "keeping keys forever: a person who sends the same words tomorrow would be answered with silence",
}


def store_path(env=None):
    env = env if env is not None else os.environ
    where = env.get("HEYPHONY_INTAKE")
    if where:
        return Path(where)
    return Path.home() / ".local" / "share" / "telephony" / "intake.json"


def _thread(entry):
    return str(entry.get("thread") or entry.get("sender") or "-")


def key(entry):
    """what makes two arrivals the same message: the carrier's id, scoped to its lane and thread."""
    lane = str(entry.get("channel") or "")
    thread = _thread(entry)
    said = str(entry.get("id") or "").strip()
    if said:
        return f"{lane}|{thread}|{said}"
    body = "|".join(str(entry.get(f) or "") for f in ("sender", "at", "subject", "body"))
    # two photos sent as one album carry one timestamp and no caption: without the parts, the second is a duplicate
    held = media.dedupe(entry)
    if held:
        body = f"{body}|{held}"
    digest = hashlib.sha256(body.encode("utf-8", "replace")).hexdigest()[:16]
    return f"{lane}|{thread}|h:{digest}"


def load(env=None):
    path = store_path(env)
    try:
        said = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    keys = said.get("keys") if isinstance(said, dict) else None
    return keys if isinstance(keys, dict) else {}


def _prune(keys, now):
    kept = {k: at for k, at in keys.items() if isinstance(at, (int, float)) and now - at <= WINDOW}
    if len(kept) > CAP:
        newest = sorted(kept.items(), key=lambda item: item[1], reverse=True)[:CAP]
        kept = dict(newest)
    return kept


def _save(keys, env=None):
    path = store_path(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"window": WINDOW, "keys": keys}, sort_keys=True))
    os.replace(tmp, path)


def _result(stored, reason, lane, k, **extra):
    said = {"stored": bool(stored), "reason": reason, "lane": lane, "key": k}
    said.update(extra)
    return said


def accept(entry, path=None, env=None, now=None):
    """store the message once. a duplicate is reported, acknowledged, and not written again.

    the mark is written after the append, under the same lock, because the two failure windows are not equal:
    a crash between them costs one duplicate on the carrier's next retry, and the other order costs a message
    nobody ever sees.
    """
    lane = str(entry.get("channel") or "")
    k = key(entry)
    now = int(now if now is not None else time.time())
    where = store_path(env)
    where.parent.mkdir(parents=True, exist_ok=True)
    lock = where.with_suffix(where.suffix + ".lock")
    handle = lock.open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        keys = _prune(load(env), now)
        if k in keys:
            return _result(False, "duplicate", lane, k, first_at=keys[k],
                           means="this carrier already delivered this message, and answering it twice is worse "
                                 "than answering it late")
        said = number.inbox().append(entry, path)
        if isinstance(said, tuple):
            stored, reason = said[0], (said[1] if len(said) > 1 else "")
        elif isinstance(said, dict):
            stored, reason = said.get("stored"), said.get("reason", "")
        else:
            stored, reason = bool(said), ""
        if stored:
            keys[k] = now
            _save(keys, env)
        return _result(stored, reason, lane, k)
    finally:
        handle.close()


def seen(env=None, now=None):
    """what intake remembers, for an operator asking why a message did or did not land twice."""
    now = int(now if now is not None else time.time())
    keys = _prune(load(env), now)
    return {"window_hours": WINDOW // 3600, "cap": CAP, "keys": len(keys),
            "oldest_hours": round((now - min(keys.values())) / 3600, 1) if keys else None,
            "note": "a key older than the window is dropped, so the same words tomorrow are a new message"}
