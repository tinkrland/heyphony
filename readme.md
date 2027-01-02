# omni

*turn one number into the rest of the stack: every carrier people already use, in one place an agent can read*

this branch is the omnichannel half of heyphony, and it exists because a number is not a conversation. the number is one rail: somebody calls it, somebody texts it, and heyphony on `main` makes that handleable by a process. everything else people actually reach each other on is not the number, and that is what lives here: fifteen lanes, one envelope, and a catcher that verifies before it parses anything, with whatever scheme the carrier actually gives you.

if you are looking for the number, the inbox, the call log or the install, you are on the wrong branch. `main` holds all of that, and this branch depends on it rather than the other way around.

> **this line used to be called `comms`,** on the umbrella repo, and it is called `omni` here. the rename is the whole of the difference: same folders, same one-way dependency, same rule that a carrier is a carrier.

## what lives here

one folder per carrier, because a carrier is the unit of anything that can be documented, gated and refused in the same shape. the table is read out of the `LANE` dicts, and a test fails if a folder and its row disagree.

| lane | the carrier | intake | gated by | state of the lane |
| --- | --- | --- | --- | --- |
| `email` | agentmail and carlyemail | signed webhook, or smtp for the outbound leg | `CARLYEMAIL_SIGNING_SECRET`, `HEYPHONY_MAIL_SECRET` | built |
| `imessage` | photon spectrum | v0 signed webhook, verified against the raw body | `PHOTON_SIGNING_SECRET` | built |
| `whatsapp` | waha | hmac webhook, sha256 or sha512, digits whitelist | `WAHA_HMAC_KEY` | built |
| `signal` | signal-cli, linked device or registered number | the linked device's own message stream | `SIGNAL_CLI_URL` | built |
| `telegram` | bot api | a secret-token header, then envelopes and button presses | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` | built |
| `slack` | events api | url verification answered first, then signed events | `SLACK_SIGNING_SECRET` | built |
| `discord` | gateway websocket, rest for replies | guild events and mentions, read only until addressed | `DISCORD_BOT_TOKEN` | built |
| `meetings` | a browser in a spawnable, plus livekit for the audio | the room: speech, chat, transcript | `ZOOM_SDK_KEY`, `ZOOM_SDK_SECRET` | built |
| `streaming` | rtmp ingest, obs for scenes | chat, where the platform's api allows reading it | `TWITCH_CLIENT_ID`, `KICK_STREAM_KEY` | built |
| `line` | line messaging api | `x-line-signature` hmac over the raw body, then one envelope per message event | `LINE_CHANNEL_SECRET`, `LINE_CHANNEL_ACCESS_TOKEN` | built |
| `viber` | viber rest bot api | a path secret and a sender whitelist, because viber signs nothing | `VIBER_AUTH_TOKEN`, `VIBER_WEBHOOK_SECRET` | built |
| `wechat` | wecom (wechat work) | sha1 over the encrypted body, then aes-256-cbc | `WECOM_TOKEN`, `WECOM_ENCODING_AES_KEY`, `WECOM_ROBOT_KEY` | built |
| `googlechat` | google chat app | a google-signed jwt, then the reply is the response | `GOOGLE_CHAT_AUDIENCE`, `GOOGLE_CHAT_ACCESS_TOKEN` | built |
| `messenger` | facebook messenger platform | `x-hub-signature-256` (or sha1) over the raw body, one envelope per page event | `MESSENGER_APP_SECRET`, `MESSENGER_VERIFY_TOKEN`, `MESSENGER_PAGE_TOKEN` | built |
| `kakaotalk` | kakaotalk bot api | a registered custom header, a 204 inside a second, then a callback reply | `KAKAO_BOT_TOKEN`, `KAKAO_WEBHOOK_SECRET` | built |

two of those are not webhooks and the difference is worth keeping straight. the meetings lane joins a room instead of waiting for a post: zoom, google meet and teams, with livekit carrying the audio and screen sharing as the second rail, because a meeting is the one place the agent has to be present rather than reachable. the rcs fallback rides beside imessage as the floor under it, and streaming is the only lane that publishes, which is why a human presses go-live rather than a schedule.

## what actually runs here

`bin/comms` is the one command, and it is deliberately a shim over `python3 -m comms.cli` so the module is the
thing you can read. the verbs, and the line each one prints about itself, are generated from the parser and
compared with this page by a test, because a list of verbs typed by hand is a list that loses one: this page
named twenty one of them and had no way to show that `exports` and `intake` were missing.

<!-- verbs:begin -->
```
audio      the mic rail per room, and which parts are free software
card       one person, every lane: the connecting card
doctor     the reason beside the rung: which gates are set, and which lane is one export from opening
exports    the export block the setup page embeds, generated from the lanes (--verbs for the command's own list)
go-live    the one lane that publishes rather than replies
inbox      what arrived, from the shared inbox, newest last
intake     what has already arrived, so a carrier's retry is an ack and not a message
join       a meeting, joined rather than listened to
limits     each carrier's ceiling, what today has spent, and any hold the carrier asked for (--lift to drop one)
mouths     every lane, and either its mouth or the reason it has none
queue      what is still owed an answer, and the decision on one message
receipts   the receipts on file and whether their messages are still stored
recognica  the contact book: owner, people, agents
replies    the outbox: replies that had to leave after an ack
reply      reply to a stored message, on the lane and target it already names
say        the request a lane would make for one message, and nothing sent unless --live
serve      the catcher: one route per lane, verifying before it parses
setup      the plan per lane, in lane order, with the gate each one needs
signal     the linked device, or a stream it already wrote
signup     the four legs an account stands on, per lane
status     every lane and the rung it sits on, open or closed
verify     a stored message becomes a lane's proof, and the lane reads verified
watch      the monitoring lanes: what they watch, and what a pass costs
```
<!-- verbs:end -->

the lane-specific verbs hang off the same command rather than spawning thirteen binaries: `join` and `audio` for
meetings, `watch` for the monitoring lanes, `go-live` for the one lane that publishes, `signal` for the linked
device, `signup` for what an account needs before it will answer. `exports` prints the block the setup page
embeds, `doctor` is the reason beside the rung, and `intake` says what has already arrived so a carrier's retry
is an ack and not a message.

the modules are the ideas: `envelope.py` is the one shape and the refusal list, `gates.py` is the three signature schemes, `registry.py` finds folders instead of reading a list, `catcher.py` is the http routes and the store, `cards.py` is this repo's front door to the contact book, `signup.py` is what a carrier wants before it will talk, and `audio.py` is the microphone story per room.

### the inbox grows, the short list does not

the inbox is the number's and it only grows, so "what arrived" is easy and "what is left" is not: the second
read sees everything the first did, and nothing in this tree ever marked a message dealt with. `comms/queue.py`
is that missing state, and it lives here rather than in the inbox because writing to the number's record to say
"seen" would be pretending to be the carrier.

a mark is one of three words, `replied`, `ignored` or `delegated`, keyed by the lane, the thread and the
carrier's own id: two carriers can number their messages the same way, and telegram numbers them per chat,
so the id alone would answer chat A's message 1 and swallow chat B's. rows written before the thread joined
the key no longer match, so anything already answered reads as owed once, which asks again rather than
swallowing. `comms queue` prints what has no mark, longest
wait first; `--summary` counts it by lane and names the lanes with messages and no decision on any of them;
`--mark <id> --lane <lane> --as <word>` takes one. marking the same way twice answers `already` and writes
nothing, while a change of mind writes a second row, so the history of what was thought and when survives.
a reply that actually left marks itself, and a dry run marks nothing.

the limit is the same one the outbox carries: a local file on one host, so two agents on two machines keep two
ledgers and the inbox they share is the only thing that agrees.

### a route is a folder, not a row

the catcher used to keep a table of routes, which meant a lane was reachable when somebody remembered to add a line
rather than when the lane landed. now a lane is a webhook when it exposes `handle(raw, headers, env)` and its folder
name is the path, so `POST /line` reaches the line lane because `line/line_lane.py` has a `handle`, and a new lane is
reachable the moment its module exists. three lanes predate that shape and are named in `catcher.LEGACY` with the
reason each is still normalised in the catcher instead of in its own folder, and `mail` is the one alias, kept because
a webhook url already registered with it should not break.

the route answers with the lane's own status. a lane that returns an envelope has it stored and reports
`{"stored": ..., "reason": ..., "lane": ...}`; a lane that returns `204` gets `204` with no body at all, because
kakaotalk reads the ack as an ack and nothing else, and the message it acknowledged is stored anyway. a path nobody
claims is a `404` that lists the routes that do exist, which is the difference between a wrong url and a silent one.

a lane with no route says why. discord holds a gateway socket, signal-cli holds a linked device, meetings joins a
room in a browser, and streaming pushes to rtmp ingest: none of those carriers has a url to post to, so a route for
them would be a route nobody calls. each carries `route_why` in its `LANE` dict, the root `GET /` hands them back
under `no_route`, and a test fails if a lane is neither routed, nor legacy, nor able to say why it is neither. the
distinction the test protects is between "the carrier never posts anywhere" and "nobody wired it".

### a body has a size, and a sender has a clock

the catcher reads the body before it routes, for the reason below, and it used to read the length as a number and
trust it. three things followed from that. a chunked body, which is what a carrier sends when it streams, has no
`Content-Length`, so it was read as zero and stored as an empty object that had been acknowledged. a length that
was not a number raised where nobody could answer. and one client that connected and then said nothing held the
single thread the server runs on, so all thirteen lanes waited behind it.

so `read_body` is its own function with its own refusals: a chunked body is walked chunk by chunk up to the limit,
a `Content-Length` over the limit is a `413` before a byte is parsed, a length that is not a number is a `400`
rather than a stack trace, and the connection carries a read timeout so a silent client is dropped instead of
holding the door. the limit is `HEYPHONY_MAX_BODY`, one mebibyte unless you say otherwise, and the clock is
`HEYPHONY_BODY_TIMEOUT`, fifteen seconds. a body that is refused is closed rather than drained on purpose: reading
the rest of something we just said no to is the denial of service we are refusing.

turnkey is where this is going, and the honest place to measure from is what already runs: every lane on this branch is **built**, and the word is doing exact work: the gate and the payload shape are in this tree, and so is the catcher route wherever the carrier posts to a url, which is eleven of the fifteen. the other four dial out instead of listening, and each names that in its `LANE` dict rather than leaving a reader to guess. what is missing is not code, it is a message from the real carrier, which is the only thing that makes a lane `verified`. `bin/comms status` reports the rung per lane, and an unset secret reads `closed` rather than either of them.

five states, defined once in `envelope.py` as `STATES` with the one-line `MEANS` beside it, so a lane cannot claim a rung that does not exist:

- **verified** one real message arrived and was stored, and the evidence is named
- **built** the gate and the intake are here, and this branch's suite drives them; no real message yet
- **designed** the gate and the payload shape were read from the carrier's own documentation, and
  nothing here exercises them yet
- **closed** the secret is unset. unset is closed, never open
- **refused** a real blocker stands, and wiring will not remove it

### one mouth, fifteen carriers

the four lanes without a mouth name why in `MOUTH_WHY` rather than leaving a reader to guess, and each
of the others builds its own request rather than being handed one.

intake was one shape already. the other direction was not: seven lanes handed back a plan, three of those
plans were a named method rather than a url, email wanted smtp, and nothing turned any of it into a request.
so replying to a stored message meant reading the lane, finding the token and building the call by hand.

`comms/mouth.py` is the missing half. it asks the lane for its own plan, because the lane is where the
carrier's rules live, and normalises what comes back into one of four transports: an http request, a
provider rest call, an smtp message, or a refusal naming why that lane has no mouth. `bin/comms mouths`
prints the inventory, `bin/comms say --lane line --to U1 --text hi` prints the request a lane would make,
and `bin/comms reply --id <envelope> --text hi` reads the lane and the target off the message itself, so
replying to a telegram thread and a line user is the same command. nothing posts until `--live`, because
sending is an external act and a plan is not.

an image rides the same command: `--image` and `--alt`, and a lane that can carry one says so in its own
plan signature, which is where `mouths` reads it. so `say --lane kakaotalk --image https://... ` builds a
simpleImage bubble, and the same call to telegram refuses rather than sending the text alone, because a
picture that quietly did not go reads as sent.

four lanes have no mouth of their own, and the difference is worth keeping: imessage's send endpoint
is not written down in this tree, so the mouth refuses to invent a url; signal's mouth is the same
signal-cli on the same device; meetings and streaming have no message to post, one being a call and the
other a broadcast a human starts.

### how a lane leaves built

a lane cannot write `verified` into its own `LANE` dict. `state_for` raises if it tries, because a rung a
lane can assert is a rung it can assert without a message. the rung is earned by a receipt, and a receipt
is a pointer at a stored message:

```
bin/comms verify --lane whatsapp --envelope wa-1 --evidence "~/proof/wa-2026-11-30.png"
```

`verify` refuses a lane that does not exist, an id that is not in the inbox, a message that belongs to a
different lane, and an evidence field that is empty, because "somewhere" is not where a human can look. it
is idempotent: recording the same message twice keeps the first receipt rather than rewriting the proof.

the receipt lives in `~/.local/share/telephony/receipts/<lane>.json` (or `HEYPHONY_RECEIPTS`), and `status`
re-reads the message behind it every time. delete the message, or change it, and the lane drops back to
`built`, which is the behaviour you want from evidence: it is a fact about the inbox rather than a note
about the past. `bin/comms receipts` lists what is on file and whether each message is still there.

every row here sits at `built`, and that is the honest word: the shape and the gate are in this tree and the suite drives them, and nothing in this list has received a message from its carrier yet. the moment one arrives and is stored, `bin/comms verify` records the receipt and that lane moves to `verified`, with the evidence named in the same json `status` already prints.

## the dependency runs one way

`omni` imports the number. the number imports nothing from `omni`, and a test on `main` enforces that, so the number stays packageable on a machine that has never heard of this branch.

that direction is not a style choice. the number is the thing that must work when everything else is a dashboard with no lanes behind it, and a telephony lane that quietly grew a dependency on an umbrella would be a telephony lane you could no longer install on its own.

the dependency shows up as exactly one call, in `comms/number.py`: the inbox a message is stored in belongs to the number. the import is lazy, because a lane's gate and signature are this branch's own business and only storing a message needs the other half to be there. it resolves two ways, in the order a reader would try them: `heyphony.src` when the package tree is on the path, and `src` when this branch is sitting inside a heyphony checkout. when neither is there the error says so at the moment a message arrives, naming both routes, instead of failing at import time when nothing has been asked for yet.

## one envelope, so an agent reads one shape

every lane normalises to the same entry: an id, a channel, a direction, a sender, a recipient, a subject, a body, its media, a timestamp, a thread, a reply-to and the raw payload. the agent should not have to know that a whatsapp message arrived as an hmac signed json body and an imessage arrived over v0. it reads one shape, and the shape is the same one `heyphony open` already emits for texts and voicemail.

the envelope is also where the refusals live. a payload that cannot be normalised is stored with its raw bytes and a reason, never dropped, because "the webhook fired and we could not read it" is a fact worth keeping. and the refusals themselves are a fixed list rather than a judgement made per lane: a voip did is not a verification channel, texts do not arrive over sip, a group is never whitelisted, a monitoring lane does not get a mouth, and no official api means no lane rather than a scraper in borrowed cookies.

a message is not always one message: telegram sends an album as several updates sharing `media_group_id`, line holds five message objects per request, google chat carries an attachment array, meta takes one attachment per send, and the wecom robot takes base64 bytes rather than a url. the mouth asks each lane for its own `media_plan`, so a picture that cannot go is refused by the lane that knows why.

### a photo with no caption is still a message

the envelope held text and nothing else, and fifteen carriers made that a lie in three different ways: a
screenshot of a broken invoice arrived as an empty body on telegram, as the literal string `[image]` on line
and viber, and on slack it was refused outright as "a message with no text: an upload", which is the worst of
the three because nothing was stored at all.

so a body can now carry `media`: a list of parts, each naming what a person would call it (`photo`, `video`,
`voice`, `audio`, `file`, `sticker`), where it can be read (a url that opens, or an id plus the token that
fetches it), and what reading it costs. a part that cannot be read says which token it needs rather than
inventing a url. the caption stays the body, because the caption is what the person typed.

what never goes in a part is the bytes. the inbox is a jsonl read on every post, and a five megabyte photo
would be seven megabytes of base64 nobody opens, so the part names where the file lives and the reading is a
separate act.

`media.describe` is what the short list shows where a body would be, so a caption-less album reads as
"3 photos" rather than a blank row, and `intake` includes the parts in its dedupe key: two photos sent as one
album share a timestamp and have no caption, so without them the second is dropped as a retry of the first.

a lane that has not read its carrier's media shape says so in its `LANE` dict, and the suite fails a lane with
no `media` key at all. eleven lanes are wired today (telegram, slack, line, viber, wechat, email, whatsapp,
discord, signal, googlechat and messenger, whose attachments are files or urls their own carrier hosts); kakaotalk carries no
attachment inbound at all, because its dispatch has none and an image bubble only outbound; imessage, meetings
and streaming name what they have not read rather than storing an empty body and calling it a message. the
count in that sentence is checked against the `LANE` dicts, so it cannot drift again without the suite saying
so.

discord is the one that needed a shaper before it needed media: the lane had a watch plan and a reply plan and
nothing between them, so a dispatch never became a message at all. `normalize` reads a `message_create` into the
envelope, which also settles what "read only until addressed" means in code: a guild channel is a room, so a
message there counts only when `mentions` carries the bot's own id, while a dm has no room around it and needs no
mention. the bot's id comes from the ready payload or `DISCORD_BOT_USER_ID`, and without it a guild message is
refused rather than guessed at, because a name-drop is not a mention. an attachment is a signed cdn url that
opens while its signature holds, with the content type and size beside it, and a sticker carries no url in the
payload, so the part keeps its id and names the cdn path its format type would serve.

kakaotalk is the one where "unread" was the wrong word. its dispatch carries `content` and a `callbackToken`
and no attachment at all, so a photo cannot arrive and nothing is being dropped: the lane said it had not read
an attachment object that does not exist, which reads as "photos work, just not here". the other half is real,
though, and now built: the callback accepts eight bubbles, one of which is `simpleImage`, so an image goes out
as `{"imageUrl": ...}` and kakao fetches it itself. that fetch is the catch worth stating: the url has to be
reachable from kakao's network and alive at send time, so `localhost`, a private address, a `data:` uri and a
signed link that dies first are all refused before anything is sent rather than after a bubble arrives empty.

signal is the lane where the carrier has already done the download. there is no url to fetch, because
signal-cli writes the file into its own data dir under `attachments/<id>`, so the part carries the id, the name
and a line saying a reader opens it on the machine that linked the device. two compromises are named in the
`LANE` dict rather than hidden: a view-once photo is stored anyway, because the file is already on disk, and a
disappearing message is kept past its expiry, because the copy is ours. a sticker carries a pack and stays
unread.

whatsapp is the one worth a sentence, because waha's own docs describe two honest states: it hands a url when it
downloaded the file, and a mimetype with a null url when `MEDIA_DOWNLOAD` is off. the second is not a failure to
report as one, so the part keeps the message id and says what would fetch it, and a voice note is read from the
mime rather than a filename whatsapp does not send.

### a card is a message about somebody else

a person's number belongs in a card, not in a paragraph, and until now there was no card: the mouth could send a
text, a picture, a file, a voice note and a reaction, and a contact was something you typed out and hoped nobody
needed to tap.

`mouth.share_contact(lane, to, contact)` builds one vCard 3.0 and wraps it in the request the carrier wants. Only
WhatsApp is wired, for the reason every refusal in this module gives: `POST /api/sendContactVcard` is the endpoint
whose shape was read off WAHA's own `chatting.dto.ts`, and the rest of the lanes have no contact API this tree has
opened. Photon's `SendContact` would be the second route and is deliberately not wired, because it is a different
transport and this module builds one request at a time.

the card carries `FN`, an optional `ORG`, one `TEL` per number and one `EMAIL` per address. a tel line is
`TEL;type=CELL;type=VOICE;waid=<digits>:<number as typed>`, which is WAHA's own example and not decoration: the
`waid` is what gives the recipient a *message* button instead of only a call button. lines are joined with CRLF
because that is what the format says and what every client parses.

two things are refused rather than cleaned up. a **name with a line break**, because a newline ends the property
and can forge a second card inside the first one, and no legitimate name arrives with one. a **card with no number
and no address**, because that is a name nobody can reach. a comma or a semicolon inside a name is escaped rather
than dropped, with the backslash escaped first so the comma does not get its backslash doubled.

beside it, `mouth.share_location(lane, to, latitude, longitude, title)` sends a pin: `POST /api/sendLocation`
with the two numbers and a title, and the title is refused-if-missing because WAHA's own dto marks it required.
zero is a coordinate, not a missing value, and there is a test for null island for exactly that reason. nothing
here reads a device's position: a pin sent from this module is a place somebody typed, which is the difference
between "here is the shop" and "here is the phone".

what the card is not: this line's number. `share_contact` says so in its `means`, because the number inside the
card is the other person's, and what the recipient saves is their own copy of that person.

the same change taught the envelope two more kinds. `media.KINDS` gains `contact` and `location`, `KEYS` gains
`lat`, `lon`, `thumb` and `vcard`, and a location part is refused unless it carries both coordinates. a contact can
arrive inline as a vCard string rather than behind a url, because that is how Photon hands one back. a thumbnail
rides on any part, because the full picture may sit behind a token the agent does not have, and a small version
somebody else already made is worth keeping.

## the card, so nobody pastes a chat again

the reason this branch exists for a human and not only for a process: the same person writes on five carriers under five handles, and an agent that treats those as five strangers is an agent you have to brief five times.

this is the one memory the branch promises, and it is not a shared inbox with a hundred unread in it: it is the same person, recognised across lanes, readable in one order.

a card is one person, every lane they use, and a note. `bin/comms card` links a handle to a card, refuses to link a handle that already belongs to somebody else rather than silently merging two people, and `--digest` prints the last exchange across every lane in one order, which is the paste a human does by hand before they ask "what did sam want". an unknown sender is stored, not stitched: a stranger becomes a card when a human says so.

the list of channels is the tree's list plus the number's rails, so a lane is linkable the day its folder lands and a typo is refused rather than linked and ignored. it used to be nine names typed once, and the cost was silent: a handle on line or viber linked fine and then never appeared in a digest, because the digest asked a list that had never heard of the lane.

the contact book underneath it is `comms/recognica/`, and it keeps three shelves rather than one list, because an owner, a person and another agent are not the same kind of entry: see [comms/recognica/readme.md](comms/recognica/readme.md), with the shelves at `comms/recognica/humans/owner/`, `comms/recognica/humans/people/` and `comms/recognica/agents/`.

### the same person, whichever app they pick up

a card is only as good as the seam that reads a handle, and that seam is where people actually arrive: a whatsapp id is a telephone number with a domain glued on (`15551234567@c.us`, `@s.whatsapp.net`), the same number turns up as `00` instead of `+`, a share sheet hands over `tel:` and `mailto:`, a telegram handle keeps its `@`, an address picks up a trailing dot from a bad paste, and a signal contact is sometimes a uuid, sometimes a number and sometimes a username. `canonical()` knows those shapes, so one number is one person on sms, phone, whatsapp, imessage and signal.

three things it will not do, because each one invents a person: it does not read a `@lid`, a group, a broadcast list or a channel as a number (they are kept whole, and a room is not somebody), it does not pick a card when two cards claim one handle (it names both and links nothing), and it does not let a rename move a card to a new file, because the id is what every stored message points at while the name is only a label. two people called sam are `sam` and `sam-2`.

### the card is the person, not a list of channels

a card holds what a person is reachable at, and the three shapes behave differently, so `person()` groups them instead of printing channel names: numbers (one row per number, however many rails it is stored on), addresses (one row per address), and exact handles (by app). the rails a number is *stored* on sit apart from the rails it *could reach*, because whatsapp, imessage and signal verify by number, so a number is reachable there as a capability and never as an account anybody has seen.

that distinction is the difference between a card and a guess. `on: [phone, whatsapp]` means somebody typed both, and `could_reach: [sms, imessage, signal]` means those rails would take that number if the person uses them. a card that said "whatsapp: yes" about a number nobody has written from would be inventing a presence.

two smaller rules keep it exact. a handle is stored the way the platform spells it, because folding case is a claim about the platform and `U024BE7LH` on slack, `U1234` on line and a telegram username are all exact: lowercasing one is how a card stops matching the thing it was linked to, and two spellings of one name are two handles. discord is the exception the other way round, since its username can be changed by its owner and a stored one would point at nobody after a rename, so that lane takes the numeric account id and refuses a username by name (`handle-not-a-key`). `attach()` links a batch of handles or none of them, since a card that took the email and refused the number looks complete and quietly opens a second stranger at the next text.

`person(cards, id, events=...)` also carries the context over: the note, plus the last exchange across every surface in one order, which is what a different surface needs before it says anything. picking the thread up in a new app should not restart the conversation.

### a slack id is half a key

slack hands the same `U024BE7LH` to two different people in two different workspaces, so the workspace is part of the key and a card stores `T01AB/U024BE7LH`. `link` and `attach` refuse a bare user id by name (`handle-not-a-key`), because storing one means storing a key that will match a stranger the day the agent joins a second workspace. a bare id still resolves when exactly one card holds it, which is what an inbound event needs before it has been read for its team, and it is `ambiguous-card` the moment two workspaces hold it.

### one person, one bucket per subject

the same human is a group chat about project one, a dm about something else, and two email threads that never meet, and mixing them is how an agent answers the wrong question confidently. a card holds `projects`, each with a name, its own note, and the threads that belong to it. `bind` puts a thread in a bucket, `project_of` finds an event's bucket by its own project field first and its thread second, and `person(..., project=...)` returns the context for that subject alone. a thread in two buckets is refused, since that is the same bleed the buckets exist to stop, and an unbound thread is `unsorted` rather than guessed.

### a group is a room the human adopted

whatsapp refused every group, on the rule that a room is not somebody asking. that was right about strangers and wrong about the case people have: a group the human already runs with the agent. so a group is admitted by being named in `HEYPHONY_WHATSAPP_GROUPS`, and the member speaking inside it still has to pass the digits whitelist, because a known room does not make every member known. broadcast lists and channels stay refused. in a group envelope the sender is the participant and the thread is the room, so a card resolves the person and a reply goes back into the group.

### a code is read the way a phone reads one

a verification code is a moment with a deadline: the signup is waiting, the code expires, and an agent that files it as an ordinary message finds it four minutes late. `comms/otp.py` does what the notification shade does, and the hard part is not finding digits, it is not finding the wrong ones.

so a code has to sit inside a keyword's window, and the digits have to survive the shapes that are somebody else's number. a code shape stops at eight digits, which is why a telephone number never becomes a candidate, and inside that bound a year, a leading-zero reference and anything glued to a currency sign, a url or an address are refused. two candidates as close to the wording as each other are refused out loud rather than picked, because picking wrong here means typing a stranger's number into a login form. a bare "code" can only ever make a code `likely`; the phrases that open an account make it `certain`.

the catcher reads one at the seam, where the body is in hand and nothing is written yet, and stamps `otp` onto the stored message with a `redacted` copy for logs and digests. `relay()` refuses to carry a code into a group, a broadcast list, or to anybody but the owner: a code quoted into a group is a code given away.

### a code that is held, not just found

finding a code is half of it: the signup that asked is still waiting for somebody to type it. `open_code` holds a found code for one purpose and a few minutes and hands back a masked handle, and `use` spends it once, before it expires, on that purpose only. two signups running at once must not swap codes, and a code that works twice is a code that was copied somewhere, so a second use is refused by name rather than replayed.

### a contact page says which rooms somebody is in

a card lists `part_of`: the groups that person is in, per lane, because a room looks different everywhere (whatsapp ends `@g.us`, telegram's id is negative, signal's is a group id). `join` records membership the carrier told us about and `leave` takes it away; a room somebody merely spoke in is `seen` rather than `stated`, and the two are kept apart in `how`, because a person who left yesterday was still seen last week.

a group message names the member who spoke and nothing about the rest of the room, so `whatsapp_lane.room_members()` asks the session that holds the account (`GET /api/{session}/groups/{id}`) and `adopt_room()` writes membership only onto cards that already exist, returning the rest as `unknown`. being in a room with somebody does not make them a person, and a `@lid` is an id this tree will not turn into a number.

### a picture that arrives mid-call

the sentence this exists for is ordinary: you are on a call, the person says "this is hard to explain, I just sent you the screenshot on whatsapp", and a good answer is "got it, the invoice" without the call stopping. `comms/live.py` is that rule and nothing more. `begin()` opens a session with the person and the call state, `arrival()` decides what an incoming envelope means while the call is connected, and `acknowledge()` returns the line to say.

the person on the call outranks the queue: an arrival from them is `say-it-now` because they are the one waiting, and an arrival from anybody else is `wait`, because a call is one conversation and switching mid-sentence is how a call gets dropped. `arrival()` is pure, so it cannot hang up, hold or send, and every path returns `call: untouched` and the session it was given, which is the assertion the suite makes on each one.

and it will not pretend to have looked. "I sent you the picture" is a claim about their phone, not a fact about the inbox: the message may carry no media, or a media entry whose url this host cannot fetch. a part with no url and no id is a kind and nothing else, so `look()` answers `nothing-arrived` or `cannot-fetch` and the sentence to say changes with it. claiming to have seen a picture that never arrived is the worst outcome available here, worse than "one second, it has not come through".

## the ack cannot carry the answer

kakaotalk wants `2xx` inside one second and reads nothing after it, and its callback token dies five minutes
after the event. a reply plan that lives only in a discarded 204 body is a reply nobody sends, so the catcher
queues it in `comms/replies.py` and a sender drains it while the token is alive.

the queue is one jsonl file per lane under `HEYPHONY_REPLIES`, and `bin/comms replies` reads it, `--all` shows
the rows, `--send` drains. draining sends what is alive, drops what died while it waited and says how late it
was, and keeps anything that failed so a carrier outage is a retry rather than a lost answer. the expired rule
is the honest one: a reply arriving after its token died is not a reply.

what the catcher queues is a permission rather than a request. at ack time it holds the token, the deadline and
who the answer is for, and it does not hold the words, because nothing has written them yet. so a row carries
the target, `--send --text` hands the words over at drain time and the lane builds its own call from them, and
a row with no event time is refused rather than guessed at, since nobody knows how much of the five minutes is
left. `waiting_for` names the people the queue owes an answer to, and `--send` exits `2` while a row still
needs words, so a script notices a reply it has not written instead of reporting success for a queue that did
not empty.

a row names the message it answers as well as the person: the id, the words they sent and when. the answer is
written later by somebody who was not there when it arrived, and an answer written without the question is a
guess. `owed` lists those rows with their question, so `bin/comms replies` says "buk asked is the shop open"
rather than "one reply pending", and a row that already carries its url is a request and is owed nothing.

### one drain at a time

draining is three steps: read the rows, send them, rewrite the file with what is left. a second drain starting
between the first and the third reads the same rows and sends them again, so the person who wrote in gets the
same answer twice, which is worse than getting it late.

so each lane has a lock beside its queue, `comms/replies.py` takes it for the whole critical section, and a drain
that finds it held reports `busy` and sends nothing at all rather than waiting. the loser is not an error: the
winner is doing the work, and the exit code stays zero so a cron and a human running `--send` at the same moment
do not look like a failure.

the lock is advisory and local, which is the honest limit: `flock` holds across processes on one machine and says
nothing to a second machine writing the same folder. sharing the queue over a network filesystem would need a
different answer, and nobody is doing that today. the lock file is never unlinked, because deleting a lock file
that another process is about to open is how two locks become one.

## a retry is not a second message

every carrier here retries. slack tries three times in half an hour, telegram for an hour, whatsapp for most of a
day, and each retry carries the same message because the first answer was slow, or lost, or arrived after a
timeout the carrier had already given up on. the inbox is append-only, so a retry that lands twice is two
messages, two cards resolved, and an agent answering the same question twice in a row.

`comms/intake.py` keeps a short memory beside the inbox, keyed by the lane, the thread and the carrier's own id,
because telegram numbers messages per chat and an id alone would make two chats' first messages one message.
where a carrier gives no id, the key is a hash of lane, thread, sender, time and body, and the honest limit is
that two genuinely identical messages in the same second are one message.

the memory is bounded at a day and five thousand keys, because a carrier retries for hours and not for weeks:
the same words the next morning are a new message rather than silence. a duplicate is answered `stored: false`
with `reason: duplicate` and the time it first landed, and the ack stays `2xx`, because the carrier has done its
job either way and a 4xx would only make it try harder. the mark is written after the append, under the same
lock: a crash between them costs one duplicate on the next retry, and the other order costs a message nobody
ever sees.

`bin/comms intake` prints the window, the count and the oldest key, for the operator asking why something did or
did not land twice. the limit is the outbox's: one host, one file, `flock` across processes and nothing across
machines.

## a mouth has a ceiling

every carrier here publishes a rate and enforces it by answering `429` until the window clears, or by
suspending the bot outright. that did not matter while the mouth only planned requests, and it matters the
first time something loops: a retry storm of our own making is the same spam to kakao as somebody else's.

so `comms/limits.py` sits in front of `deliver`. each lane keeps two ceilings, a burst over seconds and a
daily count that resets at `00:00` utc, both written beside the replies queue and updated under a lock so two
senders cannot read the same number and both pass. a refusal names the ceiling it hit and how long the wait
is, rather than letting the carrier answer for us.

the numbers are the carriers' published ones, and every row says whether this tree read them: kakao is 200 a
second and 1000 a day, telegram 30 a second overall, discord five message creates per five seconds per
channel, slack about one a second per channel. whatsapp, line, viber, wechat and email have no per-message
ceiling this tree has read, so they get no cap and say so, because inventing a number would refuse a send the
carrier would have accepted.

every lane has a row, including the four that dial out instead of listening, and the row says why it holds no
number rather than leaving the reader to infer it. a name that is not a lane is refused and the real names are
listed: a typo used to print an empty table and exit zero, which read exactly like a lane nobody had capped,
and `deliver` used to hand a mistyped lane straight to the carrier. `limits --lane`, `--reset` and `--lift` now
answer `2` for a name that is not a lane and `0` for a lane whose honest answer is "no ceiling".

a request that never left gives its slot back: `deliver` refunds when the call fails to connect, so an outage
does not eat the day's allowance, and a refund never goes below zero to hand out free quota. `bin/comms limits`
prints every ceiling with what today has spent, `--lane` narrows it and `--reset <lane>` clears one. the limit
is the outbox's: one host, one file, `flock` across processes and nothing across machines.

### a ceiling we did not read

the published numbers are only half of it. a carrier can answer `429` for something this tree never read: a
per-chat window, an account in review, a limit that changed last month. so the carrier's own answer is kept
too, as a cooldown with the wait it named, and every send asks the cooldown before it asks the counters. a
number the carrier gave us outranks a number we guessed.

`deliver` reads `Retry-After` as seconds or as an http date, and `X-RateLimit-Reset` as an epoch or a delta,
because carriers disagree and guessing wrong either hammers or sleeps for a decade. a `429` with no number at
all still means stop: the lane is held for sixty seconds, and the refusal says the number is ours rather than
the carrier's, which is the difference between a fact and a guess. a header cannot hold a lane for more than a
day, and a value that looks like a millisecond epoch is read as no number at all.

a refused message gives its slot back, because it was never delivered. a `403` sets no cooldown on purpose: a
bad token is a configuration error, and a hold would hide it behind a plausible wait. `bin/comms limits` shows
what is held and until when, and `--lift <lane>` drops a hold while keeping the counters, for the case where
the operator fixed the thing the carrier objected to.

## the two rules every lane inherits

### unset means closed

no lane opens because a secret is absent. an empty environment closes the route rather than opening it, which is the opposite of the convenient default and the reason a misconfigured deployment leaks nothing.

### a room is not somebody asking

groups are never whitelisted and a channel message is never treated as a question addressed to the agent. a monitoring lane with a mouth is a spam bot, and most of the lanes here answer only people who wrote to the agent directly.

## how a lane gets added

a folder, a readme, and a `LANE` dict in `<name>_lane.py` carrying the facts the table shows: the carrier, the intake shape, the relay, the gate, and the state. the registry discovers folders rather than reading a list, so a lane that is missing from the page is a test failure rather than a silent omission.

## what is docked for later, and what that leaves

two lanes are built and still docked, which is not a contradiction: a lane here is the door, the envelope and
the reply, and both of those have all three. what waits is the message surface itself, because discord and
slack are chat rather than a phone or a call, and the owner put them after the five surfaces that carry a
number's conversations. `comms/registry.docked()` holds the list so this page cannot drift from the code.

### discord is four shapes and this tree has two of them

a server channel is a room, and a message there is somebody asking only when it names the bot, which the lane
does and the suite drives. a direct message has no room around it, so it needs no mention, and that is the
second shape. the other two are docked: a group direct message is a room of three or more that arrives
with no guild id, so today it is read as a direct message and answered without being asked; and a thread
inside a channel is the room within the room, which the lane flattens into its parent. the socket itself is docked
too, in the sense that the watch is a plan and no gateway has been dialled, and so is joining a server, since
a bot is invited rather than added.

### slack answers a channel today, which is the thing to fix before it is used

url verification is answered before anything is parsed, which is the part slack will not save a url without.
what is docked is the room rule: a channel message arrives as the same `message` event a direct message does,
so today the lane would answer a channel as if it had been asked, and there is no
a direct message kept apart from a channel. a group direct message is a room like any other, and
which events the app subscribes to is a dashboard setting this tree cannot read. none of that is a phone call, which is why it waits rather than
being half-built now.

## what this branch is not

**not a second telephony stack.** everything about the number stays on `main`, including the sip config, the registration and the send rail. if a carrier here needs the number, it borrows it, and texts are caught by the number rather than by this catcher.

**not a bridge that invents rails.** where a carrier has no api worth using, the page says so and the lane closes. there is one deliberate exception in the shape: a linked device needs no number at all, and that is written down rather than discovered later.

**not verified.** fifteen lanes, all built, and no message has arrived on any of them. `built` means the gate, the intake and the reply are here and the suite drives a signed request through them; `verified` means one real message crossed the lane in both directions, which needs a carrier account and a secret only the owner can issue. so the next honest step is one lane end to end rather than fifteen half-wired ones. [docs/setup.md](docs/setup.md) carries the steps that used to be implied, and it stops before spending money because no payment rail is wired here on purpose.
