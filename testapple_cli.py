"""testapple_cli: the ramp as four verbs, because a branch about renting a mac should not need prose to answer."""

import argparse
import json
import sys

import bluebubbles
import testapple


def _out(payload):
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def cmd_hosts(args):
    if args.host:
        row, said = testapple.host(args.host)
        _out(row if said.get("ok") else said)
        return 0 if said.get("ok") else 2
    _out({"hosts": testapple.hosts(), "means": testapple.explain()})
    return 0


def cmd_bridges(args):
    _out({"bridges": testapple.bridges(), "lanes": testapple.LANES,
          "means": "both bridges are open source and both need a mac that stays awake: the phone is replaced by "
                   "an operating system you rent"})
    return 0


def cmd_lanes(args):
    _out({"lanes": testapple.LANES, "refused": testapple.REFUSED})
    return 0


def cmd_cost(args):
    _out(testapple.cost_per_identity(args.host, args.accounts))
    return 0


def cmd_plan(args):
    said = testapple.plan(args.host, args.accounts, bridge=args.bridge)
    _out(said)
    return 0 if said.get("ok") else 2


def cmd_addresses(args):
    """one mailbox per identity, from the email lane the agent already reads."""
    said = testapple.address_plan(args.provider, args.accounts, domain=args.domain)
    _out(said)
    return 0 if said.get("ok") else 2


def cmd_refused(args):
    """both halves, because the client refuses six things the lane never sees and a page of one half lies by omission."""
    _out({"refused": {"lane": testapple.REFUSED, "client": bluebubbles.REFUSED},
          "means": "each one is a thing this branch will not claim, and the reason is the sentence"})
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="test-apple",
        description="the email-only imessage lane: the ramps that host it, and what it costs per identity")
    sub = parser.add_subparsers(dest="cmd")
    hs = sub.add_parser("hosts", help="the four ramps and what each asks per month")
    hs.add_argument("--host", help="one host by name")
    hs.set_defaults(func=cmd_hosts)
    sub.add_parser("bridges", help="bluebubbles and airmessage, and what each needs").set_defaults(func=cmd_bridges)
    sub.add_parser("lanes", help="the abandoned phone-number lane beside this one").set_defaults(func=cmd_lanes)
    cs = sub.add_parser("cost", help="one host split across accounts")
    cs.add_argument("--host", required=True)
    cs.add_argument("--accounts", required=True, type=int)
    cs.set_defaults(func=cmd_cost)
    pl = sub.add_parser("plan", help="the ramp: what to rent, what to create, in what order")
    pl.add_argument("--host", required=True)
    pl.add_argument("--accounts", required=True, type=int)
    pl.add_argument("--bridge", default="bluebubbles")
    pl.set_defaults(func=cmd_plan)
    ad = sub.add_parser("addresses", help="the mailboxes that double as apple ids")
    ad.add_argument("--provider", default="carlyemail")
    ad.add_argument("--accounts", type=int, required=True)
    ad.add_argument("--domain", default="agents.example")
    ad.set_defaults(func=cmd_addresses)
    sub.add_parser("refused", help="what this branch will not claim").set_defaults(func=cmd_refused)
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        _out({"hosts": testapple.hosts(), "bridges": [b["bridge"] for b in testapple.bridges()],
              "lanes": testapple.LANES, "verbs": ["hosts", "bridges", "lanes", "cost", "plan", "refused"],
              "means": testapple.explain()})
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
