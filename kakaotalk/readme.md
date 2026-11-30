# kakaotalk

an ack inside one second, and a reply carrying a token with five minutes on it.

## this lane was refused first, and that was wrong

the first pass refused kakaotalk on three grounds: a personal account has no api, the business products are
broadcasts, and the chatbot builder documentation would not render from this host. the first two still hold.
the third was a fact about my tooling rather than about kakao, and once the pages rendered they described a
real bot api: a webhook, a custom header, and a callback endpoint that takes a skill response.

so the lane is built, and the honest version of the old refusal is narrower: a personal kakaotalk account has
no api, and the bot api is a partnership product you apply for.

## the ack is not the reply

kakao posts a dispatch to the webhook and wants `2xx` within one second, with no body. the reply is a second
call, to `POST /v1/bot/callback`, and it cannot happen inside that second. so `handle` answers 204 and hands
the caller a reply plan; nothing slow is allowed before the ack, which is the same rule as every webhook here
except that kakao states the deadline and means it.

## the token is the whole permission

the event carries `callbackToken`, and it dies five minutes after the event. the catcher queues that plan
in `comms/replies.py` rather than losing it with the 204 body, and `bin/comms replies --send` drains it. `reply_plan` refuses a token that
is older than that rather than sending a message kakao will reject, and the refusal names how late it is.

## what proves a request came from kakao

nothing cryptographic. you register a custom header name and value in the bot settings, kakao sends it, and
that shared secret is the entire proof. `X-Kakao-Webhook-Secret` is compared in constant time and a mismatch is
a 401. the same shape as viber, and worth saying twice: a door is not a signature.

## what is refused

- a personal account. there is no api for one, and a scraper wearing borrowed cookies is refused by the
  umbrella's own rule rather than by this folder.
- customer support, question and answer, and promotion bots. kakao says those are not eligible for the bot api
  and points them at the chatbot builder instead, which is a different product with a different shape.
- a channel chatroom. it arrives with `isChannelChatroom` true, and a room is never whitelisted.

## the gate

`KAKAO_BOT_TOKEN` and `KAKAO_WEBHOOK_SECRET`, plus `KAKAO_ALLOWED_USERS` as a comma separated list of bot user
keys. unset is closed, as everywhere in this branch.
