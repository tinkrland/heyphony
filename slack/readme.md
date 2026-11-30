# slack

the events api, which is the cleanest of the chat lanes: slack signs every delivery
with the same `v0` scheme imessage uses, so the gate is already written.

wired: intake (`x-slack-signature` over `v0:timestamp:body`, five minute
freshness), a url verification challenge answer, replies through
`chat.postMessage` with a bot token, and an event callback that becomes one
envelope on the catcher's `/slack` route.

## what is a message and what is only traffic

slack sends everything to one url, so the lane decides. an `event_callback` whose
event is `message` with no subtype becomes an envelope: the sender is `event.user`,
the room is `event.channel`, the thread is the channel and `reply_to` is `thread_ts`,
and the id is `slack-<event_id>`. everything else is acknowledged and stored as
nothing, with the reason kept in the response rather than thrown away:

- a bot's own message (`bot_id` set). answering one is how a loop starts.
- an edited message, a join, a leave, a channel rename: subtypes are intake too, just
  not messages.
- a message with no text, which is an upload, a reaction or a join.
- anything that is not an `event_callback`, such as the `url_verification` probe,
  which is answered with its challenge before any of this runs.

the ack is always `200`, because slack retries anything else, and a retry storm is a
worse outcome than a message that was read and deliberately dropped.

not wired: the app install flow. creating the app and granting scopes is a human
act in a browser, once.

gate: `SLACK_SIGNING_SECRET` in, `SLACK_BOT_TOKEN` out.
