"""the folder list, discovered rather than hardcoded.

adding a lane is adding a folder with a `<folder>_lane.py` that exposes LANE. nothing
central needs editing, and a folder with no module is not silently counted as a lane.
"""
import importlib.util
from pathlib import Path

from comms import envelope

ROOT = Path(__file__).resolve().parent.parent
SKIP = {"comms", "heyphony", "bin", "tests", "docs", "inbox", "__pycache__"}


def _load(folder):
    path = ROOT / folder / f"{folder}_lane.py"
    spec = importlib.util.spec_from_file_location(f"{folder}_lane", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def folders():
    return sorted(p.name for p in ROOT.iterdir()
                  if p.is_dir() and p.name not in SKIP and (p / f"{p.name}_lane.py").is_file())


def lanes():
    return {name: _load(name).LANE for name in folders()}


DOCKED = {
    "discord": {
        "taken": "the dispatch shaped into an envelope, a mention required in a guild, attachments and stickers "
                 "read, and a reply plan that refuses a channel which did not address the agent",
        "docked": ["a group direct message",
                   "a thread inside a channel",
                   "the socket itself",
                   "joining a server"],
        "why": "discord is a chat surface rather than a phone or a call, and the owner docked it for later "
               "alongside slack so the five surfaces above finish first",
    },
    "slack": {
        "taken": "url verification answered before parsing, a signed event turned into one envelope, thread_ts "
                 "kept as the message being answered, and media read off the event",
        "docked": ["a channel message",
                   "a direct message kept apart from a channel",
                   "a group direct message",
                   "which events the app subscribes to"],
        "why": "slack is the same kind of surface as discord: messaging rather than telephony, so it waits",
    },
}


def docked():
    """lane name -> what is taken and what is not, for the two surfaces that wait for later."""
    return {name: dict(row) for name, row in DOCKED.items()}


def routeless():
    """lane name -> why it has no http route, for the lanes whose carrier never posts to a url."""
    return {name: spec["route_why"] for name, spec in lanes().items() if spec.get("route_why")}


def states(env=None):
    """the live rung per lane. a receipt is only consulted when the inbox still holds the message it names."""
    from comms import receipts
    rows = lanes()
    on_file = receipts.all_receipts(env=env, lanes=list(rows))
    out = {}
    for name, spec in rows.items():
        held = on_file.get(name)
        unchecked = False
        if held:
            found = receipts.still_stored(held, env=env)
            unchecked = found is None
            if found is False:
                held = None
        said = envelope.state_for(spec, env, receipt=held)
        if held and unchecked:
            said["unchecked"] = "the number is not on the path, so the message behind this receipt could not be re-read"
        out[name] = said
    return out


def reachable(env=None):
    return [name for name, st in states(env).items() if st["state"] != "closed"]
