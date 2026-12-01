"""a picture with no caption is still a message.

thirteen carriers, one envelope, and until now the envelope held text and nothing else. a screenshot of a broken
invoice arrived as `""` on telegram, as `[image]` on line and viber, and on slack it was refused outright with
"a message with no text: an upload", which is the worst of the three because nothing was stored at all.

so media is a list of parts. each part names what a person would call it, where it can be read, and what reading
it costs: a url that opens, or an id plus the token that fetches it. a part that cannot be read says which token
it needs rather than inventing a url, and a lane that has not read its carrier's media shape says so in its
`LANE` dict instead of quietly storing an empty body.

what never goes in a part: the bytes. the inbox is a jsonl read on every post, and a five megabyte photo would be
seven megabytes of base64 nobody opens.
"""
import hashlib

KINDS = ("photo", "video", "voice", "audio", "file", "sticker")
KEYS = ("kind", "url", "mime", "name", "bytes", "id", "auth")
CAP = 10

REFUSED = {
    "an-id-is-not-a-url": "telegram and line hand an id and fetching it needs the bot's own token, so the part "
                          "carries the id and the token instead of a url it does not have",
    "a-filename-is-not-a-kind": "naming a part after its extension: a jpeg from a phone and a jpeg from a scanner "
                                "are both photos, and the kind is what a person would call it",
    "bytes-in-the-envelope": "base64 inside the envelope: the inbox is read on every post, and a five megabyte "
                             "photo would be seven megabytes of text nobody opens",
    "drop-the-caption": "replacing a caption with a filename: the caption is what the person typed, and it stays "
                        "the body",
    "guess-the-media": "reading a field this lane has never seen and calling it a photo: an unread shape says "
                       "unread in the LANE dict",
}


def part(kind, url=None, mime=None, name=None, size=None, id=None, auth=None):
    """one part, all keys present, so a reader never has to ask whether a field exists."""
    said = str(kind or "").strip().lower()
    if said not in KINDS:
        raise ValueError(f"{said or 'no kind'} is not a part kind: {', '.join(KINDS)}")
    if not (url or id or name):
        raise ValueError("a part with no url, id or name is a kind and nothing else: say where it can be read")
    try:
        count = int(size) if size not in (None, "") else None
    except (TypeError, ValueError):
        count = None
    return {"kind": said, "url": url or None, "mime": mime or None, "name": name or None,
            "bytes": count, "id": str(id) if id not in (None, "") else None, "auth": auth or None}


def parts(items):
    """normalise a carrier's list, drop what is not a part, and cap it rather than growing the envelope."""
    out = []
    for item in items or []:
        if isinstance(item, dict) and item.get("kind") in KINDS:
            out.append({k: item.get(k) for k in KEYS})
        if len(out) >= CAP:
            break
    return out or None


def kind_for(mime=None, name=None, said=None):
    """what a person would call this, from the mime type first and the name only as a fallback."""
    if said in KINDS:
        return said
    said = str(mime or "").lower()
    if said.startswith("image/"):
        return "photo"
    if said.startswith("video/"):
        return "video"
    if said.startswith("audio/"):
        # a voice note is opus in an ogg, and whatsapp sends it with no filename at all: the mime says so
        said_voice = "ogg" in said or "opus" in said
        return "voice" if (said_voice or (name or "").lower().endswith((".ogg", ".opus"))) else "audio"
    return "file"


def describe(entry):
    """the one line the inbox and the queue show where a body would be."""
    held = parts((entry or {}).get("media"))
    body = str((entry or {}).get("body") or "").strip()
    if not held:
        return "" if body else "a message with no text, and its media was not read"
    counts = {}
    for item in held:
        counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    words = []
    for kind in KINDS:
        if counts.get(kind):
            words.append(f"{counts[kind]} {kind}" + ("s" if counts[kind] > 1 else ""))
    return ", ".join(words)


def dedupe(entry):
    """two caption-less photos in one album share a timestamp, so the key has to include what they are."""
    held = parts((entry or {}).get("media")) or []
    if not held:
        return ""
    bits = []
    for item in held:
        name = item.get("id") or item.get("url") or item.get("name") or ""
        bits.append(f"{item['kind']}:{name}")
    return hashlib.sha256("|".join(bits).encode("utf-8", "replace")).hexdigest()[:16]
