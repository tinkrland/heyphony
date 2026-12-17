"""comms: the umbrella command. it composes lanes and never reimplements one.

telephony registration lives in heyphony (/bin/heyphony). this command tells you
what the other folders need, catches their webhooks, and asks a lane for its plan.
"""
import argparse
import json
import sys

from comms import doctor, envelope, registry


def _out(obj):
    print(json.dumps(obj, indent=2, sort_keys=True))


def setup_payload(lane=None):
    lanes = registry.lanes()
    chosen = [lane] if lane else sorted(lanes)
    return {
        "what_this_is": "one envelope, many carriers. every folder is a lane with its own gate and its own honest state.",
        "lanes": {name: {"carrier": lanes[name]["carrier"], "intake": lanes[name]["intake"],
                         "relay": lanes[name]["relay"], "state": envelope.state_for(lanes[name])["state"],
                         "gate": list(envelope.gates(lanes[name]))}
                  for name in chosen},
        "telephony": "the voice and sms lanes are heyphony's: run `bin/heyphony --setup`",
        "refused": envelope.REFUSED,
        "rules": envelope.RULES,
    }


def cmd_setup(args):
    _out(setup_payload(args.lane))


def cmd_exports(args):
    """the block docs/setup.md embeds, so a person can paste it without trusting the page."""
    from comms import exports
    if getattr(args, "verbs", False):
        text = exports.verbs_block()
        _out({"block": text, "lines": len(text.splitlines()), "verbs": exports.verbs()})
        return 0
    text = exports.block()
    _out({"block": text, "lines": len(text.splitlines()), "rows": exports.rows()})


def cmd_status(args):
    _out({"lanes": registry.states(), "reachable": registry.reachable()})


def cmd_verify(args):
    """record one stored message as a lane's proof, which is the only way a lane leaves `built`."""
    from comms import receipts
    said = receipts.record(args.lane, args.envelope, args.evidence, known=set(registry.lanes()))
    _out(said)
    return 0 if said.get("ok") else 2


def cmd_receipts(args):
    """the receipts on file, per lane, and whether the message behind each is still in the inbox."""
    from comms import receipts
    rows = receipts.all_receipts(lanes=list(registry.lanes()))
    out = {}
    for lane, said in rows.items():
        out[lane] = dict(said, still_stored=receipts.still_stored(said))
    _out({"receipts": out, "count": len(out),
          "means": "a lane with a receipt whose message is still stored reads verified in status"})


def cmd_inbox(args):
    from comms import number
    rows = number.inbox().read(since_days=args.since)
    if args.lane:
        rows = [r for r in rows if r.get("channel") == args.lane]
    _out({"messages": rows, "count": len(rows)})


def cmd_serve(args):
    from comms import catcher
    catcher.serve(port=args.port)


def cmd_join(args):
    from comms.registry import folders, _load
    mod = _load("meetings")
    _out(mod.join_plan(args.platform, args.meeting))


def cmd_watch(args):
    mod = registry._load("discord")
    _out(mod.watch_plan())


def cmd_go_live(args):
    mod = registry._load("streaming")
    _out(mod.go_live_plan(args.platform))


def cmd_signal(args):
    mod = registry._load("signal")
    if args.stream:
        try:
            said = mod.read_stream(args.stream)
        except OSError as failed:
            _out({"ok": False, "why": f"cannot read {args.stream}: {failed.strerror or failed}"})
            return 2
        _out(said)
        return 0
    _out(mod.registration_plan(args.path))


def cmd_audio(args):
    from comms import audio
    if args.audit:
        _out(audio.audit())
    else:
        _out({"meeting": audio.meeting_mic(args.meeting, client=args.client),
              "readiness": audio.readiness(), "stack": audio.STACK})


def cmd_signup(args):
    from comms import signup
    if args.devices:
        _out(signup.device_note())
    elif args.list or not args.service:
        _out({"services": signup.listing(), "legs": signup.LEGS, "refused": signup.REFUSED})
    else:
        _out(signup.plan(args.service))


def cmd_recognica(args):
    """the book itself: which shelf holds the owner, who is a person, who is another agent."""
    from comms.recognica import cards as cardbook, roles
    cards = cardbook.load()
    if args.owner:
        handles = []
        for item in args.owner:
            if ":" not in item:
                _out({"ok": False, "why": "say which handle: email:you@example.com or phone:+1555...",
                      "got": item})
                return 1
            channel, value = item.split(":", 1)
            handles.append((channel.strip(), value.strip()))
        cards, result = roles.make_owner(cards, handles=handles, name=args.name)
        if result.get("ok"):
            cardbook.save(cards)
        _out(result)
        return 0 if result.get("ok") else 1
    if args.agent:
        cards, result = roles.add_agent(cards, args.agent, {"email": args.email} if args.email else {})
        cardbook.save(cards)
        _out(result)
        return 0
    summary = roles.summary(cards)
    summary["cards"] = [{"id": c["id"], "name": c["name"], "shelf": cardbook.shelf(c),
                         "role": c.get("role"), "kind": c.get("kind"),
                         "channels": sorted(c.get("handles", {}))} for c in cards]
    summary["refused"] = cardbook.REFUSED
    _out(summary)
    return 0


def cmd_card(args):
    """the connecting card: one person, every lane, and the conversation they already had."""
    from comms.recognica import cards as cardbook
    cards = cardbook.load()
    if args.new:
        card = cardbook.new(args.new, note=args.note or "",
                            kind=cardbook.KIND_AGENT if args.agent else cardbook.KIND_HUMAN)
        cards.append(card)
        cardbook.save(cards)
        _out({"created": card["id"], "card": card})
        return
    if args.link:
        card_id, channel, handle = args.link
        cards, result = cardbook.link(cards, card_id, channel, handle)
        if result.get("linked"):
            cardbook.save(cards)
        _out(result)
        return
    if args.merge:
        keep_id, drop_id = args.merge
        cards, result = cardbook.merge(cards, keep_id, drop_id, args.confirm or "")
        if result.get("merged"):
            cardbook.save(cards)
        _out(result)
        return
    if args.digest:
        from comms import number
        _out(cardbook.digest(cards, args.digest, number.inbox().read()))
        return
    if args.show:
        card = next((c for c in cards if c["id"] == args.show), None)
        _out(card or {"card": None, "why": f"no card {args.show!r}"})
        return
    _out({"cards": [{"id": c["id"], "name": c["name"], "channels": sorted(c.get("handles", {}))} for c in cards],
          "refused": cardbook.REFUSED})


def cmd_mouths(args):
    """every lane, and either its mouth or the reason it has none."""
    from comms import mouth
    rows = mouth.mouths()
    _out({"mouths": rows, "with_a_mouth": sorted(n for n, r in rows.items() if r["mouth"]),
          "with_an_image": sorted(n for n, r in rows.items() if r.get("image")),
          "without": sorted(n for n, r in rows.items() if not r["mouth"])})


def cmd_say(args):
    """the request this lane would make. `--live` is the only thing that posts anything."""
    from comms import mouth
    said = mouth.plan(args.lane, to=args.to, text=args.text, token=args.token, subject=args.subject or "",
                      image=args.image, alt=args.alt)
    if args.live and said.get("sendable"):
        said = {**said, "delivery": mouth.deliver(said)}
    _out(said)
    return 0 if said.get("sendable") else 1


def cmd_reply(args):
    """a stored envelope in, the reply that goes back out, on the lane and target it already names."""
    from comms import mouth, number
    try:
        rows = number.inbox().read()
    except ImportError as exc:
        _out({"sendable": False, "why": str(exc)})
        return 1
    entry = next((r for r in rows if str(r.get("id")) == str(args.id)), None)
    if entry is None:
        _out({"sendable": False, "why": f"no stored message with id {args.id}"})
        return 1
    said = mouth.reply_to(entry, text=args.text, token=args.token or "", image=args.image, alt=args.alt)
    if args.live and said.get("sendable"):
        said = {**said, "delivery": mouth.deliver(said)}
        # a reply that left is the one decision that marks itself, so the short list stays short without
        # anybody remembering to run a second command after every answer.
        from comms import queue
        said = {**said, "queue": queue.record_reply(entry, said.get("delivery"))}
    _out(said)
    return 0 if said.get("sendable") else 1


def cmd_queue(args):
    """the inbox says what arrived; this says what still wants an answer, and takes a decision on one."""
    from comms import number, queue
    if args.mark:
        said = queue.mark({"id": args.mark, "channel": args.lane, "thread": args.thread}, args.as_, note=args.note)
        _out(said)
        return 0 if said.get("ok") else 2
    try:
        rows = number.inbox().read(since_days=args.since)
    except ImportError as exc:
        _out({"pending": 0, "why": str(exc), "ledger": str(queue.ledger())})
        return 1
    if args.summary:
        _out(queue.summary(rows))
        return 0
    waiting = queue.pending(rows, lane=args.lane)
    _out({"pending": waiting, "count": len(waiting), "ledger": str(queue.ledger()),
          "means": "a message is owed until a row names it: mark one replied, ignored or delegated, and the "
                   "inbox keeps growing while this stays the short list"})
    return 0


def cmd_intake(args):
    """what the branch remembers about messages it has already taken, which is how a retry stays one message."""
    from comms import intake
    said = intake.seen()
    said["store"] = str(intake.store_path())
    _out(said)
    return 0


def cmd_replies(args):
    """the outbox: what a lane wanted to say after its ack, and whether the token survived the wait."""
    from comms import replies
    names = [args.lane] if args.lane else replies.lanes()
    if args.send:
        said = [replies.drain(name, text=args.text) for name in names]
        _out({"drained": said})
        return 0 if all(row["failed"] == 0 and row["needs_text"] == 0 for row in said) else 2
    rows = {}
    for name in names:
        held = replies.pending(name)
        rows[name] = {"live": sum(1 for row in held if not row.get("expired")),
                      "expired": sum(1 for row in held if row.get("expired")),
                      "waiting_for": sorted({(row.get("plan") or {}).get("target")
                                             for row in held if (row.get("plan") or {}).get("target")}),
                      "owed": replies.owed(name),
                      "rows": held if args.all else []}
    _out({"queues": rows, "folder": str(replies.folder()),
          "means": "a lane queues a reply when its ack cannot carry the answer, with the token, its deadline, who "
                   "it is for and the message it answers; a dead token is dropped, not sent late; --send --text "
                   "lets the lane build the call, and owed lists the questions still waiting for words"})
    return 0


def cmd_limits(args):
    """what each ceiling costs, and how much of today is spent. no network, no send."""
    from comms import limits
    if args.reset:
        said = limits.reset(args.reset)
        _out(said)
        return 0 if said.get("reset") else 2
    if args.lift:
        said = limits.lift(args.lift)
        _out(said)
        return 0 if said.get("known", True) else 2
    rows = limits.report()
    if args.lane:
        wanted = args.lane.strip().lower()
        if wanted not in rows:
            # a typo used to print an empty table and exit zero, which reads like a lane nobody capped
            _out({**limits.check(wanted), "lanes": sorted(rows)})
            return 2
        rows = {k: v for k, v in rows.items() if k == wanted}
    _out({"limits": rows, "no_ceiling": sorted(k for k, v in rows.items() if not v.get("burst") and not v.get("cap")),
          "spent_today": {k: v.get("used") for k, v in rows.items() if v.get("used")},
          "held": {k: v for k, v in rows.items() if v.get("cooldown_until")}})
    return 0


def cmd_doctor(args):
    """the reason beside the rung: gate variable by variable, and what is one export away."""
    said = doctor.diagnose()
    _out(said)
    return doctor.exit_code(said)


def build_parser():
    p = argparse.ArgumentParser(prog="comms", description="omnichannel, one envelope")
    p.add_argument("--setup", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("setup", help="the plan per lane, in lane order, with the gate each one needs")
    s.add_argument("--lane"); s.set_defaults(func=cmd_setup)
    ex = sub.add_parser("exports", help="the export block the setup page embeds, generated from the lanes (--verbs for the command's own list)")
    ex.add_argument("--verbs", action="store_true", help="the command's own verbs, for the readme")
    ex.set_defaults(func=cmd_exports)
    st = sub.add_parser("status", help="every lane and the rung it sits on, open or closed")
    st.set_defaults(func=cmd_status)
    v = sub.add_parser("verify", help="a stored message becomes a lane's proof, and the lane reads verified")
    v.add_argument("--lane", required=True)
    v.add_argument("--envelope", required=True, help="the id of the message in the inbox")
    v.add_argument("--evidence", required=True, help="where a human can see it: a url, a path, or a date and carrier")
    # --lane, --envelope and --evidence are all required, and the help line above says what evidence is
    v.set_defaults(func=cmd_verify)
    rc = sub.add_parser("receipts", help="the receipts on file and whether their messages are still stored")
    rc.set_defaults(func=cmd_receipts)
    i = sub.add_parser("inbox", help="what arrived, from the shared inbox, newest last")
    i.add_argument("--lane"); i.add_argument("--since", type=float)
    i.set_defaults(func=cmd_inbox)
    w = sub.add_parser("serve", help="the catcher: one route per lane, verifying before it parses")
    w.add_argument("--port", type=int, default=8098)
    w.set_defaults(func=cmd_serve)
    j = sub.add_parser("join", help="a meeting, joined rather than listened to")
    j.add_argument("--platform", default="zoom")
    j.add_argument("--meeting", required=True); j.set_defaults(func=cmd_join)
    wa = sub.add_parser("watch", help="the monitoring lanes: what they watch, and what a pass costs")
    wa.set_defaults(func=cmd_watch)
    g = sub.add_parser("go-live", help="the one lane that publishes rather than replies")
    g.add_argument("--platform", default="twitch")
    g.set_defaults(func=cmd_go_live)
    sg = sub.add_parser("signal", help="the linked device, or a stream it already wrote")
    sg.add_argument("--path", default="link-device")
    sg.add_argument("--stream", default=None,
                    help="a file of signal-cli -o json lines: what shaped, what was refused, and why")
    sg.set_defaults(func=cmd_signal)
    au = sub.add_parser("audio", help="the mic rail per room, and which parts are free software")
    au.add_argument("--meeting", default="zoom")
    au.add_argument("--client", default=None, help="a native client: zoom-client, linphone, baresip")
    au.add_argument("--audit", action="store_true")
    au.set_defaults(func=cmd_audio)
    su = sub.add_parser("signup", help="the four legs an account stands on, per lane")
    su.add_argument("service", nargs="?")
    su.add_argument("--list", action="store_true")
    su.add_argument("--devices", action="store_true", help="what we concluded about driving a phone")
    su.set_defaults(func=cmd_signup)
    rg = sub.add_parser("recognica", help="the contact book: owner, people, agents")
    rg.add_argument("--owner", action="append", metavar="CHANNEL:HANDLE",
                    help="name the owner, repeatable, e.g. email:you@example.com")
    rg.add_argument("--name", help="the owner's name, when you are naming one")
    rg.add_argument("--agent", metavar="NAME", help="add another agent as an entry on the agents shelf")
    rg.add_argument("--email", help="that agent's email handle")
    rg.set_defaults(func=cmd_recognica)
    ca = sub.add_parser("card", help="one person, every lane: the connecting card")
    ca.add_argument("--new"); ca.add_argument("--note")
    ca.add_argument("--agent", action="store_true", help="this entry is software, so it goes on the agents shelf")
    ca.add_argument("--link", nargs=3, metavar=("ID", "CHANNEL", "HANDLE"))
    ca.add_argument("--merge", nargs=2, metavar=("KEEP", "DROP")); ca.add_argument("--confirm")
    ca.add_argument("--show"); ca.add_argument("--digest")
    ca.set_defaults(func=cmd_card)
    li = sub.add_parser("limits", help="each carrier's ceiling, what today has spent, and any hold the carrier asked for (--lift to drop one)")
    li.add_argument("--lane"); li.add_argument("--reset", metavar="LANE"); li.add_argument("--lift", metavar="LANE")
    li.set_defaults(func=cmd_limits)
    mo = sub.add_parser("mouths", help="every lane, and either its mouth or the reason it has none")
    mo.set_defaults(func=cmd_mouths)
    sy = sub.add_parser("say", help="the request a lane would make for one message, and nothing sent unless --live")
    sy.add_argument("--lane", required=True)
    sy.add_argument("--to", default=None)
    sy.add_argument("--text", default="")
    sy.add_argument("--image", default=None, help="a url the carrier fetches itself, for the lanes that take one")
    sy.add_argument("--alt", default=None, help="what the image says, where the carrier caps it")
    sy.add_argument("--token", default=None, help="the reply or callback token, where the carrier needs one")
    sy.add_argument("--subject", default=None)
    sy.add_argument("--live", action="store_true")
    sy.set_defaults(func=cmd_say)
    ry = sub.add_parser("reply", help="reply to a stored message, on the lane and target it already names")
    ry.add_argument("--id", required=True)
    ry.add_argument("--text", default="")
    ry.add_argument("--image", default=None, help="a url the carrier fetches itself, for the lanes that take one")
    ry.add_argument("--alt", default=None, help="what the image says, where the carrier caps it")
    ry.add_argument("--token", default=None)
    ry.add_argument("--live", action="store_true")
    ry.set_defaults(func=cmd_reply)
    q = sub.add_parser("queue", help="what is still owed an answer, and the decision on one message")
    q.add_argument("--lane")
    q.add_argument("--since", type=float)
    q.add_argument("--summary", action="store_true", help="counts by lane and the longest wait")
    q.add_argument("--mark", help="the stored message id to mark")
    q.add_argument("--thread", help="the chat the id belongs to: telegram numbers messages per chat")
    q.add_argument("--as", dest="as_", help="replied, ignored or delegated")
    q.add_argument("--note", default="")
    q.set_defaults(func=cmd_queue)
    it = sub.add_parser("intake", help="what has already arrived, so a carrier's retry is an ack and not a message")
    it.set_defaults(func=cmd_intake)
    rp = sub.add_parser("replies", help="the outbox: replies that had to leave after an ack")
    rp.add_argument("--lane")
    rp.add_argument("--send", action="store_true")
    rp.add_argument("--text", default=None,
                    help="the words for a row that holds a token and not a request, so the lane can build one")
    rp.add_argument("--all", action="store_true")
    rp.set_defaults(func=cmd_replies)
    d = sub.add_parser("doctor", help="the reason beside the rung: which gates are set, and which lane is one export from opening")
    d.set_defaults(func=cmd_doctor)
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--setup":
        argv = ["setup"] + argv[1:]
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        build_parser().print_help()
        return 2
    said = args.func(args)
    # verbs that can fail already return a code; discarding it made `bin/comms` exit 0 on every refusal
    return said if isinstance(said, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
