"""kakaotalk: the lane that says no, and says exactly what would change it.

this file is a refusal with a shape rather than a stub with an apology. kakaotalk is the one carrier of the four
where a person cannot reach an agent identity at all, and there are two separate reasons, both of which would
have to move:

    a personal kakaotalk account has no api. there is no webhook, no token, no documented endpoint. the only
    things that talk to a personal account are scrapers and borrowed sessions, and this branch refuses a
    scraper in the envelope's own words rather than in a comment.

    the business path is a different product with a gate in front of it. a kakao channel plus alimtalk (or an
    open builder chatbot) needs a business entity, and alimtalk needs every message template pre-approved
    before it can be sent. that is a broadcast channel wearing a conversation's clothes, not an identity.

and one more, which is why this lane does not even claim the shape: the open builder skill documentation would
not render from this host on 2026-11-30 (the console is a single page application and the documented paths
returned 404 to a reader), so the request and response objects were not read. guessing them and calling the lane
built would be the exact mistake this branch already made once with bluebubbles on the apple branch.

so the state is refused, the reason is a sentence, and the rung above it is named rather than implied.
"""
LANE = {
    "name": "kakaotalk", "folder": "kakaotalk",
    "carrier": "kakaotalk (no api for a personal account; alimtalk and open builder are business products)",
    "intake": "none, and this lane will not pretend to have one",
    "relay": "none: alimtalk sends a pre-approved template, which is a broadcast and not a reply",
    "gate": ("KAKAO_REST_API_KEY", "KAKAO_SENDER_KEY"),
    "state": "refused",
    "evidence": "refused on 2026-11-30: a personal account exposes no api, the business products need a business "
                "entity and pre-approved templates, and the open builder skill docs would not render from this "
                "host, so the payload shape was not read and is not guessed",
}

BLOCKERS = [
    {"what": "a personal kakaotalk account", "why": "no api exists. a scraper is refused, not adapted"},
    {"what": "alimtalk", "why": "a business entity, a sender key, and every template pre-approved before use"},
    {"what": "open builder chatbot", "why": "a kakao channel and a skill server, and the skill payload shape was "
                                            "not readable from this host, so it is unported rather than invented"},
]

UNLOCKS = [
    "paste the skill request and response objects from the open builder console, and the lane becomes a shape "
    "with a test rather than a refusal",
    "or decide this is a business channel, and the lane becomes an alimtalk sender with a template registry",
]


def verify(headers, raw_body="", env=None):
    """there is nothing to verify, and a refusal is a better answer than a false positive."""
    return False, "kakaotalk is refused on this branch: " + BLOCKERS[0]["why"]


def normalize(payload):
    return {"ok": False, "why": "refused", "detail": BLOCKERS[0]["why"]}


def handle(raw_body, headers, env=None):
    """503 rather than 401: nothing is misconfigured, the carrier has no door to knock on."""
    return {"status": 503, "body": {"error": "lane refused", "blockers": BLOCKERS, "unlocks": UNLOCKS,
                                    "means": "this is not a secret waiting to be set, it is a product that does "
                                             "not offer this"}}
