"""a mouth with no throttle is a bot that gets its token revoked.

every carrier here publishes a ceiling, and most of them enforce it by answering 429 until the window
clears, or worse by suspending the bot. kakao allows a thousand messages a day and two hundred a second,
telegram thirty a second, discord five per five seconds in a channel. none of that mattered while the
mouth only planned requests, and it starts to matter the first time something loops.

so a send asks this module first. two ceilings are kept per lane, a short one and a daily one, both
counted in a file beside the replies queue, and a refusal names which ceiling it hit and how long the
wait is rather than letting the carrier answer for us.

the numbers below are the carriers' own published figures, and each row says whether this tree read them
or inherited them. a lane with no published per-message ceiling gets no cap and says so: inventing a
number would refuse a send the carrier would have accepted, which is its own kind of wrong.
"""
import contextlib
import fcntl
import json
import os
import time
from pathlib import Path

# short is (count, seconds): the burst ceiling. daily is the long one, reset at utc midnight.
QUOTAS = {
    "kakaotalk": {"short": (200, 1), "daily": 1000, "verified": True,
                  "source": "developers.kakao.com/docs/ko/bot/rest-api: 200 sends a second, 1000 a day"},
    "telegram": {"short": (30, 1), "daily": None, "verified": True,
                 "source": "core.telegram.org/bots/faq: no more than 30 messages a second overall"},
    "discord": {"short": (5, 5), "daily": None, "verified": True,
                "source": "discord's rate limit page: 5 message creates per 5 seconds per channel"},
    "slack": {"short": (1, 1), "daily": None, "verified": True,
              "source": "api.slack.com/apis/rate-limits: chat.postMessage is about one a second per channel"},
    "whatsapp": {"short": None, "daily": None, "verified": False,
                 "source": "waha is self-hosted and the ceiling is whatsapp's, which this tree has not read: "
                           "the session's own ban risk is the limit, and it is not a number here"},
    "line": {"short": None, "daily": None, "verified": False,
             "source": "line publishes limits per plan and per endpoint, and none of them is a per-message "
                       "ceiling this tree has read"},
    "viber": {"short": None, "daily": None, "verified": False,
              "source": "no per-message ceiling read: viber's limits are commercial, not published as a rate"},
    "wechat": {"short": None, "daily": None, "verified": False,
               "source": "a wecom robot's ceiling is the group's own; nothing read here says a number"},
    "email": {"short": None, "daily": None, "verified": False,
              "source": "smtp has no per-message rate: the provider behind SMTP_URL does, and it is not ours to guess"},
}


def folder(env=None):
    env = env if env is not None else os.environ
    return Path(env.get("HEYPHONY_LIMITS") or (Path.home() / ".local" / "share" / "telephony" / "limits"))


def _row(lane):
    return QUOTAS.get(str(lane or "").strip().lower())


def _path(lane, env=None):
    return folder(env) / f"{lane}.json"


@contextlib.contextmanager
def _held(lane, env=None):
    """the count and its update happen together, or two senders read the same number and both pass."""
    where = folder(env)
    where.mkdir(parents=True, exist_ok=True)
    handle = (where / f"{lane}.lock").open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield _path(lane, env)
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _load(path):
    try:
        said = json.loads(path.read_text())
    except (OSError, ValueError):
        said = {}
    return {"day": said.get("day"), "sent_today": int(said.get("sent_today") or 0),
            "second": said.get("second"), "in_second": int(said.get("in_second") or 0)}


def _save(path, state):
    path.write_text(json.dumps(state))


def _clock(now=None):
    now = time.time() if now is None else float(now)
    return now, time.strftime("%Y-%m-%d", time.gmtime(now)), int(now)


def _judge(row, state, now):
    """the state as of now, with the windows rolled forward rather than stored as a list of events."""
    moment, day, second = _clock(now)
    if state["day"] != day:
        state["day"], state["sent_today"] = day, 0
    short = row.get("short")
    if short:
        count, span = short
        last = int(state["second"] or 0)
        if state["second"] is None or second - last >= span:
            state["second"], state["in_second"] = second, 0
        if state["in_second"] >= count:
            wait = max(1, span - (second - int(state["second"] or 0)))
            return state, {"ok": False, "why": f"{count} in {span}s is the burst ceiling and it is spent: "
                                               f"the next send fits in {wait}s", "wait": wait,
                           "ceiling": "burst", "used": state["in_second"], "cap": count}
    daily = row.get("daily")
    if daily and state["sent_today"] >= daily:
        return state, {"ok": False, "why": f"{daily} a day is the carrier's ceiling and it is spent: it resets "
                                           f"at 00:00 utc", "wait": None, "ceiling": "daily",
                       "used": state["sent_today"], "cap": daily}
    return state, {"ok": True, "used": state["sent_today"], "cap": daily, "in_second": state["in_second"],
                   "burst": short}


def check(lane, env=None, now=None):
    """would a send go now. reads only, and rolls the windows forward as it looks."""
    lane = str(lane or "").strip().lower()
    row = _row(lane)
    if row is None:
        return {"ok": True, "lane": lane, "why": "no ceiling read for this lane, so nothing is refused"}
    with _held(lane, env) as path:
        state = _load(path)
        state, verdict = _judge(row, state, now)
        if state != _load(path):
            _save(path, state)
    return {"lane": lane, **verdict, "source": row["source"], "verified": row["verified"]}


def take(lane, env=None, now=None):
    """reserve one send. a caller that fails before the request leaves should refund it."""
    lane = str(lane or "").strip().lower()
    row = _row(lane)
    if row is None:
        return {"ok": True, "lane": lane, "taken": False, "why": "no ceiling read for this lane"}
    with _held(lane, env) as path:
        state = _load(path)
        state, verdict = _judge(row, state, now)
        if verdict["ok"]:
            state["sent_today"] += 1
            state["in_second"] += 1
            verdict = {**verdict, "used": state["sent_today"], "in_second": state["in_second"]}
        _save(path, state)
    return {"lane": lane, **verdict, "taken": verdict["ok"], "source": row["source"], "verified": row["verified"]}


def refund(lane, env=None):
    """a request that never left gives its slot back, so an outage does not eat the day's allowance."""
    lane = str(lane or "").strip().lower()
    if _row(lane) is None:
        return {"lane": lane, "refunded": False, "why": "no ceiling read for this lane"}
    with _held(lane, env) as path:
        state = _load(path)
        state["sent_today"] = max(0, state["sent_today"] - 1)
        state["in_second"] = max(0, state["in_second"] - 1)
        _save(path, state)
    return {"lane": lane, "refunded": True, "used": state["sent_today"]}


def report(env=None, now=None):
    """every lane that has a ceiling, with what is spent, so the operator can see a loop before the carrier does."""
    rows = {}
    for lane, row in QUOTAS.items():
        rows[lane] = check(lane, env=env, now=now)
        rows[lane]["burst"] = row.get("short")
        rows[lane]["daily"] = row.get("daily")
    return rows


def reset(lane, env=None):
    """clear one lane's counters: for a test, or an operator who knows why they want to start over."""
    lane = str(lane or "").strip().lower()
    with _held(lane, env) as path:
        _save(path, {"day": None, "sent_today": 0, "second": None, "in_second": 0})
    return {"lane": lane, "reset": True}
