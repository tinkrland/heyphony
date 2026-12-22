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
number would refuse a send the carrier would have accepted, which is its own kind of wrong. every lane in
the tree has a row, including the four that dial out instead of listening, and a name that is not a lane is
refused rather than read as uncapped, because a typo and a lane with no ceiling used to look identical.

and the published numbers are only half of it. a carrier can answer 429 for a reason this file never read:
a per-chat limit, an account in review, a window this tree got wrong. so the carrier's own answer is kept
too, as a cooldown with the wait it named, and every send asks it before asking the counters. a number the
carrier gave us outranks a number we guessed, and a cooldown with no number in it is ours, capped at a day
and labelled as ours, because a header nobody sent must not silence a lane for a month.
"""
import contextlib
import email.utils
import fcntl
import json
import os
import time
from pathlib import Path

# a 429 with no Retry-After still means stop. sixty seconds is a guess, and it says so.
DEFAULT_BACKOFF = 60
# a header cannot take a lane out for longer than this, whatever it claims.
MAX_COOLDOWN = 86400
# and a number this large is a millisecond epoch or a typo, not a wait: read it as no number at all.
SANITY = 10 * 365 * 86400

# short is (count, seconds): the burst ceiling. daily is the long one, reset at utc midnight.
QUOTAS = {
    "kakaotalk": {"short": (200, 1), "daily": 1000, "verified": True,
                  "source": "developers.kakao.com/docs/ko/bot/rest-api: 200 sends a second, 1000 a day"},
    "googlechat": {"short": None, "daily": None, "verified": False,
                   "source": "google's webhook page names per-space message rate limits and does not publish the "
                             "number there; the chat api quota is per cloud project, and this tree has not read it"},
    "messenger": {"short": None, "daily": None, "verified": False,
                  "source": "meta's send api enforces per-page and per-psid limits this tree has not read, and the "
                            "24 hour messaging window is a rule rather than a rate"},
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
    # the four that dial out rather than listen carry a row too, because a lane with no row is a lane nobody
    # capped and nobody explained, and the two are not the same thing.
    "imessage": {"short": None, "daily": None, "verified": False,
                 "source": "photon spectrum's send ceiling is not written down in this tree, and that lane's mouth "
                           "refuses to invent a url, so there is no number here to hold"},
    "signal": {"short": None, "daily": None, "verified": False,
               "source": "the mouth is the same signal-cli on the same device, and signal's own limits apply "
                         "upstream: nothing read here gives a number"},
    "meetings": {"short": None, "daily": None, "verified": False,
                 "source": "a meeting has no message to post: the room is the ceiling, and a speaker is a person"},
    "streaming": {"short": None, "daily": None, "verified": False,
                  "source": "chat goes through the platform's api, whose ceiling this tree has not read, and the "
                            "lane publishes rather than replies"},
}


def folder(env=None):
    env = env if env is not None else os.environ
    return Path(env.get("HEYPHONY_LIMITS") or (Path.home() / ".local" / "share" / "telephony" / "limits"))


def _row(lane):
    return QUOTAS.get(str(lane or "").strip().lower())


def _unknown(lane):
    """a typo is not a lane with no ceiling. the two used to read the same, which is how a mistyped --lane
    looked throttled and a new lane looked harmless."""
    return {"ok": False, "known": False, "lane": lane,
            "why": f"no such lane: {lane or 'nothing'} is not a folder here, so there is no ceiling to read",
            "lanes": sorted(QUOTAS)}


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
            "second": said.get("second"), "in_second": int(said.get("in_second") or 0),
            "until": said.get("until"), "why": said.get("why") or "", "asked": bool(said.get("asked"))}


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
    until = float(state.get("until") or 0)
    if until:
        if moment < until:
            wait = max(1, int(round(until - moment)))
            who = "the carrier asked for" if state.get("asked") else "this tree is holding the lane for"
            return state, {"ok": False, "why": f"{who} {wait}s more: {state.get('why') or 'no reason recorded'}",
                           "wait": wait, "ceiling": "cooldown", "asked": bool(state.get("asked")),
                           "used": state["sent_today"], "cap": row.get("daily")}
        state["until"], state["why"], state["asked"] = None, "", False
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
        return _unknown(lane)
    with _held(lane, env) as path:
        state = _load(path)
        state, verdict = _judge(row, state, now)
        if state != _load(path):
            _save(path, state)
    return {"lane": lane, "known": True, **verdict, "source": row["source"], "verified": row["verified"],
            "cooldown_until": state.get("until")}


def take(lane, env=None, now=None):
    """reserve one send. a caller that fails before the request leaves should refund it."""
    lane = str(lane or "").strip().lower()
    row = _row(lane)
    if row is None:
        return {**_unknown(lane), "taken": False}
    with _held(lane, env) as path:
        state = _load(path)
        state, verdict = _judge(row, state, now)
        if verdict["ok"]:
            state["sent_today"] += 1
            state["in_second"] += 1
            verdict = {**verdict, "used": state["sent_today"], "in_second": state["in_second"]}
        _save(path, state)
    return {"lane": lane, "known": True, **verdict, "taken": verdict["ok"], "source": row["source"],
            "verified": row["verified"]}


def refund(lane, env=None):
    """a request that never left gives its slot back, so an outage does not eat the day's allowance."""
    lane = str(lane or "").strip().lower()
    if _row(lane) is None:
        return {**_unknown(lane), "refunded": False}
    with _held(lane, env) as path:
        state = _load(path)
        state["sent_today"] = max(0, state["sent_today"] - 1)
        state["in_second"] = max(0, state["in_second"] - 1)
        _save(path, state)
    return {"lane": lane, "known": True, "refunded": True, "used": state["sent_today"]}


def asked_back(headers, now=None):
    """what the carrier said to wait, and whether it actually said it.

    retry-after is either seconds or an http date, and x-ratelimit-reset is either an epoch or a delta,
    depending on the carrier. guessing the wrong one either hammers or sleeps for a decade, so an
    implausible number is read as no number rather than as the truth.
    """
    moment = time.time() if now is None else float(now)
    lower = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    raw = lower.get("retry-after", "").strip()
    if raw:
        try:
            seconds = float(raw)
        except ValueError:
            try:
                seconds = email.utils.parsedate_to_datetime(raw).timestamp() - moment
            except (TypeError, ValueError):
                seconds = None
        if seconds is not None and 0 < seconds <= SANITY:
            return int(round(seconds)), True
    raw = lower.get("x-ratelimit-reset", "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = None
        if value is not None:
            seconds = value - moment if value > 1_000_000_000 else value
            if 0 < seconds <= SANITY:
                return int(round(seconds)), True
    return None, False


def cooldown(lane, seconds, why="", asked=True, env=None, now=None):
    """hold a lane for as long as the carrier asked, or for the default when it named nothing."""
    lane = str(lane or "").strip().lower()
    moment = time.time() if now is None else float(now)
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        seconds = DEFAULT_BACKOFF
    capped = seconds > MAX_COOLDOWN
    seconds = max(1, min(seconds, MAX_COOLDOWN))
    with _held(lane, env) as path:
        state = _load(path)
        state["until"] = moment + seconds
        state["why"] = why or "no reason given"
        state["asked"] = bool(asked)
        _save(path, state)
    return {"lane": lane, "held_for": int(seconds), "asked": bool(asked), "capped": capped,
            "why": state["why"], "until": int(state["until"])}


def lift(lane, env=None):
    """drop a cooldown and keep the counters: for an operator who fixed the thing the carrier objected to."""
    lane = str(lane or "").strip().lower()
    if _row(lane) is None:
        return {**_unknown(lane), "lifted": False}
    with _held(lane, env) as path:
        state = _load(path)
        was = state.get("until")
        state["until"], state["why"], state["asked"] = None, "", False
        _save(path, state)
    return {"lane": lane, "lifted": bool(was), "was_until": int(was) if was else None}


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
    if _row(lane) is None:
        return {**_unknown(lane), "reset": False}
    with _held(lane, env) as path:
        _save(path, {"day": None, "sent_today": 0, "second": None, "in_second": 0,
                     "until": None, "why": "", "asked": False})
    return {"lane": lane, "reset": True}
