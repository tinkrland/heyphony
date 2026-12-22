# messenger

the facebook page webhook, and the graph send api behind it. this lane was written from meta's own sample
code rather than from a docs page, because the docs pages did not render for this tree, and the difference
matters: a shape copied from a search snippet is a guess with a citation.

## the handshake

meta will not deliver anything until the url answers a `GET` with `hub.mode=subscribe`, a `hub.verify_token`
that matches `MESSENGER_VERIFY_TOKEN`, and echoes `hub.challenge` back as plaintext. the sample answers
`403` for a token that does not match and `400` for a missing parameter, and that is what this lane does,
because a page that silently fails verification looks identical to a page nobody wrote to.

## what arrives

a post is `{object: "page", entry: [{messaging: [...]}]}`. each event carries `sender.id`, which is a
page-scoped psid and not a person's id anywhere else, `recipient.id` as the page, a `timestamp`, and a
`message` with `mid`, `text` and `attachments`. two flags are load-bearing: `is_echo` is the page's own
message coming back, and answering it is talking to yourself; and an attachment's url is hosted by meta
and expires, so the envelope names it and nothing pretends to hold it.

## the signature

the sample signs with `x-hub-signature`, sha1 over the raw body. meta later added
`x-hub-signature-256`, so both are accepted and sha256 wins when both arrive: a migrated page should not
be trusted on the weaker header alone. comparison is constant time, because a signature check that leaks
by timing is a signature check that can be guessed.

## the outbound leg

`reply_plan` posts to `graph.facebook.com/v21.0/me/messages` as the page, with `messaging_type: RESPONSE`
and the psid it was given. that is the standard 24 hour window: outside it meta refuses the message, and
the honest answer there is a message tag the page is entitled to, not a retry.

## what is not here

meta batches. one post can carry several page events and this catcher stores one envelope per post, so the
first is stored and the rest are counted and named in the reply as `also`. draining a batch properly needs
a queue between the webhook and the store, which is the next honest step rather than something this lane
should pretend to do.

## media and quotes

the send api takes one attachment per message, so three pictures are three sends and the plan refuses rather than sending the first and reporting a success that covered a third of what was asked. a quote is `reply_to.mid`, the id the inbound message carried. the shapes here come from meta's sample code; `reply_to` is the one field those samples do not use, so a real send is what confirms it.
