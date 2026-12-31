# beta: two things that only a live call can settle

this folder is not part of the tree's claims. everything else in this repo is a plan with a test behind it, and
these two are behaviours on a call: a sound a caller hears, and a person getting the phone before the agent does.
neither can be proven by a suite, so both live here, imported by nothing, and the isolation is a test rather
than a promise. `python -m src.beta` prints both plans and places nothing.

## the voicemail voice, and why it sounded like the agent

the greeting was spoken by a worker with `openai.TTS(voice="alloy")` baked into it, and that is the voice the
livekit agent speaks in, so a caller who rang back heard one identity. that is the right default and a bad
hardcode: `voicemail.voice()` now names it, `HEYPHONY_VOICE` moves it, and `plan()` reports `voice` with a
`source` of `set` or `default`. the default stays the agent's own voice, because two voices for one number reads
as two people.

## hold: three kinds of quiet, and only one of them is a hold

a caller can hear silence for three different reasons and only one is their fault. a **tool call** is the agent
working: the line stays open, nothing is added, and the agent is expected back inside six seconds. a **hold** is
a decision the agent made out loud: it says "one moment, I am still with you", then elevator music plays, soft
canned jazz looped low enough to talk over, with a word every four seconds so the music is a floor under the
conversation rather than the only thing holding the call. elevator is the default because a caller on hold should
hear something with a tune: a beep sounds like a fault, and silence sounds like a dropped call. the track is a file now, `src/beta/audio/elevator.mp3`: the owner's own copy, re-encoded to 96k mono
because a hold is mixed under a voice, 188.92 seconds long, with a 600ms fade in and a 400ms fade out so a hold
ends on purpose instead of cutting mid-phrase. `hold.track_file()` reports the path and whether it is really
there, because a plan pointing at a missing file is a silent hold with extra steps. one thing to fix before this
ships: no licence file came with the track, and the provenance says so rather than implying it.

`tone` and
`silence` are the other two tracks, and a silent hold is refused outright, because a silent hold with nothing
coming back is a dropped call with better manners. a
**transfer** is a third person being dialled, and that has its own sound, a quiet ringback, which stops when the
guest answers or the attempt fails.

the point of the module is the boundary, not the music. `decide("tool", seconds=30)` fails, because a tool call
that runs thirty seconds is a hold nobody announced, and the fix is to say it rather than to make the silence
prettier. `decide("hold")` with no announcement fails, because a caller who hears music from nowhere has been
parked by a machine. `decide("hold", first_turn=True)` fails, because the first thing a caller hears is a voice.

## handoff: the person gets first refusal

read off inkbox's hosted-call-agent docs on 2026-12-29 rather than guessed: `answer_delay_seconds` is a whole
number from 1 to 20 that makes an incoming call ring before the voice agent answers, for the case where a
person's line rings at the same time. null answers immediately, which is their default. it dials nobody, it is
not forwarding, and minutes start when the agent answers rather than while it rings. their warning is the one
worth copying: keep the delay shorter than the other line's voicemail timeout, or the voicemail answers first.
`person_first()` takes that timeout and refuses a delay that loses the race, because "the agent may answer after
the voicemail" is a plan that produces no conversation.

the second half is inside a call: `handoff()` with `stay=False` transfers the caller and the agent leaves, with
`stay=True` it adds a person and stays, and in that case the agent says it is there before the person connects,
because an agent listening quietly on a handed-off call is a wiretap with a nicer name. while the person is
being dialled the caller hears ringback, and if nobody joins the agent comes back at once, says it could not
connect them, offers to take a message, and does not redial unless asked.

## what neither of these has done

no call. the hold sound has not played into a room, the delay has not rung a line, and nothing here detects who
picked up a phone. the audio path belongs to the client that holds the call, so the sound is a plan until that
client exists and a person has heard it. `honest.verified` is false in both modules and stays false until then.

## caller id: a number the trunk may present, a name the carrier owns

three things get called caller id and only one is ours to set. the **number** is asked for by the sip invite and
allowed by the trunk, which is livekit's `sip_number` on `CreateSIPParticipantRequest` (field 15, read off their
protocol protobuf on 2026-12-31), and a carrier substitutes the trunk's own number for one the account does not
own, which is why `caller_id.plan()` refuses to present the number being dialled rather than letting a forged
invite out. the **name** beside it is CNAM, registered with the carrier: there is no field here for it because
there is no field to set. the **identity** is not the caller id at all, and inkbox says it plainly for their own
rail: a callback reaches the number's owner, not the agent, and the agent's texts still come from its own number.

their `default_caller_id` is the shape worth copying and it is why ours is conservative: a number the
organization has already verified, null meaning the line's own number, a per-call override, and a `422
caller_id_not_verified` when it is not yours. `HEYPHONY_CALLER_ID` is the per-call override here and
`HEYPHONY_NUMBER` is the line; with neither set the plan says the trunk decides, which is honest rather than
invented.
