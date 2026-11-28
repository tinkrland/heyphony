"""port thephonetell's numbering tables into this package, once, at build time.

the source is tinkrland/themailtell on its `thephonetell` branch: thirty-seven market tables, each a
list of national prefixes with the line type the regulator allocated them for, plus the known virtual
providers that exist to document a detection gap rather than to pretend a match.

this runs here and not in `src` for the same reason tools/generate_nanp.py does: it is a one-time read
of somebody else's tree, and the package has to stay stdlib with no build step. what lands in `src` is
data and a reader for it, so a copy of thephonetell is never needed to run heyphony.

usage: python3 tools/port_linetypes.py <path to a themailtell checkout on thephonetell>
"""
import json
import pathlib
import re
import subprocess
import sys

KEY = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*:")


def read_string(text, i):
    """a ts string literal starting at the quote at i, with the escapes that appear in these files."""
    out = []
    i += 1
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            nxt = text[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
            i += 2
            continue
        if ch == '"':
            return "".join(out), i + 1
        out.append(ch)
        i += 1
    raise ValueError("unterminated string")


def blocks(text):
    """the top-level {...} objects of a ts array, one dict each."""
    out, depth, start, in_string = [], 0, None, False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                out.append(text[start:i])
                start = None
        i += 1
    return out


def array_of(block, i):
    """the quoted strings inside a [...] starting at the bracket at i, plus the index after it."""
    items, depth, in_string, buf = [], 0, False, None
    while i < len(block):
        ch = block[i]
        if in_string:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                items.append(buf)
                in_string = False
            else:
                buf += ch
        elif ch == '"':
            in_string, buf = True, ""
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return items, i + 1
        i += 1
    return items, i


def fields(block):
    """key: value for a flat object. a value is a string (possibly + concatenated), a bare token, or an array."""
    out, i = {}, 0
    while True:
        m = KEY.search(block, i)
        if not m:
            return out
        key, j = m.group(1), m.end()
        while j < len(block) and block[j] in " \n\t":
            j += 1
        if j >= len(block):
            return out
        if block[j] == "[":
            items, j = array_of(block, j)
            out[key] = items
        elif block[j] == '"':
            parts = []
            while True:
                piece, j = read_string(block, j)
                parts.append(piece)
                k = j
                while k < len(block) and block[k] in " \n\t":
                    k += 1
                if k < len(block) and block[k] == "+":
                    k += 1
                    while k < len(block) and block[k] in " \n\t":
                        k += 1
                    if k < len(block) and block[k] == '"':
                        j = k
                        continue
                break
            out[key] = "".join(parts)
        else:
            k = j
            while k < len(block) and block[k] not in ",\n}":
                k += 1
            out[key] = block[j:k].strip()
            j = k
        i = j


def consts(text):
    """the file's own `const NAME = "url"` declarations, so a citation is a url and not a constant name."""
    out = {}
    for m in re.finditer(r"const\s+([A-Z][A-Z0-9_]*)\s*=\s*\n?\s*\"", text):
        name, i = m.group(1), m.end() - 1
        out[name], _ = read_string(text, i)
    return out


def market_file(path):
    text = path.read_text()
    named = consts(text)
    body = text[text.index("MarketTables"):]
    start = body.index("[", body.index("ranges:"))
    end = body.index("\n  ],", start) if "\n  ]," in body[start:] else len(body)
    ranges = []
    for block in blocks(body[start:end]):
        row = fields(block)
        if not row.get("prefix"):
            continue
        row = {k: row[k] for k in ("prefix", "line_type", "official_name", "citation",
                                   "verified_on", "withdrawn_on", "note") if row.get(k)}
        if row.get("citation") in named:
            row["citation"] = named[row["citation"]]
        ranges.append(row)
    regulator = fields(body[:start]).get("regulator")
    note = None
    tail = body[end:]
    if "note:" in tail:
        note = fields(tail[tail.index("note:"):]).get("note")
    return {"regulator": regulator, "ranges": ranges, "note": note}


def main(source):
    root = pathlib.Path(source)
    markets = {}
    for path in sorted((root / "src" / "markets").glob("*.ts")):
        if path.stem == "index":
            continue
        markets[path.stem.upper()] = market_file(path)
    providers = []
    provider_text = (root / "src" / "providers.ts").read_text()
    named = consts(provider_text)
    for block in blocks(provider_text.split("PROVIDERS")[1]):
        row = fields(block)
        if row.get("provider"):
            if row.get("prefixes") == "null":
                row["prefixes"] = None
            if row.get("citation") in named:
                row["citation"] = named[row["citation"]]
            providers.append(row)
    commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    payload = {
        "meta": {
            "source": "github.com/tinkrland/themailtell",
            "branch": "thephonetell",
            "commit": commit,
            "means": ("line type from the regulator's own allocation table, per market. a range says what a "
                      "number is allocated for, never whether the line behind it is voip in service, and never "
                      "whether it exists"),
            "ported_by": "tools/port_linetypes.py",
        },
        "markets": markets,
        "providers": providers,
    }
    target = pathlib.Path(__file__).resolve().parents[1] / "src" / "lookup" / "linetypes.json"
    target.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    rows = sum(len(m["ranges"]) for m in markets.values())
    print("markets: {}  ranges: {}  providers: {}  -> {}".format(
        len(markets), rows, len(providers), target))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
