# line

a signed webhook, a channel access token, and a reply token that is single use.

## what arrives

line posts a batch of events to the webhook url you register in its developers console. the signature is
`x-line-signature`, an hmac-sha256 of the exact request body keyed by the channel secret and base64 encoded. the
carrier's own page is emphatic about the order: verify the raw bytes first and parse afterwards, because
deserialising and re-encoding changes the bytes and makes a genuine webhook look tampered with.

so `verify` takes the body as it arrived and never the object. `handle` answers 401 when the signature does not
match, 403 when the sender is not on the whitelist, and 200 with one envelope when somebody asked something.

## what is refused

a group or a room is not a person. line sends group events to the same endpoint, and the umbrella's rule is that
a room is never whitelisted, so those events are refused by name rather than quietly stored.

an event that is not a message is intake too, just not this lane's yet: follow, unfollow, join, leave, postback
and unsend all arrive here, and each one is a shape somebody would have to decide about rather than a body to
store as if it were words.

## the two ways back

a message event carries a `replyToken`. using it is free and expires quickly, which is why it is the first
choice and why it cannot be the only one. `reply_plan` answers with the reply call when a token is in hand, and
with a push to `https://api.line.me/v2/bot/message/push` when it is not, because a lane that stores an event and
answers it an hour later is a lane that has to push.

## what it costs to set up

a line official account and a messaging api channel, both free, and the channel secret plus a channel access
token from the console. no business registration, no per message template, which is what makes this one of the
two lanes on this branch that a person can stand up this afternoon.

## what is not proven

no real webhook has arrived. the suite drives a good post, a tampered body, a group event and a stranger, and
the hmac is checked against the worked example line publishes, but that is a test double and not a delivery. the
rung is `built`, and the sentence above it stays empty until a real message is stored.

## media and quotes

line quotes with a token rather than an id: the message content carries `quoteToken`, and putting that token on an outbound message is what quotes it, so `reply_to` is the quote and `reply_token` is the reply window, kept apart because they expire differently. one request holds at most five message objects, so five attachments is the ceiling and six is two calls. an image is an `image` object with a preview url and a file is a `file` object, and line fetches both itself, so the urls have to stay public.
