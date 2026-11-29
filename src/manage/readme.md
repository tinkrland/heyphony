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

## the audio, kept only when somebody turned it on

`recording.py` owns two things and refuses a third. it decides whether a call is kept, and where the file
lands: one file per call, dated by the day, under `~/.local/share/heyphony/recordings` unless a directory is
named, and a second call with the same id gets its own file rather than replacing the first. what it does not
do is capture anything, because the client holding the call already owns that stream, and recording and
transcription read the same capture rather than decoding a call twice.

off is the default and it is not a setting a person has to find. with recording off nothing is captured,
nothing is claimed, and a transcript of that call is not storable, because `transcript.consent` reads this
policy rather than assuming somebody was told. turning it on is one switch, and it is the same switch.

## the words of a call, and the ear that heard them

a call produced audio and then a row saying it happened. `transcript.py` is the trace: one jsonl row per
call, keyed by the call id the rail already uses, so the inbox and a transcript talk about the same call
without either owning the other. the audio is never copied into the store. a path and a hash are recorded
so a row can be checked against the file, and the file stays where the rail put it, under that rail's own
retention.

the ear is not built here, because a speech model is a dependency this package does not take:

| ear | what turns the audio into words |
| --- | --- |
| `whisper` | whisper.cpp's cli on the host: no key, no network, the audio never leaves the machine |
| `openai` | any endpoint that speaks the audio transcriptions shape, the key read at call time |
| `command` | a command of your own, handed the audio path on stdin |

two rules, both the sort a person notices when they are missing. a row is only written when the rail said,
on the call, that the call was recorded, and no switch makes a silent recording storable. rows age out after
`HEYPHONY_TRANSCRIPT_DAYS` (30 by default), `prune` reports what it removed, and that is a policy this store
keeps rather than a promise about anybody else's copies.

## who gets in, before anything is written down

`allow.py` is the door. the catcher normalizes a message, asks `allow.decide(sender)`, and stores it or does not, so nothing downstream ever sees a refused text and nothing downstream has to remember to filter. the policy file is read again for every message, because a security setting that needs a restart to take effect is a setting that is wrong for the length of the restart.

a refusal answers `200` with `stored: false` and the reason, not a `403`: a carrier that sees an error retries, and a retry storm of refused messages is worse than the refusal. the tally lives in `refused.jsonl` with the reason, the region and a shortened number, and never the body.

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

## the inbox, and what "unread" means

`inbox/` has one page per kind of thing that arrives: texts, voicemail, missed calls. storage is a jsonl file, deduplicated by the provider's own id, because a retried webhook is not a second text. read state is a sidecar file next to it, because a provider webhook never says whether anyone looked, and pretending a delivery implies reading makes the question "is this new" unanswerable.

## and what leaves

`outgoing/` is short and honest: a draft is kept, nothing is sent. when a send rail is wired it will be sms on this number, paid per message, and not imessage, which lives in the umbrella because it is a different rail with a different free tier.
