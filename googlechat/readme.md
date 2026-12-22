# google chat

a chat app is a url google posts to, and the reply is the body of that response. this lane exists because
that shape is unusually good for an agent: the answer goes back on the connection that asked, so there is
no second call, no token to mint for the reply, and no window to miss.

## what arrives

a post is json with a `type`: `MESSAGE`, `ADDED_TO_SPACE`, `REMOVED_FROM_SPACE`. a message carries
`message.text`, `message.argumentText` when the app was mentioned, `message.sender.name` as `users/123`,
and `space.name` as `spaces/AAAA`, with `space.spaceType` saying whether that is a `DIRECT_MESSAGE` or a
`SPACE`. the shapes here are read from google's own sample, `googleworkspace/google-chat-samples`
python/basic-app, which also shows the reply being returned rather than posted.

## the door

the bearer is a google-signed jwt. the issuer is always `chat@system.gserviceaccount.com` and the audience
is either this app's url or its project number, which is what `GOOGLE_CHAT_AUDIENCE` holds. checking the
signature needs rsa, and this tree vendors nothing, so the check is handed to `google-auth` when it is
installed and the lane refuses by name when it is not. a url that cannot check its caller is not a door.

## rooms, and who may speak

a direct message is a person. a space is a room, and a room is adopted by name in
`GOOGLE_CHAT_ALLOWED_SPACES` rather than answered because somebody added the app, which is the same rule
every other lane here follows. `GOOGLE_CHAT_ALLOWED_USERS` is unset by default and therefore allows
nobody: the whitelist is the only thing standing between a public url and a stranger. a message from
another bot is dropped, since a bot is not a person asking.

## the outbound leg

`reply_plan` posts to `chat.googleapis.com/v1/spaces/{space}/messages` as the app, which needs its own
access token in `GOOGLE_CHAT_ACCESS_TOKEN`. the space must be named `spaces/...`, because a bare id is not
a space and the api answers a 404 that reads like a permissions problem.

## what is not here

attachments are named by their `downloadUri`, and opening one needs the app's token, so the envelope
carries the url and the note rather than fetching it. card presses are not claimed: the event type is
recognised and answered with an empty response, which google reads as "no answer", rather than with an
error, which it reads as a broken app.

## media and threads

an inbound message carries an `attachment` array, so several attachments arrive together with a `downloadUri` each that needs the app's own token to open. outbound is the asymmetric half: chat uploads bytes to `spaces/{space}/attachments` and then names the result by an upload token, which is two requests and this mouth carries one, so a url is refused with that reason. a drive file needs no upload, so `drive:<id>` is the attachment this lane accepts. a reply names `thread.name` and sets `messageReplyOption` to fall back to a new thread rather than fail when the thread is gone.
