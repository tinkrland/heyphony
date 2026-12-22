# setup

two commands, two scopes. `bin/heyphony` gives an agent a number, and it lives on `main`. `bin/comms` tells it which other lanes exist and what each one costs to open, and that is this branch. everything under **telephony first** below is main's, kept here because a lane that borrows the number has to know how the number was set up.

```
git checkout omni
python3 tests/selftest.py       # the whole suite, stdlib only, no network
bin/heyphony --setup            # telephony: the number, the client, the proof
bin/comms --setup               # every lane, its gate, its honest state
```

the number is not in this tree, so the lanes work without it and the store does not. point the path at a heyphony checkout when a message has to land, and the shim extends the path rather than replacing it:

```
PYTHONPATH=/path/to/heyphony bin/comms inbox
```

## telephony first

a number is the lane that unlocks the others: signal needs one to register, and a meetings lane is more useful when people can also call.

`bin/heyphony --setup` prints the plan. `bin/heyphony setup select sip` walks it as menus (provider, then whether the did already exists, then the number), and the same three questions have flags so a process can answer them without a terminal: `--provider voipms|flowroute`, `--did +1...` or `--new`, `--json`. with no terminal and no flags it prints the next question instead of blocking. in short: pick from ten providers (`--provider voip.ms|flowroute|anveo|signalwire|questblue|bulkvs|jmp.chat|voyced|voxacall|bitcall`), seven of which can receive a text and three of which are voice only, then buy a did (from six cents at bulkvs to about five dollars at jmp.chat), and

```
export HEYPHONY_SIP_DID=+1...
bin/heyphony connect sip --voipms --did +1... --username ... --password ...
bin/heyphony serve --port 8099 --token ...     # provider sms webhook
bin/heyphony hooks <provider>              # what to paste, and the api call that arms it
bin/heyphony setup provision --provider anveo --areas --country-id US   # stock and prices, free
bin/heyphony setup provision --provider anveo --area-code 212            # the order call, prepared and unrun
bin/heyphony hooks bulkvs --apply          # arms it when the credentials are in the environment
```

ordering a number is the one step the cli will not take for you. area stock and prices are free to ask for, an order bills the account, and no payment rail is wired here on purpose: `--apply` runs the free steps and hands back the prepared `DID.ORDER` call, `--purchase` says parked rather than pretending, and `heyphony hooks anveo --apply --did <the number>` arms the texts on a number you bought yourself. area selection is first class because a number a human will be called back on is not "some number in your country": `--country-id`, `--state-id`, `--area-code` and `--area-name` all reach the provider's own lookup.

point the client at the generated rc on the host (baresip is the chosen client: json over tcp via `ctrl_tcp`), dial the provider echo test, text the number, and confirm both with `bin/heyphony calls` and `bin/heyphony inbox`.

once the number works, two things open up.

the setup plan now carries the two steps that used to be implied: **catching** (where a text lands, and the command that arms it) and **voicemail** (the carrier's fallback, or the honest sentence that this provider has none). `bin/heyphony app --port 8790` opens the launcher: three tabs for caught messages, voicemail and calls, one thread per person, and carrier emails parsed into messages with their audio attached. replies are drafted in the thread and never sent, because a half wired outbound path is worse than a draft that says what it needs.

read what arrived: `bin/heyphony open messages` (numbered rows, `--show 3`, `--mark-read 3`, `--unread`), `bin/heyphony open calls --missed`, `bin/heyphony open voicemail`. json only, no dashboard, and the read marks are ours because a webhook never tells you whether anyone looked.

and the rail signal needs: `bin/heyphony get signal` for the flow (the android spawnable signs up, the sms code arrives in the inbox above, the desktop then links to the phone as a secondary device), with the qr scan left to you.

## then whichever lanes you actually want

each folder's readme carries its own gate and its own proof. the block below is generated from the
`LANE` dicts by `bin/comms exports`, and a test fails if this page and the tree disagree, which is how
this list came to be missing five lanes:

<!-- exports:begin -->
```
export DISCORD_BOT_TOKEN=...          # discord     /discord
export CARLYEMAIL_SIGNING_SECRET=...  # email       /email
export HEYPHONY_MAIL_SECRET=...       # email       /email
export GOOGLE_CHAT_AUDIENCE=...       # googlechat  /googlechat
export GOOGLE_CHAT_ACCESS_TOKEN=...   # googlechat  /googlechat
export PHOTON_SIGNING_SECRET=...      # imessage    /imessage
export KAKAO_BOT_TOKEN=...            # kakaotalk   /kakaotalk
export KAKAO_WEBHOOK_SECRET=...       # kakaotalk   /kakaotalk
export LINE_CHANNEL_SECRET=...        # line        /line
export LINE_CHANNEL_ACCESS_TOKEN=...  # line        /line
export ZOOM_SDK_KEY=...               # meetings    /meetings
export ZOOM_SDK_SECRET=...            # meetings    /meetings
export MESSENGER_APP_SECRET=...       # messenger   /messenger
export MESSENGER_VERIFY_TOKEN=...     # messenger   /messenger
export MESSENGER_PAGE_TOKEN=...       # messenger   /messenger
export SIGNAL_CLI_URL=...             # signal      /signal
export SLACK_SIGNING_SECRET=...       # slack       /slack
export TWITCH_CLIENT_ID=...           # streaming   /streaming
export KICK_STREAM_KEY=...            # streaming   /streaming
export TELEGRAM_BOT_TOKEN=...         # telegram    /telegram
export TELEGRAM_WEBHOOK_SECRET=...    # telegram    /telegram
export VIBER_AUTH_TOKEN=...           # viber       /viber
export VIBER_WEBHOOK_SECRET=...       # viber       /viber
export WECOM_TOKEN=...                # wechat      /wechat
export WECOM_ENCODING_AES_KEY=...     # wechat      /wechat
export WECOM_ROBOT_KEY=...            # wechat      /wechat
export WAHA_HMAC_KEY=...              # whatsapp    /whatsapp
```
<!-- exports:end -->

setting two of wechat's three variables reads `closed` from `status`, exactly like a lane nobody has touched,
so the command that tells the two apart is `bin/comms doctor`. it accounts for the gate variable by variable,
names what each lane is still missing, points at the lane nearest to opening, and exits non-zero when a gate is
half set, because that is a misconfiguration rather than a state.

`bin/comms serve --port 8098` catches the webhook lanes and stores every message as one envelope in the shared inbox, and `bin/comms queue` answers the question the inbox cannot: what arrived and has no mark yet, longest wait first, with `--summary` for counts per lane and `--mark <id> --lane <lane> --as replied|ignored|delegated` to take a decision. `bin/comms join --platform zoom --meeting N`, `bin/comms signal --path link-device`, `bin/comms go-live --platform twitch` return the plan for their lane instead of performing it, which is the point: an agent reads the plan, a person keeps the last press.

## the rules, which are not optional

- unset credentials close a lane. nothing is open by default.
- a config file is not proof. a lane becomes real when one real message carries through it.
- a group is never whitelisted, and a monitoring lane never answers.
- the sip secret lives on the host, never in a burnable guest.
- a did is voip: refused for otp, refused for bulk outbound.
- it renders, never publishes, except streaming where a human presses go live.
