"""receipts: whether a text was delivered, and what a carrier is actually willing to tell you.

the owner's question was whether this package sends over smpp, because an smpp bind is the one transport that
brings real delivery receipts back with it. the answer is no, and it is worth writing down rather than
assuming: every one of the ten send paths is an HTTP POST to a vendor, so a delivery receipt here is whatever
that vendor chooses to forward, and no vendor is obliged to forward one at all.

that distinction decides what "delivered" means, and it is the reason this module exists:

    accepted        the vendor took the message. this is not delivery and it never was
    sent            the vendor handed it to a carrier. still not the handset
    delivered       a carrier returned a receipt. on a us long code or toll free number this is the rarer
                    state, and an at&t or verizon drop frequently produces no receipt at all
    no receipt      the message is gone and nobody said so. silence is the most common outcome of a drop

so a row here is a claim about what the vendor documents, not about what a phone did. every row is
`verified: False` until a real receipt lands and is written down, and `consumed: False` is the honest state of
the catcher: it has no receipt route yet, so even a vendor that sends one has nowhere to send it.
"""

TRANSPORTS = {
    "http": "an HTTP POST to the vendor's own api, which is what every send path here does",
    "smpp": "a bind to a carrier over smpp, which is the transport that carries real receipts and which "
            "nothing in this package speaks",
}

# what each vendor documents about receipts, in their own words where the words are public
RECEIPTS = {
    "voip.ms": {
        "transport": "http", "dlr": "not documented here", "states": [],
        "docs": "https://wiki.voip.ms/article/SMS-MMS",
        "why": "their wiki documents the inbound SMS/MMS url callback, which is how a text reaches this "
               "number. it does not document an outbound receipt, so none is claimed",
        "verified": False,
    },
    "flowroute": {
        "transport": "http", "dlr": "webhook", "states": ["delivered", "undelivered", "error codes"],
        "docs": "https://developer.flowroute.com/api/messages/v2.2/receive-a-dlr/",
        "why": "Messages v2.2 documents a POST notification of delivery receipts for outbound messages "
               "from long code and toll free numbers",
        "verified": False,
    },
    "signalwire": {
        "transport": "http", "dlr": "status callback", "states": ["queued", "sent", "delivered", "failed"],
        "docs": "https://developer.signalwire.com/rest/send-a-message",
        "why": "a message is created with a status callback url and the platform posts state changes to it",
        "verified": False,
    },
    "anveo": {
        "transport": "http", "dlr": "not claimed", "states": [],
        "docs": "https://www.anveo.com/api.asp",
        "why": "the sms gateway is not wired here at all, so there is no send to receipt",
        "verified": False,
    },
    "questblue": {
        "transport": "http", "dlr": "not claimed", "states": [],
        "docs": "https://questblue.com",
        "why": "their smsv2 is documented for inbound; no outbound receipt is claimed here",
        "verified": False,
    },
    "bulkvs": {
        "transport": "http", "dlr": "not claimed", "states": [],
        "docs": "https://www.bulkvs.com",
        "why": "the openapi is behind a login and no receipt field is recorded here",
        "verified": False,
    },
    "jmp.chat": {
        "transport": "xmpp", "dlr": "none", "states": [],
        "docs": "https://jmp.chat",
        "why": "the inbox is XMPP: there is no webhook and no receipt to post",
        "verified": False,
    },
    "voyced": {
        "transport": "http", "dlr": "not claimed", "states": [],
        "docs": "https://voyced.com",
        "why": "their api is described as under controlled testing and no outbound sms claim is made",
        "verified": False,
    },
    "voxacall": {
        "transport": "http", "dlr": "not claimed", "states": [],
        "docs": "https://voxacall.com",
        "why": "a crypto trunk with nothing public about sms receipts",
        "verified": False,
    },
    "bitcall": {
        "transport": "http", "dlr": "not claimed", "states": [],
        "docs": "https://bitcall.io",
        "why": "an otp/esim/hlr api, and their dids are listed as coming soon",
        "verified": False,
    },
}

CONSUMED = False

REFUSED = {
    "delivered-means-handed-over": "call a message delivered because a vendor said accepted: accepted means "
                                   "the vendor took it, and the handset is a different claim",
    "a-silent-drop-is-invisible": "claim to see a drop nobody reported: on a us long code a carrier drop "
                                  "often returns no receipt at all, so the honest row is silence, not failure",
    "smpp-is-not-a-rail-here": "describe this package as speaking smpp: every send path is an HTTP POST, and "
                               "a bind would be a different product with a different receipt",
    "a-receipt-is-not-a-read-receipt": "treat a delivery receipt as proof somebody read it: nothing in sms "
                                       "carries that",
}


def transport_of(provider):
    row = RECEIPTS.get(provider) or {}
    name = row.get("transport") or "http"
    return {"transport": name, "means": TRANSPORTS.get(name, "an undocumented transport")}


def receipts_for(provider):
    row = RECEIPTS.get(provider)
    if row is None:
        return {"ok": False, "why": "no such provider: " + ", ".join(sorted(RECEIPTS)),
                "transport": None, "verified": False}
    return {"ok": True, "provider": provider, **row, **transport_of(provider),
            "consumed": CONSUMED,
            "means": (f"{provider} speaks {row['transport']} here, and documents "
                      f"{row['dlr']}. this package does not read receipts yet, so even a delivered "
                      "receipt has nowhere to land")}


def receipts_view():
    rows = {name: {"transport": row["transport"], "dlr": row["dlr"], "verified": row["verified"]}
            for name, row in RECEIPTS.items()}
    webhooks = sorted(name for name, row in RECEIPTS.items() if row["dlr"] in ("webhook", "status callback"))
    return {"rows": rows, "consumed": CONSUMED, "documented": webhooks,
            "transport_here": "http",
            "means": (f"nothing here speaks smpp: all {len(rows)} send paths are HTTP POSTs, so a receipt is "
                      f"whatever the vendor forwards. {len(webhooks)} vendors document one "
                      f"({', '.join(webhooks)}), none is verified, and nothing reads them yet"),
            "refused": REFUSED}
