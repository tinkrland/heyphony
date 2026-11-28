"""line type: what the regulator allocated a number for, read from a table rather than guessed.

the data is ported from tinkrland/themailtell on its `thephonetell` branch (see
tools/port_linetypes.py), which is thirty-six market tables of national prefixes and the line type the
regulator designated for each, plus the known virtual providers that exist to document a gap.

three things this file will not do, because the source is honest about them and so is this:

1. a range is not a line. `07700` in the uk is allocated for mobile, and that says nothing about
   whether the sim behind a particular number is in a phone or a pager, or whether it exists at all.
2. voip is not in the digits. the source carries no `fixed_voip` or `non_fixed_voip` rows, because a
   consumer voip app draws its numbers from the same national blocks as a carrier. what it does carry
   is the ranges *designated* for location-independent services (the uk's 056), which is a signal
   about the range and never a claim about the line.
3. a market with no rows is not an empty answer. the united states has no table on purpose: in the
   nanp, blocks are allocated to carriers, so line type is a carrier question and a range lookup is
   unknown rather than guessed.

so the answer names the market, the row it matched, the row's citation and the date somebody checked
it, and it keeps the gap in the same breath.
"""
import json
import pathlib

from src.manage import allow

TABLE_PATH = pathlib.Path(__file__).with_name("linetypes.json")

# the source's own vocabulary, and the one this file reports. `ngn` is a non-geographic number and
# `other` is everything a regulator lists that is neither a mobile nor a landline (personal numbers,
# corporate numbers, the location-independent ranges).
LINE_TYPES = ("mobile", "landline", "tollfree", "ngn", "other")

# the words a regulator uses when it means "this range is for services rather than for a line in a
# place". matched against the row's official name and note, never against a vendor's marketing.
VIRTUAL_WORDS = ("location independent", "location-independent", "voip", "virtual")

LIMITS = {
    "range": ("a range says what a number is allocated for. it does not say the line is in service, "
              "whose it is, or what equipment answers it"),
    "voip": ("voip is a provider question. consumer apps draw numbers from ordinary national blocks, so "
             "the digits cannot say voip and this file will not pretend they do"),
    "existence": "nothing here is a request: no number is called, texted or probed",
}

REFUSED = {
    "type-as-a-verdict": "a range allocation is evidence about a block, never a statement about a person",
    "voip-from-a-prefix": "no table row claims a line is voip; the virtual signal is about the range",
    "guess-the-market": "a number the dial code table cannot place gets no type at all",
    "us-line-type": ("the nanp encodes no line type, so a us number is answered with the market's own note "
                     "rather than a type this file cannot see"),
}


def table(path=None):
    return json.loads(pathlib.Path(path or TABLE_PATH).read_text())


def meta(path=None):
    return table(path)["meta"]


def _market_of(number):
    """the iso market for a number, from the same dial-code table the allowlist uses."""
    country = allow.country_of(number)
    if not country:
        return None
    if country == "NANP":
        return "US"          # both us and ca carry no rows, and us names why
    return country


def _national(number, market):
    """the national significant number: everything after the dial code, with no trunk zero."""
    country = allow.country_of(number)
    digits = number.lstrip("+")
    for code in sorted(allow.DIAL_CODES, key=len, reverse=True):
        if allow.DIAL_CODES[code] == country and digits.startswith(code.lstrip("+")):
            national = digits[len(code.lstrip("+")):]
            return national[1:] if national.startswith("0") else national
    return digits


def _virtual(row):
    text = " ".join(str(row.get(k) or "") for k in ("official_name", "note")).lower()
    for word in VIRTUAL_WORDS:
        if word in text:
            return {"strength": "range designation",
                    "why": "the regulator designates this range for location-independent or virtual services",
                    "means": "the block is for services, not for a line at an address. the line itself can still be anything"}
    return None


def type_of(number, market=None, path=None):
    """the line type a regulator's table gives this number, or an answer that says why it cannot."""
    data = table(path)
    market = market or _market_of(number)
    answer = {"number": number, "market": market, "line_type": None, "official_name": None,
              "citation": None, "verified_on": None, "virtual_signal": None, "how": None,
              "withheld": {}, "limits": LIMITS, "verified": False}
    if not market:
        answer["how"] = "the dial code table cannot place this number, so no market table applies"
        answer["withheld"]["line_type"] = "no market, so no allocation table to read"
        return answer
    rows = (data["markets"].get(market) or {})
    if not rows:
        answer["how"] = "this market has no table here"
        answer["withheld"]["line_type"] = "no numbering table for {}".format(market)
        return answer
    if not rows.get("ranges"):
        answer["how"] = rows.get("note") or "the plan encodes no line type"
        answer["withheld"]["line_type"] = answer["how"]
        return answer
    national = _national(number, market)
    match, best = None, -1
    for row in rows["ranges"]:
        prefix = row.get("prefix") or ""
        if prefix and national.startswith(prefix) and len(prefix) > best:
            match, best = row, len(prefix)
    if not match:
        answer["how"] = "no row in the {} table matches this prefix".format(market)
        answer["withheld"]["line_type"] = "the prefix is not in the table, which is a gap rather than a type"
        return answer
    answer.update({"line_type": match.get("line_type"), "official_name": match.get("official_name"),
                   "citation": match.get("citation"), "verified_on": match.get("verified_on"),
                   "how": "the {} table, {} row".format(market, match.get("prefix")),
                   "virtual_signal": _virtual(match),
                   "verified": True})
    answer["withheld"]["in_service"] = LIMITS["range"]
    if not answer["virtual_signal"]:
        answer["withheld"]["voip"] = LIMITS["voip"]
    return answer


def providers(market=None, path=None):
    """the known virtual providers, which document a detection gap rather than a match."""
    rows = table(path)["providers"]
    if market:
        rows = [r for r in rows if not r.get("markets") or market.lower() in [m.lower() for m in r["markets"]]]
    return [{"provider": r.get("provider"), "kind": r.get("kind"), "prefixes": r.get("prefixes"),
             "note": r.get("note"), "citation": r.get("citation"), "verified_on": r.get("verified_on")}
            for r in rows]


def is_virtual(answer):
    """a barring decision needs one bit: is this range designated for services rather than for a line."""
    return bool(answer.get("virtual_signal"))


def explain(answer=None):
    if answer is None:
        data = table()
        return ("{} market tables ported from {} on `{}`: line type comes from the regulator's own "
                "allocation rows, a range is not a line, and voip is a provider question rather than a "
                "prefix".format(len(data["markets"]), data["meta"]["source"], data["meta"]["branch"]))
    if answer.get("line_type"):
        said = "{} ({}), from the {} table".format(answer["line_type"], answer.get("official_name") or "range",
                                                   answer["market"])
        if answer.get("virtual_signal"):
            said += "; the range is designated for location-independent services"
        return said
    return "no type: {}".format(answer["withheld"].get("line_type") or "unknown")
