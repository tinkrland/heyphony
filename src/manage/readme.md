# manage: the number answering

setup ends. this folder is everything after, and it is where the agent actually lives: what arrived, who it was from, what happened when nobody answered, and what a reply would be if a send rail existed.

```mermaid
flowchart TD
    M["manage"] --> Q{"is the host up"}
    Q -- "up" --> A["catcher on :8099<br/>texts posted in as they arrive"]
    Q -- "up" --> B["host client registered<br/>calls ring"]
    Q -- "down" --> C["vendor holds it<br/>sms to email, voicemail to email"]
    A --> IN["inbox.py<br/>jsonl, one row per message, deduplicated by provider id"]
    B --> CALLS["call log read from the client's sqlite"]
    C --> MAIL["mailparse.py<br/>the forwarded carrier email becomes a row"]
    MAIL --> IN
    CALLS --> VIEWS["views.py"]
    IN --> VIEWS
    VIEWS --> R1["messages"]
    VIEWS --> R2["voicemail"]
    VIEWS --> R3["missed calls"]
    R1 --> GUI["gui.py: one thread per person"]
    R2 --> GUI
    R3 --> GUI
    GUI --> D["a draft"]
```

## the two states, as folders

`turnedon/` and `turnedoff/` are not modules, they are the two routing worlds, and each has its own page because the difference is not a setting. when the host is up, texts are posted to a url this host is serving and calls ring a client this host is running. when it is down, a vendor with carrier side forwarding emails the text and the voicemail, and a vendor without it holds nothing, so the message is simply gone. the per vendor table is in `turnedoff/readme.md` and the data behind it is `../providers.py`.

## who gets in, before anything is written down

`allow.py` is the door. the catcher normalizes a message, asks `allow.decide(sender)`, and stores it or does not, so nothing downstream ever sees a refused text and nothing downstream has to remember to filter. the policy file is read again for every message, because a security setting that needs a restart to take effect is a setting that is wrong for the length of the restart.

a refusal answers `200` with `stored: false` and the reason, not a `403`: a carrier that sees an error retries, and a retry storm of refused messages is worse than the refusal. the tally lives in `refused.jsonl` with the reason, the region and a shortened number, and never the body.

## the inbox, and what "unread" means

`inbox/` has one page per kind of thing that arrives: texts, voicemail, missed calls. storage is a jsonl file, deduplicated by the provider's own id, because a retried webhook is not a second text. read state is a sidecar file next to it, because a provider webhook never says whether anyone looked, and pretending a delivery implies reading makes the question "is this new" unanswerable.

## and what leaves

`outgoing/` is short and honest: a draft is kept, nothing is sent. when a send rail is wired it will be sms on this number, paid per message, and not imessage, which lives in the umbrella because it is a different rail with a different free tier.

## the door has three questions, and they are asked in this order

`allow` decides who may reach the agent at all, and it is closed until a human opens it. two policies sit
beside it, and each answers a question the allowlist is not the right instrument for:

| policy | the question | the file | default |
| --- | --- | --- | --- |
| `allow` | is this sender admitted at all | `allow.py` | closed: `list` with an empty list |
| `barring` | is this kind of traffic welcome here | `barring.py` | open: nothing is barred |
| `fdn` | is this number on the fixed list, whatever the allowlist says | `fdn.py` | off: the allowlist decides alone |

the catcher asks all three before a message is written down, in that order, and it reloads each policy per
message so an edit lands on the next text rather than the next restart. the outgoing rails ask barring
before a text or a call leaves, which is the same policy read from the other side.

### barring is opt-in, and the allowlist is why

a second closed door on the same hinge is how somebody locks themselves out of their own number. the
allowlist already refuses every stranger, so barring starts empty and a human adds a class. what it adds
that the allowlist cannot: a rule about a *kind* of number rather than a list of numbers, which is what
`block-types` is for.

    heyphony bar class all_incoming
    heyphony bar block +15550000001
    heyphony bar block-type mobile
    heyphony bar block-virtual on
    heyphony bar check +447700900123 --direction incoming

### the kind of line is a table, not a guess

`block-type` reads `src/lookup/line_type.py`, which is the regulator's own allocation table ported from
`themailtell`'s `thephonetell` branch (see `tools/port_linetypes.py`). the types are the ones a
regulator publishes: `mobile`, `landline`, `tollfree`, `ngn`, `other`.

two things follow, and both are on purpose. a market whose plan encodes no line type (the united states)
answers unknown, so nothing is ever barred there by type: unknown is not a type and cannot match one. and
`block-virtual` is the one rule about voip, because voip is not in the digits. what the tables carry is
the ranges a regulator designates for location-independent services, which is a fact about the block and
never a claim about the line behind it.

### a class this build cannot enforce says so

`premium_rate` bites only where the lookup's own classifier already says premium, and `incoming_roaming`
needs a carrier fact this build cannot see. both are declared, both are reported by `heyphony bar` under
`unenforced`, and neither pretends to work. the alternative, a class that quietly does nothing, is worse
than a class that is missing.

### fdn is a list, and a list has no modes

the allowlist answers "who is welcome" with modes, countries and toggles. fdn answers a narrower question:
is this number one of the fixed ones. it is asked first, it wins over the allowlist, and the allowlist
cannot add to it, because a list another policy can extend is not fixed. an empty list while it is on
admits nobody.

on a sim, fdn is written with pin2 and enforced by the baseband, and it gates what the handset dials.
there is no sim here, so the same list is held at the door on the side a process can hold: arrivals,
with `direction both` offered for the other half of the idea. `heyphony fdn` says which of the two it is
doing, and refuses a brand or a shortcode at the edit, because a fixed list that quietly holds something
unmatchable is a list that fails open.

    heyphony fdn add +447700900123
    heyphony fdn on
    heyphony fdn direction both
    heyphony fdn check +447700900123

### a second call has three behaviours and one lie

`waiting` is the policy for a call that arrives while another is up. the three honest behaviours are
`busy` (486, the caller hears a busy tone and knows), `wait` (180 Ringing, the invite is held, the caller
hears ringback) and `accept` (the second call is answered too, which costs two media streams and a mixing
decision this branch does not do). the client lever is baresip's own `call_max_calls`, so the policy and
the config cannot drift apart.

the lie is promising a queue. a queue is the carrier's equipment, not ours: we ring or we refuse, and the
caller hears whatever the carrier is doing behind that. the plan says so in `limits`.

    heyphony waiting
    heyphony waiting mode busy
    heyphony waiting plan accept
