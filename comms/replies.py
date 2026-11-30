"""the ack cannot carry the answer, so the answer is queued.

kakaotalk wants 204 inside a second and reads nothing after it, and its callback token dies five minutes
after the event. a reply plan that exists only in a 204's discarded body is a reply nobody sends, so the
plan lands in a jsonl file and a sender picks it up while the token is still alive.
"""
import json
import os
import time
from pathlib import Path

TTL = 300


def folder(env=None):
    env = env if env is not None else os.environ
    return Path(env.get("HEYPHONY_REPLIES") or (Path.home() / ".local" / "share" / "telephony" / "replies"))


def queue(lane, plan, env=None):
    """append a reply that has to leave after the ack, and name where it went."""
    where = folder(env)
    where.mkdir(parents=True, exist_ok=True)
    path = where / f"{lane}.jsonl"
    row = {"lane": lane, "queued_at": int(time.time()), "plan": plan}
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


def drain(lane, env=None, now=None, send=None):
    """send what is still alive, drop what died, and say which is which. a plan is removed only once it left."""
    send = send or _post
    rows = pending(lane, env=env, now=now)
    if not rows:
        return {"lane": lane, "sent": 0, "expired": 0, "failed": 0, "kept": 0, "results": []}
    keep, results = [], []
    sent = expired = failed = 0
    for row in rows:
        if row.get("expired"):
            expired += 1
            results.append({"queued_at": row.get("queued_at"), "sent": False, "expired": True,
                            "why": "the token died while it waited, so it is dropped rather than sent late"})
            continue
        plan = row.get("plan") or {}
        said = send(plan) or {}
        if said.get("sent"):
            sent += 1
            results.append({"queued_at": row.get("queued_at"), "sent": True, "status": said.get("status")})
        else:
            failed += 1
            keep.append(row)
            results.append({"queued_at": row.get("queued_at"), "sent": False, "why": said.get("why")})
    kept = rewrite(lane, keep, env=env)
    return {"lane": lane, "sent": sent, "expired": expired, "failed": failed, "kept": kept["kept"],
            "results": results,
            "means": "a failed send stays queued; an expired one is dropped, because a late reply is not a reply"}
