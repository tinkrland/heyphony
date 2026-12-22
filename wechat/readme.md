# wechat

the enterprise product, because the personal app has no api at all.

## why this is wecom and not wechat

personal wechat exposes no api to anybody. every "wechat bot" in the wild is a scraper holding borrowed cookies,
and this branch refuses that in the envelope's own refusal list rather than leaving it to taste. wecom, wechat
work, is a different product: a documented callback, a documented robot webhook, and a company as the account
holder. so the lane is named `wechat` because that is the carrier family, and the first line of every
conversation about it is that this is the work product.

## the callback, which is the reason this file has crypto in it

a wecom callback is an envelope of one encrypted field. three details from the carrier's own callback page, read
on 2026-11-30, and each one is a way to get it wrong:

the signature is sha1 over the token, the timestamp, the nonce and the ciphertext, sorted as strings and
concatenated with nothing between them. the body is aes-256-cbc over base64 of sixteen random bytes, a four byte
big endian length, the message, and the receive id. the key is the forty three character encodingaeskey with an
equals sign appended, and the iv is the first sixteen bytes of that key.

so `decrypt` strips padding, then the random block, then reads the length and takes exactly that many bytes, and
`encrypt` runs the same transform backwards so the suite can prove the round trip against a body it made itself
rather than against a fixture somebody pasted.

## the url verification is a different kind of fast

before wecom will save a callback url it sends a GET with `echostr`, and the answer has to be the decrypted
plaintext within one second, with no quotes, no byte order mark and no newline. that is a response a framework
will happily mangle, which is why `verify_url` returns the plaintext as a field instead of leaving it to a
template.

## the way back is a robot, and a robot answers a room

outbound is the group robot webhook: one url with the key in it, one json body, no token exchange to keep alive.
the honest limit is in the shape: a robot posts into a room, so this lane's replies are visible to everybody in
that room rather than to one person. wecom also has application messages addressed to a user, which need an
access token and an agent id, and that is the next rung rather than this one.

## what it costs to set up

a wecom organisation, which means a business entity, and a robot key from a group. this is the heaviest of the
four to stand up and it is the only one that requires paperwork.

## what is not proven

no real callback has arrived. the suite drives a signature it computed, a tampered signature, an encrypted body it
encrypted itself, and a message that is not text. the rung is `built`, and the encryption is the part a person
can check without a carrier.

## what the group robot will not take

read from tencent's own robot page: an image message is base64 with the md5 of the bytes before encoding, 2M before encoding, jpg or png, one per message. there is no video, no file, no second attachment and no reply or quote parameter, so a picture asked for here is refused with that reason rather than sent as something that looks like it honoured the request.
