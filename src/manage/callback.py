"""callback: a call this number promised to make, and the hour it promised.

a callback is not a calendar entry. it is a debt: somebody asked to be called back, or the agent decided the
conversation needed a voice rather than another text, and this number now owes that call at an hour. one
jsonl row per promise, four words a row can end in, and no fifth.

the honest limit is in the name of the command that keeps it. a promise is kept by whatever runs
`heyphony callback due --place`, a timer or a cron line, and by nothing else. if the host sleeps through the
hour the row does not quietly vanish: it goes overdue, `due` reports it as missed, and the count is a thing a
person can look at.
"""

import json
import os
import re
import shlex
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

STATUSES = ("pending", "placed", "missed", "cancelled")
# the same ceiling the speaking rail enforces, so a promise cannot be longer than its message
MAX_MESSAGE = 1200
DEFAULT_GRACE_MINUTES = 15
E164 = re.compile(r"\+[1-9][0-9]{6,14}")

REFUSED = {
    "call-now": "a callback with no hour is a call, and `live --dial` is the verb for that",
    "no-hour": "a promise without an hour is a wish",
    "twice": "the same number at the same hour is one promise, not two",
    "too-much-to-say": "a callback message is capped at {limit} characters, the same cap the voicemail rail speaks",
    "promise-beyond-the-host": "nothing here runs while the host sleeps, so an hour the host misses is "
                               "reported missed rather than pretended",
    "a-name-not-a-number": "a callback dials an e164 number, and a contact name is not one",
}


def rows_path(path=None):
    return Path(path or os.environ.get("HEYPHONY_CALLBACKS")
                or Path.home() / ".local" / "share" / "heyphony" / "callbacks.jsonl")


def tz_name(tz=None):
    return tz or os.environ.get("HEYPHONY_TZ") or time.strftime("%Z") or "UTC"


def _zone(tz=None):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name(tz))
    except Exception:
        return None


def parse_at(text, tz=None, now=None):
    """the hour, as a person writes it: an ISO minute, a time today or tomorrow, or a wait from now.

    returns (epoch, tz name). raises ValueError naming the shapes rather than guessing a date.
    """
    said = str(text or "").strip()
    if not said:
        raise ValueError(REFUSED["no-hour"])
    zone = _zone(tz)
    if isinstance(now, (int, float)):
        # an epoch and a datetime are both "now" to a caller; the arithmetic below wants the datetime
        now_dt = datetime.fromtimestamp(float(now), zone) if zone is not None else datetime.now()
    else:
        now_dt = now or (datetime.now(tz=zone) if zone is not None else datetime.now())
    wait = re.fullmatch(r"in\s+(\d{1,3})\s*([mh])", said.lower())
    if wait:
        amount = int(wait.group(1)) * (60 if wait.group(2) == "h" else 1)
        return int(now_dt.timestamp()) + amount * 60, tz_name(tz)
    for shape in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            moment = datetime.strptime(said, shape)
            zone = _zone(tz)
            if zone is not None:
                moment = moment.replace(tzinfo=zone)
            return int(moment.timestamp()), tz_name(tz)
        except ValueError:
            continue
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})", said)
    if clock:
        zone = _zone(tz)
        moment = now_dt.replace(hour=int(clock.group(1)), minute=int(clock.group(2)), second=0,
                                microsecond=0)
        if moment <= now_dt:
            moment = moment + timedelta(days=1)
        return int(moment.timestamp()), tz_name(tz)
    raise ValueError("an hour is 2026-11-29T09:00, 09:00, or in 2h: " + said)


def load(path=None):
    target = rows_path(path)
    if not target.is_file():
        return []
    rows = []
    for line in target.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("status") in STATUSES:
            rows.append(row)
    return rows


def _append(row, path=None):
    target = rows_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def _rewrite(rows, path=None):
    target = rows_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
    target.write_text(body)
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def add(to, at, note=None, tz=None, path=None, now=None, message=None):
    number = str(to or "").strip()
    if not E164.fullmatch(number):
        return None, {"ok": False, "why": REFUSED["a-name-not-a-number"]}
    try:
        when, zone = parse_at(at, tz, now)
    except ValueError as said:
        return None, {"ok": False, "why": str(said)}
    for row in load(path):
        if row.get("to") == number and row.get("at") == when and row.get("status") == "pending":
            return row, {"ok": True, "already": True, "id": row.get("id")}
    said = str(message or "").strip()
    if len(said) > MAX_MESSAGE:
        return None, {"ok": False, "why": REFUSED["too-much-to-say"].format(limit=MAX_MESSAGE)}
    ident = f"cb-{when}-{abs(hash((number, when))) % 10000:04d}"
    row = {"id": ident, "to": number, "at": when, "at_tz": zone, "note": note,
           "status": "pending",
           "created_at": int(now if now is not None else time.time()),
           "means": "a call owed at this hour, kept by whatever runs `callback due --place`"}
    if said:
        row["message"] = said
    _append(row, path)
    return row, {"ok": True, "id": ident, "at": when, "at_tz": zone}


def due(now=None, path=None, grace_minutes=DEFAULT_GRACE_MINUTES):
    moment = int(now if now is not None else time.time())
    floor = moment - int(grace_minutes) * 60
    return [row for row in load(path)
            if row.get("status") == "pending" and floor <= row.get("at", 0) <= moment]


def overdue(now=None, path=None, grace_minutes=DEFAULT_GRACE_MINUTES):
    moment = int(now if now is not None else time.time())
    floor = moment - int(grace_minutes) * 60
    return [row for row in load(path) if row.get("status") == "pending" and row.get("at", 0) < floor]


def mark(ident, status, path=None, now=None):
    if status not in STATUSES:
        return None, {"ok": False, "why": f"no such status: {status}", "statuses": list(STATUSES)}
    rows = load(path)
    found = None
    for row in rows:
        if row.get("id") == ident:
            row["status"] = status
            row["answered_at"] = int(now if now is not None else time.time())
            found = row
    if found is None:
        return None, {"ok": False, "why": f"no callback with id {ident}"}
    _rewrite(rows, path)
    return found, {"ok": True, "id": ident, "status": status}


def place(row, runner=None, env=None, allow=False):
    """keep the promise through the rail that already keeps calls, never a second dialler.

    two routes because a callback has two shapes. with something to say it is the voicemail rail, which
    dials once and speaks once. without it is the dial the live rail already places. neither gate is
    decided here: `allow` is what the person running the timer chose, and a shut gate leaves the rail
    drafting rather than the callback pretending it rang.
    """
    env = env if env is not None else os.environ
    number = str(row.get("to"))
    said = str(row.get("message") or "").strip()
    if said:
        argv = ["heyphony", "voicemail", "--to", number, "--message", said]
        if allow:
            argv.append("--send")
    else:
        placer = env.get("HEYPHONY_CALLBACK_PLACER")
        argv = (shlex.split(placer) + [number]) if placer else ["heyphony", "live", "--dial", number]
    if runner is not None:
        return runner(argv)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    return done.returncode == 0, (done.stdout or done.stderr or "").strip()[:400]


def explain(rows=None):
    rows = load() if rows is None else rows
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[row.get("status")] = counts.get(row.get("status"), 0) + 1
    if not rows:
        return ("no callback is owed: `heyphony callback add --to +15551234567 --at 09:00` promises one, "
                "and `callback due --place` from a timer is what keeps it")
    return (f"{counts['pending']} owed, {counts['placed']} placed, {counts['missed']} missed, "
            f"{counts['cancelled']} cancelled; a promise is kept by a timer running `callback due --place`")
