"""the ack cannot carry the answer, so the answer is queued.

kakaotalk wants 204 inside a second and reads nothing after it, and its callback token dies five minutes
after the event. a reply plan that exists only in a 204's discarded body is a reply nobody sends, so the
plan lands in a jsonl file and a sender picks it up while the token is still alive.
"""
import contextlib
import fcntl
import json
import os
import time
from pathlib import Path

TTL = 300


def folder(env=None):
    env = env if env is not None else os.environ
    return Path(env.get("HEYPHONY_REPLIES") or (Path.home() / ".local" / "share" / "telephony" / "replies"))


def lock_path(lane, env=None):
    """one lock per lane, beside the queue rather than in it, and never unlinked: deleting a lock file races."""
    return folder(env) / f"{lane}.lock"


@contextlib.contextmanager
def claim(lane, env=None):
    """the right to drain this lane. yields False when somebody else holds it, rather than waiting.

    a drain reads the rows, sends them and rewrites the file, which is three steps that a second drain can
    interleave with. two of them then send the same row, and the person who wrote in gets the same answer twice.
    so the three steps happen under one advisory lock, and the second drain reports busy instead of sending.
    """
    where = folder(env)
    where.mkdir(parents=True, exist_ok=True)
    handle = lock_path(lane, env).open("a+")
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            yield False
            return
        yield True
    finally:
        handle.close()  # closing the handle releases the lock, so there is no second place to forget


def queue(lane, plan, env=None, message=None):
    """append a reply that has to leave after the ack, and name where it went.

    the row carries the message it answers as well as the token, because the words are written later by somebody
    who was not there when it arrived: a queue that names only the person makes every answer a dig through the
    inbox, and an answer written without the question is a guess.
    """
    where = folder(env)
    where.mkdir(parents=True, exist_ok=True)
    path = where / f"{lane}.jsonl"
    row = {"lane": lane, "queued_at": int(time.time()), "plan": plan}
    if message:
        row["message"] = {"id": message.get("id"), "body": message.get("body"), "at": message.get("at")}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    return {"queued": True, "lane": lane, "file": str(path)}


def pending(lane, env=None, now=None):
    """what is still worth sending, and what died while it waited. nothing is deleted here."""
    now = int(time.time()) if now is None else int(now)
    path = folder(env) / f"{lane}.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        event_at = (row.get("plan") or {}).get("event_at")
        if isinstance(event_at, int):
            row["expired"] = now - event_at > TTL
        rows.append(row)
    return rows


def live(lane, env=None, now=None):
    """only the rows whose token is still good, in the order they arrived."""
    return [row for row in pending(lane, env=env, now=now) if not row.get("expired")]


def asked(row):
    """one row as the thing a person has to answer: who, what they said, and the message to point a reply at."""
    said = row.get("message") or {}
    plan = row.get("plan") or {}
    return {"id": said.get("id"), "target": plan.get("target"), "question": said.get("body"),
            "at": said.get("at"), "queued_at": row.get("queued_at")}


def owed(lane, env=None, now=None):
    """the live rows that still need words, each naming the message it answers.

    a row that already carries a url is a request and needs nothing from a human, so it is not owed anything.
    """
    return [asked(row) for row in live(lane, env=env, now=now)
            if not (row.get("plan") or {}).get("url")]


def lanes(env=None):
    """every lane with a queue on disk, because the folder is the index and nothing else records a lane."""
    where = folder(env)
    if not where.is_dir():
        return []
    return sorted(path.stem for path in where.glob("*.jsonl"))


def rewrite(lane, rows, env=None):
    """put back what was not sent, and let the file vanish when nothing is left."""
    path = folder(env) / f"{lane}.jsonl"
    if not rows:
        if path.is_file():
            path.unlink()
        return {"lane": lane, "kept": 0, "file": None}
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    return {"lane": lane, "kept": len(rows), "file": str(path)}


def _post(plan):
    """the default sender: the plan already carries its url, headers and body, so this is only transport."""
    import urllib.error
    import urllib.request
    request = urllib.request.Request(plan["url"], data=json.dumps(plan.get("body") or {}).encode(),
                                     headers=dict(plan.get("headers") or {}), method=plan.get("method", "POST"))
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return {"sent": True, "status": answer.status}
    except urllib.error.HTTPError as error:
        return {"sent": False, "status": error.code, "why": f"the carrier said {error.code}"}
    except (urllib.error.URLError, OSError) as error:
        return {"sent": False, "status": None, "why": str(error)}


def builder(lane, env=None):
    """the lane's own reply builder, because the carrier's rules live in the lane and not in this file."""
    from comms import registry
    try:
        module = registry._load(lane)
    except (OSError, AttributeError, ImportError):
        return None
    make = getattr(module, "reply_plan", None)
    return make if callable(make) else None


def request_for(lane, plan, text=None, env=None, now=None):
    """what the catcher queues is a permission, not a request: the token and its deadline, no body yet.

    so a row that already carries a url is sent as it stands, and a row that carries only a token becomes a
    request here, when the text exists. asking the lane keeps kakaotalk's skill response out of this file.
    """
    if (plan or {}).get("url"):
        return {"ok": True, "request": plan}
    make = builder(lane, env)
    if make is None:
        return {"ok": False, "why": f"{lane} has no reply builder, so a queued token cannot become a request"}
    if not isinstance(plan.get("event_at"), int):
        return {"ok": False, "why": "this row has no event time, so the token's age is unknown and its life with it"}
    if not text:
        return {"ok": False, "needs_text": True,
                "why": "this row holds a token and its deadline, not a request: pass --text so the lane can build one"}
    try:
        built = make(text, plan.get("callback_token"), event_at=plan.get("event_at"), now=now, env=env)
    except TypeError:
        return {"ok": False, "why": f"{lane}'s reply builder does not take (text, token, event_at), so this row "
                                    "needs its own adapter rather than a guess"}
    if not built.get("sendable"):
        return {"ok": False, "why": built.get("why")}
    return {"ok": True, "request": built}


def drain(lane, env=None, now=None, send=None, text=None):
    """send what is still alive, drop what died, and say which is which. a plan is removed only once it left.

    the read, the sends and the rewrite are one critical section: a second drain of the same lane would
    otherwise send rows the first has already sent, and a duplicate answer is worse than a late one.
    """
    send = send or _post
    with claim(lane, env=env) as held:
        if not held:
            return {"lane": lane, "busy": True, "sent": 0, "expired": 0, "failed": 0, "kept": None,
                    "needs_text": 0, "results": [],
                    "means": "another drain holds this lane, so this one sent nothing rather than send a row twice"}
        return _drain(lane, env=env, now=now, send=send, text=text)


def _drain(lane, env=None, now=None, send=None, text=None):
    rows = pending(lane, env=env, now=now)
    if not rows:
        return {"lane": lane, "busy": False, "sent": 0, "expired": 0, "failed": 0, "kept": 0,
                "needs_text": 0, "results": []}
    keep, results = [], []
    sent = expired = failed = needs_text = 0
    for row in rows:
        if row.get("expired"):
            expired += 1
            results.append({"queued_at": row.get("queued_at"), "target": (row.get("plan") or {}).get("target"),
                            "message_id": (row.get("message") or {}).get("id"),
                            "question": (row.get("message") or {}).get("body"),
                            "sent": False, "expired": True,
                            "why": "the token died while it waited, so it is dropped rather than sent late"})
            continue
        plan = row.get("plan") or {}
        made = request_for(lane, plan, text=text, env=env, now=now)
        if not made.get("ok"):
            if made.get("needs_text"):
                needs_text += 1
                keep.append(row)
            else:
                failed += 1
                keep.append(row)
            results.append({"queued_at": row.get("queued_at"), "target": plan.get("target"),
                            "message_id": (row.get("message") or {}).get("id"),
                            "question": (row.get("message") or {}).get("body"),
                            "sent": False, "needs_text": bool(made.get("needs_text")), "why": made.get("why")})
            continue
        said = send(made["request"]) or {}
        if said.get("sent"):
            sent += 1
            results.append({"queued_at": row.get("queued_at"), "target": plan.get("target"),
                            "message_id": (row.get("message") or {}).get("id"), "sent": True,
                            "status": said.get("status")})
        else:
            failed += 1
            keep.append(row)
            results.append({"queued_at": row.get("queued_at"), "target": plan.get("target"),
                            "message_id": (row.get("message") or {}).get("id"),
                            "question": (row.get("message") or {}).get("body"),
                            "sent": False, "why": said.get("why")})
    kept = rewrite(lane, keep, env=env)
    return {"lane": lane, "busy": False, "sent": sent, "expired": expired, "failed": failed, "needs_text": needs_text,
            "kept": kept["kept"], "results": results,
            "means": "a failed send stays queued; an expired one is dropped, because a late reply is not a reply; "
                     "a row that only holds a token waits for --text rather than being guessed at"}
