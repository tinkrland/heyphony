"""exports: the block a person pastes to open the lanes, generated rather than typed.

`docs/setup.md` used to carry the gates as a hand written list, and by the time there were
thirteen lanes it named eight of them: line, viber, wechat, kakaotalk and telegram had no
line at all, so a reader following the page opened five lanes fewer than the tree had. that
is the same failure as the lane table that checked four lanes by hand, and it gets the same
fix: the page embeds this block between two markers, and a test compares the two.

one export per variable rather than one per lane, because a lane with three gates needs all
three and a person pastes lines, not tuples. the lane and its route sit in the comment so a
line can be found by grep after it has been pasted into a file nobody remembers writing.
"""
from comms import envelope, registry

BEGIN = "<!-- exports:begin -->"
END = "<!-- exports:end -->"


def rows(lanes=None):
    """one row per gate variable, in lane order, so the block has no opinion of its own."""
    lanes = registry.lanes() if lanes is None else lanes
    out = []
    for name in sorted(lanes):
        for variable in envelope.gates(lanes[name]):
            out.append({"variable": variable, "lane": name, "route": f"/{name}"})
    return out


def block(lanes=None):
    """the text between the markers in docs/setup.md. no trailing newline, so a test can compare exactly."""
    rows_ = rows(lanes)
    if not rows_:
        return ""
    var_width = max(len(row["variable"]) for row in rows_)
    lane_width = max(len(row["lane"]) for row in rows_)
    lines = []
    for row in rows_:
        head = f"export {row['variable']}=..."
        lines.append(f"{head.ljust(var_width + 13)}# {row['lane'].ljust(lane_width)}  {row['route']}")
    return "\n".join(lines)


def embedded(page_text, begin=None, end=None):
    """the block as the page carries it, or None when the markers are gone."""
    begin = BEGIN if begin is None else begin
    end = END if end is None else end
    if begin not in page_text or end not in page_text:
        return None
    body = page_text.split(begin, 1)[1].split(end, 1)[0]
    fence = [line for line in body.splitlines() if line.strip().startswith("```")]
    if not fence:
        return None
    inner = body.split(fence[0], 1)[1]
    return inner.rsplit(fence[-1], 1)[0].strip("\n")


VERBS_BEGIN = "<!-- verbs:begin -->"
VERBS_END = "<!-- verbs:end -->"


def verbs(parser=None):
    """every verb the command answers, read from the parser rather than from a list beside it.

    a page that lists verbs by hand loses one the moment somebody adds a verb, which is what happened
    here: the readme named twenty one of twenty three and a reader had no way to notice `exports` and
    `intake` were missing. the parser is the only list, so this asks it.
    """
    if parser is None:
        from comms import cli
        parser = cli.build_parser()
    import argparse
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return sorted(action.choices)
    return []


def verbs_help(parser=None):
    """verb -> the one line the command prints for it, with a verb that has none named rather than blank."""
    if parser is None:
        from comms import cli
        parser = cli.build_parser()
    import argparse
    said = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for choice in action._choices_actions:
                said[choice.dest] = (choice.help or "").strip()
    missing = [name for name in verbs(parser) if not said.get(name)]
    if missing:
        raise ValueError(f"these verbs have no help line, so the command cannot say what they do: {missing}")
    return said


def verbs_block(parser=None):
    """the fenced list the readme embeds, one verb per line with the line the command prints for it."""
    said = verbs_help(parser)
    if not said:
        return ""
    width = max(len(name) for name in said)
    return "\n".join(f"{name.ljust(width)}  {said[name]}" for name in sorted(said))


def verbs_embedded(page_text):
    """the verb block as the readme carries it, or None when its markers are gone."""
    return embedded(page_text, VERBS_BEGIN, VERBS_END)
