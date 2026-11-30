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


def embedded(page_text):
    """the block as the page carries it, or None when the markers are gone."""
    if BEGIN not in page_text or END not in page_text:
        return None
    body = page_text.split(BEGIN, 1)[1].split(END, 1)[0]
    fence = [line for line in body.splitlines() if line.strip().startswith("```")]
    if not fence:
        return None
    inner = body.split(fence[0], 1)[1]
    return inner.rsplit(fence[-1], 1)[0].strip("\n")
