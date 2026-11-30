"""doctor: the reason beside the rung, per lane.

`status` answers one question well: which rung is each lane on. it answers a second one badly, because a lane
whose gate wants three variables and has two of them reads `closed`, exactly like a lane nobody has touched.
that is the same sentence for "one export away" and "not started", and it sends people looking for an account
they already have.

so doctor accounts for the gate variable by variable, reads the receipts rather than trusting the rung, and
names the lane that is closest to opening. it does not open anything and it does not talk to a carrier: a
diagnosis is a fact about this machine.
"""
import os

from comms import envelope, receipts, registry

# a finding is something a person can act on. `fix` means the report should be non-zero, because a half-open
# gate is a misconfiguration rather than a state, and a lane with no gate is a door that was never fitted.
KINDS = {
    "half-open": ("fix", "some of the gate variables are set and some are not, so the lane reads closed for a "
                         "reason that is one export away rather than an empty account"),
    "ungated": ("fix", "the lane declares no gate variable, so it reads open on a machine that has set nothing"),
    "stale-receipt": ("note", "a receipt is on file and the message behind it is no longer in the inbox, so the "
                              "lane fell back to built"),
    "unchecked-receipt": ("note", "a receipt is on file and the message behind it could not be re-read, because "
                                  "the number is not on the path"),
    "shared-gate": ("note", "two lanes open on one variable, so rotating it closes or opens both"),
}


def _gate_row(spec, env):
    want = list(envelope.gates(spec))
    return {"needs": want,
            "set": [g for g in want if env.get(g)],
            "missing": [g for g in want if not env.get(g)]}


def diagnose(env=None, lanes=None):
    """the rung, the gate accounted for variable by variable, and every finding with a lane on it."""
    env = env if env is not None else os.environ
    rows = registry.lanes() if lanes is None else lanes
    states = registry.states(env=env)
    on_file = receipts.all_receipts(env=env, lanes=list(rows))
    out = {}
    findings = []
    users = {}

    for name in sorted(rows):
        spec = rows[name]
        gate = _gate_row(spec, env)
        state = states.get(name, {})
        row = {"state": state.get("state"), "gate": gate}
        if len(gate["set"]) == len(gate["needs"]) and gate["needs"]:
            row["open"] = True
        elif gate["set"]:
            row["open"] = False
            row["half_open"] = True
            findings.append({"lane": name, "kind": "half-open", "means": KINDS["half-open"][1],
                             "says": f"{len(gate['set'])} of {len(gate['needs'])} set; "
                                     f"still missing {', '.join(gate['missing'])}"})
        else:
            row["open"] = False
        if not gate["needs"]:
            findings.append({"lane": name, "kind": "ungated", "means": KINDS["ungated"][1]})
        for g in gate["needs"]:
            users.setdefault(g, []).append(name)

        held = on_file.get(name)
        if held:
            row["receipt"] = {"envelope_id": held.get("envelope_id"), "evidence": held.get("evidence")}
            if state.get("unchecked"):
                findings.append({"lane": name, "kind": "unchecked-receipt", "means": KINDS["unchecked-receipt"][1]})
            elif state.get("state") == "built":
                findings.append({"lane": name, "kind": "stale-receipt", "means": KINDS["stale-receipt"][1],
                                 "says": f"the receipt names {held.get('envelope_id')}, which the inbox no "
                                         "longer holds"})
        out[name] = row

    for var, who in sorted(users.items()):
        if len(who) > 1:
            findings.append({"lane": ", ".join(who), "kind": "shared-gate", "means": KINDS["shared-gate"][1],
                             "says": var})

    rungs = {}
    for name, row in out.items():
        rungs[row["state"]] = rungs.get(row["state"], 0) + 1
    near = sorted((r for r in out.values() if r.get("half_open")),
                  key=lambda r: (len(r["gate"]["missing"]), len(r["gate"]["needs"])))
    return {
        "lanes": out,
        "findings": findings,
        "summary": {
            "lanes": len(out),
            "rungs": rungs,
            "open": sorted(n for n, r in out.items() if r.get("open")),
            "nearest": ({"lane": next(n for n, r in out.items() if r is near[0]),
                         "missing": near[0]["gate"]["missing"]} if near else None),
            "fixes": sum(1 for f in findings if KINDS[f["kind"]][0] == "fix"),
        },
        "means": "a diagnosis of this machine: it opens nothing and asks no carrier anything",
    }


def exit_code(said):
    """non-zero when the machine is misconfigured, because a half-open gate is a fix and not a state."""
    return 1 if said["summary"]["fixes"] else 0
