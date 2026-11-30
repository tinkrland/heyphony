# viber

a bot api that authenticates us and does not authenticate itself, which is the one thing to know before
reading anything else here.

## the asymmetry

outbound, every call carries an `X-Viber-Auth-Token` header holding the account's application key, so viber can
tell that a request came from the bot it belongs to. inbound, a callback carries no signature: the carrier's
documentation offers no hmac, no shared header, nothing computed over the body. a lane here that claimed
"verified callbacks" would be claiming something viber does not do.

so this lane takes the two locks that are actually available. the webhook url holds a path secret, and a callback
arriving at the wrong path is refused before its body is read. the sender whitelist is the second lock, because
the first one protects the door and not the person behind it: anybody who learns the url can post a message that
looks like a subscriber, and the only defence left is that their id is not on the list.

## what arrives

`set_webhook` registers the url and the event types, and viber probes the url with a `webhook` event before it
accepts it, which this lane answers 200 to without storing anything. after that, a message callback carries
`event`, `timestamp`, `message_token`, a `sender` object and a `message` object. text is stored as text and any
other type is stored as a bracketed label rather than pretending to be words.

## what it costs to set up

an active viber account to administer the bot, and a bot. the second one has a conversation attached: since
february 2024 viber bots can only be created on commercial terms, so unlike line and telegram this lane has a
signup in front of it before any code runs.

## what is refused

a group is not a person, and viber's callbacks are one to one anyway. a non message event is intake too, just not
this lane's yet: delivered, seen, failed, subscribed, unsubscribed and conversation_started all arrive at the same
url, and each is a decision rather than a body to store.

## what is not proven

no real callback has arrived, and the suite drives a message, a stranger, a bad path secret and the availability
probe. the rung is `built`, and the honest sentence is that a door with no signature on it is still a door.
