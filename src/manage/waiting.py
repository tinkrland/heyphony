"""waiting: what happens to a second call while the first one is up.

a number that is busy has three honest behaviours and one lie. the three:

    busy    answer the second invite with 486 Busy Here. the caller hears a busy tone and knows.
    wait    send 180 Ringing and hold the second invite. the caller hears ringback and keeps waiting,
            which is what "call waiting" means on a handset: the far end is told somebody is there.
    accept  take the second call too, which means two media streams on one host and a decision about
            who the agent is talking to. this is the only one that costs something real.

the lie is promising a queue. a queue is the carrier's, not ours: we can ring a second invite, and the
caller hears whatever the carrier's own equipment is doing behind it. this file says which of the three
is configured, which lever in the client turns it on, and what the caller actually hears.
"""
import json
import os
from pathlib import Path

MODES = ("busy", "wait", "accept")
DEFAULT_MODE = "wait"

# the client's own lever, read from baresip's config keys: call_max_calls is how many calls the client
# will hold at once, so busy is one, and the other two are two.
CALL_MAX = {"busy": 1, "wait": 2, "accept": 2}

REFUSED = {
    "a-queue-we-do-not-have": ("a second caller is rung or refused. what happens behind that is the "
                               "carrier's equipment, not ours, and the page says so"),
    "answer-blind-second": ("accepting a second call without saying who is on the line would put two "
                            "people in one conversation nobody announced"),
    "wait-while-asleep": "wait holds an invite, so it needs the client running; a sleeping host refuses by default",
}


def policy_path(path=None):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(path or os.environ.get("HEYPHONY_WAITING") or base / "heyphony" / "waiting.json")


def default_policy():
    return {"mode": DEFAULT_MODE}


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
    if isinstance(stored, dict) and stored.get("mode") in MODES:
        policy["mode"] = stored["mode"]
    elif isinstance(stored, dict) and stored.get("mode"):
        policy["broken_mode"] = stored["mode"]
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


def plan(mode=None, path=None):
    """the mode, the client lever, what the caller hears, and the cost."""
    mode = mode or load(path).get("mode") or DEFAULT_MODE
    if mode not in MODES:
        mode = DEFAULT_MODE
    rows = {
        "busy": {"sip": "486 Busy Here", "caller_hears": "a busy tone, immediately",
                 "holds_second": False, "agent": "one call at a time, and the second never reaches it",
                 "cost": "none, and a caller who redials is a caller you never knew about"},
        "wait": {"sip": "180 Ringing, then held", "caller_hears": "ringback while they wait",
                 "holds_second": True,
                 "agent": "the first call continues; the second arrives when this one ends",
                 "cost": "the invite is held by the client, so the client has to be running"},
        "accept": {"sip": "200 OK on the second invite as well", "caller_hears": "the agent answers",
                   "holds_second": True,
                   "agent": "two calls at once, so the agent has to be told who is on each one",
                   "cost": "two media streams and a mixing decision, which is work this branch does not do"},
    }[mode]
    return {"mode": mode, "baresip": {"call_max_calls": CALL_MAX[mode]}, "sip": rows["sip"],
            "caller_hears": rows["caller_hears"], "holds_second": rows["holds_second"],
            "agent": rows["agent"], "cost": rows["cost"], "modes": list(MODES),
            "limits": {"queue": "a queue is the carrier's. we ring or we refuse, and the caller hears whatever "
                                "the carrier is doing behind that",
                       "asleep": REFUSED["wait-while-asleep"]}}


def decide(second_sender=None, policy=None, in_call=True):
    """what to do with a second invite, in the same words the plan uses."""
    policy = policy or load()
    mode = policy.get("mode") if policy.get("mode") in MODES else DEFAULT_MODE
    if not in_call:
        return {"mode": mode, "action": "answer", "why": "no call is up, so this is not a second call"}
    action = {"busy": "refuse-busy", "wait": "ring-and-hold", "accept": "answer-second"}[mode]
    return {"mode": mode, "action": action, "sip": plan(mode)["sip"],
            "why": plan(mode)["caller_hears"], "second_sender": second_sender}


def apply(policy, action, value=None):
    if action == "mode" and value in MODES:
        return {"mode": value}, {"ok": True, "changed": "mode", "to": value}
    return dict(policy), {"ok": False, "why": "no such action: {} (modes: {})".format(action, ", ".join(MODES))}


def explain(policy=None):
    policy = policy or load()
    mode = policy.get("mode") if policy.get("mode") in MODES else DEFAULT_MODE
    said = "a second call is {} ({})".format(mode, plan(mode)["caller_hears"])
    if policy.get("broken_mode"):
        said += "; the stored mode {} is not one of {}, so this is the default".format(
            policy["broken_mode"], ", ".join(MODES))
    return said
