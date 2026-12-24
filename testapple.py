"""test-apple: the iMessage lane that needs an Apple ID but not a phone number, and the ramps that host it.

the lane this branch is not. a real iMessage identity with a phone number needs a sim or an esim inside an
iphone, because the number has to be activated by a carrier and registered with apple from the handset. that
was the abandoned project, and nothing here pretends otherwise.

the lane this branch is. an apple id whose only identifier is an email address still signs into messages, and
still sends blue. it is not a number, recipients see an address, there is no green fallback to android, and it
lives on a mac rather than in a carrier. one mac can hold several of them at once, one macOS user account each,
which is the whole reason a single rented mac mini can stand in for a rack of phones:

    one account, one apple id, one messages database, one bridge server on its own port
    the accounts do not share a keychain, a login, or a database, and that is the isolation claim

what a ramp is. a host is a monthly bill and a provisioning step, and this module will not guess either. every
figure below was seen in a search result rather than read off a vendor's own pricing page by a person, so every
row says verified: false and names where it came from. a ramp that says 75 euros and bills 90 is worse than no
ramp, so the number is a claim with a source attached and a rung still to climb.
"""

import math

# the macs. monthly is what the vendor asks for the smallest dedicated apple silicon box, in the currency the
# vendor quotes, because converting here would invent an exchange rate nobody verified.
HOSTS = {
    "scaleway": {
        "name": "Scaleway",
        "monthly": 75, "currency": "EUR", "ram_gb": 8, "chip": "M1", "region": "eu",
        "docs": "https://www.scaleway.com/en/pricing/apple-silicon/",
        "why": "an M1 dedicated at EUR75/month, or EUR0.11/hour, provisioned in minutes rather than days",
        "verified": True,
        "read": '2026-12-24',
        "read_from": 'https://www.scaleway.com/en/pricing/apple-silicon/',
        "saw": 'M1-M Apple M1 8C/8C/16C 3.2GHz, 8 GB, 1x256 GB SSD, 1 Gbps: EUR75 / month, EUR0.11 / hour',
    },
    "macstadium": {
        "name": 'MacStadium',
        "monthly": 109,
        "currency": 'USD',
        "ram_gb": 8,
        "chip": 'M1',
        "region": 'us',
        "docs": 'https://macstadium.com/pricing',
        "why": 'the mature operator, and the only row whose price the vendor does not publish: Orka, remote desktops and Mac Cloud Compute each route to contact sales, so 109 is what a search result said and not a figure this branch can stand behind',
        "verified": False,
        "published": False,
        "saw": 'no price on the page: every product ends in Contact sales',
    },
    "macduty": {
        "name": 'MacDuty',
        "monthly": 58,
        "currency": 'USD',
        "ram_gb": 8,
        "chip": 'M1',
        "region": 'eu',
        "docs": 'https://macduty.com/',
        "why": 'from US$58 a month paid yearly plus VAT, or US$8.79 a day: the memory and disk are chosen after the generation, so the floor is the M1. the M4 tier is US$84 a month and a day rental starts at EUR7.99',
        "verified": True,
        "read": '2026-12-24',
        "read_from": 'https://macduty.com/',
        "saw": '2020 Mac mini M1: From US$58 a month, paid yearly + VAT, from US$8.79 a day',
    },
    "hostmyapple": {
        "name": "HostMyApple",
        "monthly": 59.99, "currency": "USD", "ram_gb": 16, "chip": "i7", "region": "us",
        "docs": "https://www.hostmyapple.com/dedicated-mac-hosting",
        "why": "the cheapest dedicated tier seen: from $59.99/month, and it is an intel mini with 16GB",
        "verified": True,
        "read": '2026-12-24',
        "read_from": 'https://www.hostmyapple.com/dedicated-mac-hosting',
        "saw": 'Mac mini Dedicated Cloud 3.0GHz i7 16GB macOS Monterey $59.99/mo, and an M1 8GB tier at $64.99 on the same page',
    },
}

# the bridges. both are open source and both need a mac that stays awake, which is the cost of not owning the
# number: the phone is replaced by an operating system you rent.
BRIDGES = {
    "bluebubbles": {
        "name": "BlueBubbles",
        "kind": "open source",
        "needs": ["a mac that stays awake", "one signed-in apple id", "full disk access for the server",
                  "accessibility for the helper"],
        "needs_phone_number": False,
        "per_identity": "one server process per apple id, its own port and its own password",
        "docs": "https://bluebubbles.app/",
        "why": "read at 76d2b2e rather than cited: an http api in front of the messages database, so a fleet is a "
               "loop over ports. bluebubbles.py speaks it, and the password is a query parameter, not a header",
        "read": "bluebubbles.py",
        "verified": False,
    },
    "airmessage": {
        "name": "AirMessage",
        "kind": "open source",
        "needs": ["a mac that stays awake", "one signed-in apple id", "a relay or a server of its own"],
        "needs_phone_number": False,
        "per_identity": "one server per apple id, and historically a relay account in the middle",
        "docs": "https://airmessage.org/",
        "why": "the older of the two, and the one whose relay is another account in the path, which is one more "
               "thing to be locked out of",
        "verified": False,
    },
}

LANES = {
    "phone-number": {
        "state": "abandoned",
        "why": "true iMessage with a phone number needs an esim activated in an iphone, and that project was "
               "abandoned. nothing on this branch brings it back",
    },
    "byo-apple-id": {
        "state": "this branch",
        "why": "bring your own apple id whose identifier is an email address. this is not a fallback: signing "
               "messages into it on a mac registers the address as a real imessage identity, with no sim, no esim, no "
               "iphone and no phone number anywhere in the path",
        "requires": ["a mac", "an apple id", "an email address for that apple id"],
        "address_source": "an inbox the email lane already runs, carlyemail or agentmail, or an icloud address",
    },
}

PHONE_NUMBER_LANE_NEEDS = ["an esim activated inside an iphone", "a phone number apple can see the handset for"]
ALIASES = {"email-only": "byo-apple-id", "email": "byo-apple-id", "byo": "byo-apple-id"}

# where the address comes from. the omni branch already provisions mailboxes, and an apple id can be created
# with any address, so the identity and the inbox can be one thing rather than two.
ADDRESS_SOURCES = {
    "carlyemail": {"free": "3 inboxes and 1000 emails a month, custom domain included, no card",
                    "address": "one inbox per identity, on a domain you own",
                    "source": "omni branch, email/email_lane.py PROVIDERS", "verified": True,
                    "verified_what": "the free tier and the custom domain, from their own page"},
    "agentmail": {"free": "agentmail.to addresses only: a custom domain is a paid-plan feature",
                   "address": "one inbox per identity",
                   "source": "omni branch, email/email_lane.py PROVIDERS", "verified": True,
                   "verified_what": "the domain paywall, per the owner; the plan figures are still unread"},
    "icloud": {"free": "an icloud address created alongside the apple id",
                "address": "the apple id itself", "source": "apple's own signup", "verified": False,
                "verified_what": "nobody here has created one on a rented mac"},
}

APPLE_ACCOUNT_2FA = {
    "what": "apple id creation and sign-in normally ask for two-factor: a trusted phone number, or a trusted device",
    "not_the_identity": "that number is apple's account security, not the imessage identity, which stays an address",
    "options": ["a trusted device on the rented mac, enrolled once", "one number reused for every account, which links them in apple's eyes"],
    "means": "the lane needs no esim and no number as an identity, and may still need one number once, at account creation",
}

# what one concurrent user session costs. messages plus a bridge server is a small app but a real one, and the
# figure is an assumption with a range rather than a measurement, which is why it is named here and printed.
PER_SESSION_MB = {"min": 350, "max": 600}
# the share of a mac's ram that a person should leave alone: the window server, mds, and the rest of macOS.
USABLE_SHARE = 0.75
FIRST_PORT = 1234

REFUSED = {
    "one-address-two-identities": "point two seats at one mailbox: an apple id is unique, so two identities on one "
                                  "address are one identity with two stories",
    "a-number-for-the-identity": "call the trusted phone number an identity: it is apple's account security, and "
                                 "the address is what a recipient sees",
    "an-icloud-address-only": "claim only an icloud address works: an apple id can be created with a mailbox you "
                              "already run, which is the whole reason the email lane is in this page",
    "a-number-you-do-not-own": "hand out a phone number this host does not hold: a byo apple id is an "
                               "address, and pretending otherwise breaks at the first recipient who replies",
    "one-apple-id-across-accounts": "sign several user accounts into the same apple id: the sessions fight over "
                                    "one messages database and the isolation claim becomes a story",
    "assume-apple-will-not-notice": "promise this survives apple's attention: these are consumer accounts on "
                                    "consumer hardware, and a fleet of them sending at volume is the shape they "
                                    "watch for",
    "an-esim-lane": "claim the phone-number lane: that needs an esim in an iphone, and it was abandoned",
    "bulk-from-consumer-accounts": "use this for broadcasts: one identity per conversation is the only pace that "
                                   "does not look like a marketing list",
    "green-bubble": "fall back to sms for a recipient without imessage: there is no number here to fall back to",
}


def hosts():
    """the four ramps, cheapest first, with the currency each vendor actually quotes."""
    order = sorted(HOSTS, key=lambda name: (HOSTS[name]["monthly"], name))
    return [dict(HOSTS[name], host=name) for name in order]


def host(name):
    row = HOSTS.get(str(name or "").strip().lower())
    if not row:
        return None, {"ok": False, "why": "no such host", "hosts": sorted(HOSTS)}
    return dict(row, host=str(name).strip().lower()), {"ok": True}


def bridges():
    return [dict(row, bridge=name) for name, row in sorted(BRIDGES.items())]


def accounts_fit(ram_gb, per_session_mb=None):
    """how many isolated accounts a mac of this size holds, as a range and an assumption, never one number."""
    per = per_session_mb or PER_SESSION_MB
    try:
        ram = float(ram_gb)
    except (TypeError, ValueError):
        return {"ok": False, "why": "ram_gb must be a number of gigabytes"}
    if ram <= 0:
        return {"ok": False, "why": "a mac with no memory holds no accounts"}
    usable_mb = ram * 1024 * USABLE_SHARE
    most = max(1, int(usable_mb // per["min"]))
    fewest = max(1, int(usable_mb // per["max"]))
    return {"ok": True, "ram_gb": ram, "min": fewest, "max": most,
            "assumption": f"one live session costs {per['min']}-{per['max']}MB and macOS keeps "
                          f"{int((1 - USABLE_SHARE) * 100)}% of the ram for itself",
            "means": f"a {ram:g}GB mac holds about {fewest} to {most} isolated apple ids, and the honest answer "
                     "is the lower number until you have watched them all stay awake"}


def cost_per_identity(host_name, accounts):
    """the figure that decides whether this lane is worth renting at all."""
    row, said = host(host_name)
    if not said.get("ok"):
        return said
    try:
        count = int(accounts)
    except (TypeError, ValueError):
        return {"ok": False, "why": "accounts must be a whole number"}
    if count <= 0:
        return {"ok": False, "why": "a bill split across no accounts is not a cost per identity"}
    ceiling = accounts_fit(row["ram_gb"])
    return {"ok": True, "host": row["host"], "accounts": count, "monthly": row["monthly"],
            "currency": row["currency"], "per_identity": round(row["monthly"] / count, 2),
            "fits": count <= ceiling["max"],
            "ceiling": ceiling["max"],
            "means": f"{count} identities on one {row['chip']} at {row['monthly']} {row['currency']}/month is "
                     f"{round(row['monthly'] / count, 2)} {row['currency']} each, before any bridge or apple "
                     "account risk"}


def plan(host_name, accounts, bridge="bluebubbles"):
    """the ramp for one host: what to rent, what to create, and in what order."""
    row, said = host(host_name)
    if not said.get("ok"):
        return said
    chosen = dict(BRIDGES.get(str(bridge or "").strip().lower()) or {}, bridge=str(bridge).strip().lower()) if str(bridge or "").strip().lower() in BRIDGES else None
    if not chosen:
        return {"ok": False, "why": "no such bridge", "bridges": sorted(BRIDGES)}
    try:
        count = int(accounts)
    except (TypeError, ValueError):
        return {"ok": False, "why": "accounts must be a whole number"}
    ceiling = accounts_fit(row["ram_gb"])
    if count <= 0:
        return {"ok": False, "why": "a ramp with no accounts has nothing to isolate"}
    if count > ceiling["max"]:
        return {"ok": False, "why": f"{count} accounts will not fit: {ceiling['means']}", "ceiling": ceiling["max"]}

    seats = [{"n": n, "user": f"im{n:02d}", "port": FIRST_PORT + n - 1,
              "password": f"generated for im{n:02d} and never reused",
              "apple_id": "byo, email only, one per account"}
             for n in range(1, count + 1)]
    steps = [
        f"rent the {row['chip']} at {row['name']} for {row['monthly']} {row['currency']}/month and confirm it is "
        "dedicated rather than a virtual slice, because a shared box cannot hold separate user sessions",
        f"create {count} macOS user accounts, one per identity, and turn off automatic login for every one of them",
        f"install {chosen['name']} once, then run one server per account: ports {seats[0]['port']} to "
        f"{seats[-1]['port']}, a distinct password each, never a shared one",
        "sign each account into its own apple id, by email only, and never the same id twice",
        "grant full disk access to the server and accessibility to the helper in each account, which is the step "
        "that silently fails when a fleet is cloned from a template",
        "verify from a real iphone: send, receive, and watch a read receipt come back, because a bridge that "
        "starts is not a bridge that delivers",
    ]
    return {"ok": True, "host": row["host"], "bridge": chosen["bridge"], "accounts": seats,
            "ceiling": ceiling["max"], "assumption": ceiling["assumption"], "steps": steps,
            "cost": cost_per_identity(row["host"], count),
            "verified": False,
            "limits": [REFUSED["a-number-you-do-not-own"], REFUSED["green-bubble"],
                       REFUSED["assume-apple-will-not-notice"]],
            "means": f"{count} email-only apple ids on one rented mac, {ceiling['min']}-{ceiling['max']} the "
                     "machine can hold, none of it proven until an iphone answers one of them"}


def lane(name):
    """one lane by name, with the older spelling still answering: a rename must not break a caller."""
    key = ALIASES.get(str(name or "").strip().lower(), str(name or "").strip().lower())
    return LANES.get(key)


def address_plan(provider, count, domain="agents.example"):
    """one mailbox per identity, because the same address can be the apple id and the inbox the agent reads."""
    row = ADDRESS_SOURCES.get(str(provider or "").strip().lower())
    if not row:
        return {"ok": False, "why": "no such address source", "sources": sorted(ADDRESS_SOURCES)}
    try:
        seats = int(count)
    except (TypeError, ValueError):
        return {"ok": False, "why": "count must be a whole number"}
    if seats <= 0:
        return {"ok": False, "why": "no identities, no addresses"}
    if row["address"].startswith("one inbox") and not str(domain or "").strip().count("."):
        return {"ok": False, "why": "a custom-domain inbox needs a domain that has a dot in it"}
    rows = [{"n": n, "address": f"im{n:02d}@{str(domain).strip()}", "apple_id": f"im{n:02d}@{str(domain).strip()}",
             "also": "the same mailbox the email lane reads, so one identity answers two rails"}
            for n in range(1, seats + 1)]
    return {"ok": True, "provider": str(provider).strip().lower(), "domain": str(domain).strip(), "seats": rows,
            "two_factor": APPLE_ACCOUNT_2FA,
            "means": f"{seats} addresses on one domain: each is an apple id and an inbox, which is the point of "
                     "reusing the email lane rather than minting icloud addresses"}


def explain(rows=None):
    if rows is None:
        rows = hosts()
    cheapest = rows[0] if rows else None
    if not cheapest:
        return "no ramp is priced here"
    ten = cost_per_identity(cheapest["host"], 10)
    return (f"{len(rows)} ramps, cheapest {cheapest['name']} at {cheapest['monthly']} {cheapest['currency']}"
            f"/month; ten email-only apple ids on it is {ten['per_identity']} {ten['currency']} each. the phone "
            "number lane needs an esim and stays abandoned, so this is an address, not a number")
