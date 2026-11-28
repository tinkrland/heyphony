"""one-off: replace dnd with fdn across the tree (the owner corrected the service name)."""
import pathlib
import re

ROOT = pathlib.Path(".")


def patch(path, pairs, required=True):
    p = ROOT / path
    s = p.read_text()
    for old, new in pairs:
        if old not in s:
            if required:
                raise SystemExit(f"{path}: missing {old[:60]!r}")
            continue
        s = s.replace(old, new)
    p.write_text(s)
    print(f"patched {path}")


# ---- catcher: the fixed list is asked first and wins over the allowlist ----
patch("src/manage/catcher.py", [
    ("from src.manage import allow, barring, dnd, inbox",
     "from src.manage import allow, barring, fdn, inbox"),
    ('''            door = policy or allow.load()
            allowed, why = allow.decide(entry.get("sender"), door)
            listed = allow.normalize_number(entry.get("sender")) in [
                allow.normalize_number(n) for n in (door.get("allow_numbers") or [])]
            if allowed:''',
     '''            # the fixed dial list is asked before anything else and cannot be widened by the
            # allowlist: a list another policy can extend is not fixed
            fixed, fixed_why = fdn.decide(entry.get("sender"), "incoming", fdn.load())
            door = policy or allow.load()
            allowed, why = allow.decide(entry.get("sender"), door)
            if allowed and not fixed:
                allowed, why = False, "fdn: " + fixed_why
            if allowed:'''),
    ('''                else:
                    quiet = dnd.decide(entry.get("sender"), "texts", dnd.load(), listed=listed)
                    if quiet.get("active") and quiet.get("action") == "refuse":
                        allowed, why = False, "dnd: " + quiet["why"]
''', ""),
])

# ---- cli: dnd out, fdn in ----
cli = (ROOT / "src/runner/cli.py").read_text()

start = cli.index("def cmd_dnd(args):")
end = cli.index("def cmd_waiting(args):")
cli = cli[:start] + '''def cmd_fdn(args):
    """the fixed dial numbers: one list, no modes, and nothing that can widen it."""
    from src.manage import fdn
    if not getattr(args, "action", None):
        policy = fdn.load()
        _out({"policy": policy, "means": fdn.explain(policy), "refuses": fdn.REFUSED,
              "directions": list(fdn.DIRECTIONS),
              "usage": "heyphony fdn on | off | direction incoming|both | add +1... | remove +1... | clear"})
        return 0
    if args.action == "check":
        if not getattr(args, "number", None):
            _out({"ok": False, "why": "fdn check needs a number"})
            return 1
        allowed, why = fdn.decide(args.number, "incoming")
        _out({"number": args.number, "allowed": allowed, "why": why,
              "means": fdn.explain()})
        return 0 if allowed else 1
    policy, said = fdn.apply(fdn.load(), args.action, getattr(args, "value", None) or getattr(args, "number", None))
    if said.get("ok"):
        fdn.save(policy)
    _out(dict(said, policy=policy, means=fdn.explain(policy)))
    return 0 if said.get("ok") else 2


''' + cli[end:]

# the parser block for dnd becomes the parser block for fdn
old_parser = re.search(r'    d = sub\.add_parser\("dnd".*?\n(?=    w = sub\.add_parser\("waiting")', cli, re.S)
if not old_parser:
    raise SystemExit("dnd parser block not found")
cli = cli[:old_parser.start()] + '''    f = sub.add_parser("fdn", help="the fixed dial numbers: a list that nothing else can widen")
    f.add_argument("action", nargs="?",
                   choices=["on", "off", "direction", "add", "remove", "clear", "check"],
                   help="check takes a number; the rest edit the list")
    f.add_argument("number", nargs="?", help="the number for add, remove or check")
    f.add_argument("--value", help="for direction: incoming or both")
    f.set_defaults(func=cmd_fdn)
''' + cli[old_parser.end():]
cli = cli.replace("cmd_dnd(", "cmd_fdn(")
(ROOT / "src/runner/cli.py").write_text(cli)
print("patched src/runner/cli.py")

# ---- the command index ----
index = (ROOT / "src/setup/commands/readme.md").read_text()
rows = [line for line in index.splitlines() if line.startswith("| `heyphony dnd")]
for row in rows:
    index = index.replace(row + "\n", "")
index = index.replace("| `heyphony waiting", """| `heyphony fdn [on|off|direction|add|remove|clear|check]` | manage | the fixed dial numbers: one list, "
                   "incoming unless told both, and nothing that can widen it | yes |
| `heyphony waiting""", 1)
(ROOT / "src/setup/commands/readme.md").write_text(index)
print("patched the command index")

# ---- the pages ----
readme = (ROOT / "readme.md").read_text()
readme = readme.replace("""    heyphony dnd mode hours
    heyphony dnd hours 22:00-07:00             # the caller hears ringback, or voicemail: the answer
                                               # says which lever did it
""", """    heyphony fdn add +447700900123             # the fixed dial numbers, and nothing else gets through
    heyphony fdn on                            # the allowlist cannot add to it
""")
readme = readme.replace("three services beside the allowlist, and the kinds of number they refuse",
                        "three services beside the allowlist, and the kinds of number they refuse")
(ROOT / "readme.md").write_text(readme)

manage = (ROOT / "src/manage/readme.md").read_text()
manage = re.sub(r"\n### dnd:.*?(?=\n### |\Z)", "", manage, flags=re.S)
(ROOT / "src/manage/readme.md").write_text(manage)
print("patched the pages")

# ---- dnd is gone ----
(ROOT / "src/manage/dnd.py").unlink()
print("removed src/manage/dnd.py")
