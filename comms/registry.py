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
