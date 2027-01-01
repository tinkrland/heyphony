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

KINDS = ("photo", "video", "voice", "audio", "file", "sticker", "contact", "location")
# lat/lon are a location's only way to be read, a vcard can arrive inline rather than behind a url, and a
# thumb is the small version a carrier already made (photon hands back thumbnail_local_path and an xmpp
# thumbnail), which is worth keeping because the full picture may need a token the agent does not have.
KEYS = ("kind", "url", "mime", "name", "bytes", "id", "auth", "lat", "lon", "thumb", "vcard")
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


PRIVATE_HOSTS = (".local", ".internal", ".localhost", ".home", ".lan", ".test")


def fetchable(url, who="the carrier"):
    """a url the carrier opens from its own network, so a host that only resolves inside this box is not one.

    every carrier that takes an image by url takes it by *fetching* it: kakao scrapes the page, telegram downloads
    the photo, line and viber pull it, waha hands the url to whatsapp web. so the url has to be reachable from
    outside, and a link to localhost is a bubble that arrives empty rather than an error anybody sees.
    """
    said = str(url or "").strip()
    if not said:
        return False, "no image url"
    if not said.lower().startswith(("http://", "https://")):
        return False, (f"an image url has to be http or https: {who} fetches it, so data: and file: are not "
                       "urls it can open")
    rest = said.split("://", 1)[1]
    host = rest.split("/", 1)[0].split("@")[-1].split(":")[0].lower()
    if not host or "." not in host:
        return False, f"\"{host or said}\" is not a public host name: {who} fetches the image from its own network"
    if host.startswith(PRIVATE_HOSTS) or host.endswith(PRIVATE_HOSTS):
        return False, (f"\"{host}\" is this box or a private network: {who} fetches the image from its own network, "
                       "so it needs a host the public internet can reach")
    if host.replace(".", "").isdigit():
        parts = host.split(".")
        if parts[0] in ("10", "127", "192", "169") or (parts[0] == "172" and parts[1].isdigit()
                                                       and 16 <= int(parts[1]) <= 31):
            return False, f"\"{host}\" is a private network address: {who} fetches the image from its own network"
    return True, "ok"


def part(kind, url=None, mime=None, name=None, size=None, id=None, auth=None,
         lat=None, lon=None, thumb=None, vcard=None):
    """one part, all keys present, so a reader never has to ask whether a field exists."""
    said = str(kind or "").strip().lower()
    if said not in KINDS:
        raise ValueError(f"{said or 'no kind'} is not a part kind: {', '.join(KINDS)}")
    if said == "location":
        if lat in (None, "") or lon in (None, ""):
            raise ValueError("a location with no latitude and longitude is a place nobody named: send both")
        return {"kind": said, "url": url or None, "mime": mime or None, "name": name or None,
                "bytes": None, "id": str(id) if id not in (None, "") else None, "auth": auth or None,
                "lat": float(lat), "lon": float(lon), "thumb": thumb or None, "vcard": None}
    if said == "contact" and vcard and not (url or id or name):
        return {"kind": said, "url": None, "mime": mime or "text/vcard", "name": name or None,
                "bytes": None, "id": None, "auth": auth or None,
                "lat": None, "lon": None, "thumb": thumb or None, "vcard": str(vcard)}
    if not (url or id or name):
        raise ValueError("a part with no url, id or name is a kind and nothing else: say where it can be read")
    try:
        count = int(size) if size not in (None, "") else None
    except (TypeError, ValueError):
        count = None
    return {"kind": said, "url": url or None, "mime": mime or None, "name": name or None,
            "bytes": count, "id": str(id) if id not in (None, "") else None, "auth": auth or None,
            "lat": None, "lon": None, "thumb": thumb or None, "vcard": None}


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
    if said in ("text/vcard", "text/x-vcard") or (name or "").lower().endswith(".vcf"):
        return "contact"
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
