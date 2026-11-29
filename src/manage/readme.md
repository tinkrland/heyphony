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

## whether the text arrived, and what silence means

a send leaves a row saying it went. that row is not delivery, and the gap between the two is where a text goes
missing without anybody noticing. this is the rail that closes it as far as a vendor allows, and no further.

nothing here speaks smpp, so a receipt is whatever the vendor chooses to forward. `receipts` holds the table:
flowroute documents a POST notification on Messages v2.2, signalwire documents a status callback, voip.ms
documents its inbound callback and no outbound receipt, and the other seven claim nothing. every row stays
`verified: false` until a real message is watched through one.

the consumer is a route, not a promise. `POST /receipt` on the catcher takes a receipt, decides whose it is by
the shape of the payload rather than by alphabetical order, and records it in `receipts.jsonl` at 0600. it
never touches the inbox, because a receipt is not a message. matching works on the provider id the send row
now keeps, parsed from the response the vendor returned at send time, which is the one thing that had to be
added before any of this could work at all.

`heyphony receipts --check <provider id>` answers with one of three words, and the third is the point:

| answer | what it means |
| --- | --- |
| `delivered` | a carrier returned a receipt. the strongest thing a vendor can tell you |
| `failed` | a receipt with a failure, and the vendor's code kept beside it |
| `unknown` | no receipt. not delivered, not failed, unknown, because a carrier that dropped this text silently looks exactly like this |

`unknown` exits 3 rather than 1: silence is not an error, it is the answer, and the command refuses to dress
it up as success.

## the picture that arrives with a text

an mms never puts pixels in a webhook. it arrives as a text plus one or more urls on the carrier's own host, and
those urls behave like any other file on somebody else's server: they expire in days, they can want the
account's login, and they can be any size the sender felt like sending. so "the agent can see the screenshot"
is three separate facts, and this folder only claims the middle one.

the url is kept in the envelope, and the bytes are taken while the message is being stored, because a url
fetched an hour later is a url that may already be dead. the fetch runs after the row is written, under an
8MB cap, with the content type deciding the suffix and no guessing at the bytes. one folder per day under
`~/.local/share/heyphony/media/`, and a sidecar beside the inbox that records what was kept, what failed, and
the hash of each file, so `media check` can say whether the file on disk is still the file that arrived.

what it does not do, stated because the gap is invisible otherwise: it does not authenticate to a carrier, so
a url behind the account's login answers 401 and is written down as a 401. it does not read the picture,
because fetching a jpeg is not describing it. and a kept voice note is still just a file: transcribing it is
the transcript rail's job.

## whether it arrived, which is a different question from whether it left

a send path here is an HTTP POST to a vendor, so a delivery receipt is whatever that vendor chooses to forward.
nothing in this package speaks smpp, which is the transport that carries real receipts back with it, and that
is worth saying plainly because it decides what "delivered" can mean: accepted is the vendor taking it, sent is
the vendor handing it to a carrier, and delivered is a carrier returning a receipt. on a us long code or a toll
free number the last one is the rarer state, and a drop at at&t or verizon frequently produces no receipt at
all, so the most common outcome of a silent drop is silence.

`receipts.py` is the table of what each vendor documents, every row `verified: False`, and `consumed: False` is
its honest headline: the catcher has no receipt route, so even a vendor that posts one has nowhere to post it.
`heyphony receipts` prints the whole table, and `heyphony receipts --provider flowroute` prints one row in the
vendor's own words.

## the inbox, and what "unread" means

`inbox/` has one page per kind of thing that arrives: texts, voicemail, missed calls. storage is a jsonl file, deduplicated by the provider's own id, because a retried webhook is not a second text. read state is a sidecar file next to it, because a provider webhook never says whether anyone looked, and pretending a delivery implies reading makes the question "is this new" unanswerable.

## and what leaves

`outgoing/` is short and honest: a draft is kept, nothing is sent. when a send rail is wired it will be sms on this number, paid per message, and not imessage, which lives in the umbrella because it is a different rail with a different free tier.
