"""queue: the inbox says what arrived, and this says what is still owed an answer.

the inbox is the number's, and it only grows. that makes "what arrived" easy and "what is left" impossible:
an agent reading it sees every message ever stored, so the second read is the same as the first and the
twelfth costs more than the first. nothing in the tree marked a message as dealt with, because nothing
could write to the number's inbox from this side without pretending to be the carrier.

so the state lives here, beside the branch rather than inside the inbox: a ledger of keys that have been
answered, ignored or handed to somebody else, keyed by the carrier's own message id. the inbox stays the
record of what happened; the ledger says which of those still want something. a message is pending until
a row names it, and a row is never deleted, so the same message cannot come back as new work after a
restart, which is the failure mode of every "seen" flag that lives in memory.

three rules worth stating because each one is a way this goes wrong:

- an action is one of three words, and an unknown word is refused rather than stored. "done" is not a
  status, and a ledger full of near-synonyms answers nothing.
- marking twice is not an error. a webhook that retried, an agent that crashed between sending and
  marking, and a person typing the same command twice all land here, and the honest answer is "already".
- the ledger only marks, it never unmarks. reopening a message is a new row with a later time, so the
  history of what was thought and when survives, which is what makes the ledger worth reading at all.

a key is the lane, the thread and the id, and all three matter. telegram numbers messages per chat, so the
id alone would make two chats' first message the same message and answer one of them twice. rows written
before the thread joined the key used lane and id, and they no longer match: anything already answered reads
as pending once after this change, which is the safe direction, because it asks again rather than swallows.

the limit, on the page rather than discovered later: this is a local file on one host, like the outbox.
two agents on two machines keep two ledgers, and the inbox they share is the only thing that agrees.
"""
import json
import os
import time
from pathlib import Path

from comms import media

ACTIONS = ("replied", "ignored", "delegated")
LEDGER = "HEYPHONY_HANDLED"


def ledger(env=None):
    """where the handled rows live, which is this branch's own folder and not the number's."""
    env = env if env is not None else os.environ
    if env.get(LEDGER):
        return Path(env[LEDGER])
    base = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "telephony" / "handled.jsonl"


def key(row):
    """the carrier's id, scoped to its lane and its thread.

    the lane is there because two carriers number their messages the same way. the thread is there for a
    sharper reason: telegram numbers messages per chat, so a key of lane and id alone makes chat A's first
    message and chat B's first message the same message, and answering one of them answers both.
    """
    lane = row.get("channel") or row.get("lane") or "?"
    thread = str(row.get("thread") or row.get("sender") or "-")
    return f"{lane}|{thread}|{row.get('id')}"


def read(env=None):
    """every row, oldest first. a torn line is skipped, because a half-written row is not a decision."""
    path = ledger(env)
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("key"):
            rows.append(row)
    return rows


def mark(row, action, note="", env=None, now=None):
    """one message, one word, one row. refuses a word that is not an action rather than inventing a status."""
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        return {"ok": False, "why": f"an action is one of {', '.join(ACTIONS)}", "actions": list(ACTIONS)}
    if isinstance(row, dict):
        ident, lane = row.get("id"), row.get("channel") or row.get("lane")
        thread = row.get("thread") or row.get("sender")
    else:
        ident, lane, thread = row, None, None
    ident = str(ident or "").strip()
    if not ident:
        return {"ok": False, "why": "a mark names the message it answers, so it needs an id"}
    if lane is None:
        return {"ok": False,
                "why": "a mark needs the lane as well as the id: two carriers can use the same message number",
                "hint": "pass the stored envelope, or the lane with --lane"}
    entry = {"key": key({"lane": lane, "id": ident, "thread": thread}), "lane": lane, "id": ident,
             "thread": thread or None, "action": action,
             "note": str(note or "").strip()[:280], "at": int(now if now is not None else time.time())}
    rows = read(env)
    before = next((r for r in rows if r.get("key") == entry["key"]), None)
    if before is not None:
        # the same message, marked again. if it is the same word there is nothing to write; a different word
        # is a real change of mind and gets its own row, so the history keeps both.
        if before.get("action") == action:
            return {"ok": True, "already": True, "key": entry["key"], "action": action,
                    "at": before.get("at"), "means": "that message was already marked this way"}
    path = ledger(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return {"ok": True, "already": False, **entry}


def handled(rows):
    """the newest action per key, which is the only row that decides whether something is still owed."""
    latest = {}
    for row in rows:
        latest[row["key"]] = row
    return latest


def pending(rows, env=None, lane=None, now=None):
    """what arrived and has no action, the longest wait first, with how long each has been waiting."""
    now = int(now if now is not None else time.time())
    done = handled(read(env))
    out = []
    for row in rows:
        if lane and (row.get("channel") or row.get("lane")) != lane:
            continue
        if key(row) in done:
            continue
        at = row.get("at")
        age = None
        try:
            age = max(0, now - int(float(at)))
        except (TypeError, ValueError):
            age = None  # a message with no clock is still pending; its age is unknown rather than zero
        # a photo with no caption has an empty body, and an empty line in the short list reads as nothing
        # arrived. the gist is what the person actually sent, so the list never shows a blank row.
        out.append({**row, "gist": row.get("body") or media.describe(row) or "a message with nothing to show",
                    "waiting_seconds": age})
    out.sort(key=lambda r: (r.get("waiting_seconds") is None, -(r.get("waiting_seconds") or 0)))
    return out


def summary(rows, env=None, now=None):
    """the question the inbox cannot answer on its own: what is owed, by lane, and for how long."""
    now = int(now if now is not None else time.time())
    done = handled(read(env))
    waiting = pending(rows, env=env, now=now)
    by_lane, oldest = {}, {}
    for row in waiting:
        lane = row.get("channel") or row.get("lane") or "?"
        by_lane[lane] = by_lane.get(lane, 0) + 1
        age = row.get("waiting_seconds")
        if age is not None:
            oldest[lane] = max(oldest.get(lane, 0), age)
    touched = {(r.get("channel") or r.get("lane")) for r in rows}
    acted = {row["lane"] for row in done.values()}
    return {
        "arrived": len(rows),
        "marked": len(done),
        "pending": len(waiting),
        "by_lane": dict(sorted(by_lane.items())),
        "oldest_seconds": dict(sorted(oldest.items())),
        "lanes_with_nothing_left": sorted(l for l in touched if l and l not in by_lane),
        "lanes_never_marked": sorted(l for l in touched if l and l not in acted),
        "oldest": max(oldest.values()) if oldest else None,
        "means": "arrived is the inbox, marked is the ledger, pending is the difference; a lane in "
                 "lanes_never_marked has messages and no decision on any of them",
    }


def record_reply(entry, delivered, env=None, now=None):
    """a reply that actually left is the one thing that marks itself. a dry run marks nothing."""
    if not delivered:
        return {"ok": False, "why": "nothing was sent, so nothing is answered",
                "means": "a plan is not a reply: the ledger moves when the carrier takes the message"}
    ok = delivered.get("ok") if isinstance(delivered, dict) else bool(delivered)
    if not ok:
        why = (delivered or {}).get("why") if isinstance(delivered, dict) else None
        return {"ok": False, "why": f"the send failed, so the message stays owed: {why or 'no reason given'}"}
    return mark(entry, "replied", note=(delivered or {}).get("status") if isinstance(delivered, dict) else "",
                env=env, now=now)
