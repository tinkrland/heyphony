# test-apple: an iMessage identity that is an address, on a mac somebody else racks

this branch exists because a lane was abandoned that never had to be. a real iMessage identity with a
phone number needs a sim or an esim activated inside an iphone, because the number is registered with apple
from the handset itself, and that project is over. but the number was only ever one way in. iMessage on a mac
signs in with an apple id, and an apple id can be an icloud address created for free, so an identity that needs
no sim, no esim, no iphone and no phone number is not a consolation prize: it is iMessage, and the address is
what a recipient sees instead of a number.

so the claim this branch tests is narrow and checkable. one rented mac mini can hold a fleet of isolated,
email-only apple ids, one macOS user account each, bridged to http by open source software, and the effective
cost per identity lands in single digit currency rather than the price of a phone per identity.

## the two lanes, and which one this is

| lane | what the identity is | state |
| --- | --- | --- |
| phone number | an esim in an iphone, so the number is real and apple sees a handset | abandoned, and this branch does not bring it back |
| byo apple id, email only | an apple id whose identifier is an icloud address, signed in on a mac. no sim, no esim, no iphone, no number | this branch |

the difference is what a recipient sees, and only that. an email-only identity is blue in the thread and it is
not a number: a recipient sees an
address, there is no green fallback to a handset that has neither, and a number-shaped promise breaks at the
first reply. that is why `refused` names it rather than leaving it implied.

### an icloud address is the whole requirement

an apple id is an account, not a device. an icloud address can be created for free, signed into messages on a
rented mac, and from that moment the address is a real imessage identity: blue bubbles, read receipts, tapbacks,
group threads. nothing in that path asks for a phone number, and nothing asks for an iphone, an esim or a sim.

what the phone-number lane buys is a different identifier, not a different capability, and it is the only part
that needs hardware: the number is registered with apple from the handset itself. that is why it is abandoned
here and why this branch does not treat the address as a downgrade.

## why one mac holds more than one identity

macOS user accounts are real isolation: separate logins, separate keychains, separate message databases,
separate preferences. so the unit of an iMessage identity is a user account plus one bridge server, and the
ceiling is memory rather than apple's count.

`accounts_fit()` refuses to answer with a single number. it assumes one live session costs 350-600MB and that
macOS keeps a quarter of the ram for itself, then reports the range and the assumption with it. on the 8GB
machines that most of these hosts rent that is about 10 to 17 accounts, and the honest answer is the lower
number until somebody has watched them all stay awake through an update.

### the three things a fleet must not share

- one apple id across two accounts, because two sessions fight over one messages database and the isolation
  claim turns into a story
- one bridge password across accounts, because the api in front of a message database is the whole attack
  surface and a shared secret makes it one door
- one user template cloned with automatic login on, because that is the step that silently gives every identity
  the same keychain

## the bridges

both are open source and both need a mac that stays awake, which is the real price of not owning a number: the
phone is replaced by an operating system you rent and have to keep patched.

### bluebubbles, opened rather than cited

the first version of this page called it "open source adaptable" and moved on, which is a claim wearing a
citation's clothes. so the server was cloned and read: BlueBubblesApp/bluebubbles-server at `76d2b2e`, with
`httpRoutes.ts` holding the route table, `routers/messageRouter.ts` holding sendText, and `authMiddleware.ts`
deciding the password. `bluebubbles.py` is that reading turned into a client, and the four things it settled are
the four things a guess would have got wrong: the password is a query parameter and never a header,
apple-script refuses a body with no `tempGuid`, an effect or a subject silently switches the send to the private
api, and a failed send arrives as a `200` with `data.error` set.

what the client refuses to say: a send is `sent`, because the mac's word is not a carrier receipt. `delivered`
does not appear in it, and `plan_check` reports a seat as awake or asleep, never as signed in, because only a
message landing on a real phone proves that.

### airmessage, still cited rather than read

the row stays `verified: false` and the prose now says why: nobody has cloned it, and its relay puts another
account in the path between the mac and the phone. it is on the list, not in the plan.

### the address can come from the email lane

the omni branch already runs mailboxes: carlyemail gives three inboxes and a thousand emails a month on a custom
domain for free, agentmail gives addresses on its own domain unless you pay. an apple id can be created with any
address, so the same inbox can be the apple id and the mailbox the agent already reads, which makes one identity
answer two rails instead of two identities drifting apart.

`addresses --accounts 12 --domain agents.example` emits `im01@` through `im12@`, one per seat, each
doubling as the apple id. two seats on one mailbox is refused, because an apple id is unique and two identities on one
address are one identity with two stories.

one honest wrinkle, and it is not about iMessage: creating an apple id and signing in normally asks for
two-factor, which means a trusted phone number or a trusted device. that number is apple's account security,
not the identity, which stays an address. the cheap version is one number enrolled once at creation; the
thorough version is a trusted device on the rented mac, and either way the lane needs no esim and no number as
an identity.

## what the command answers for both halves

`bin/test-apple refused` prints the lane's nine refusals and the client's six side by side, because they are two
different halves of one branch and a page of one half lies by omission. the client refuses to call a send
`delivered` (the mac's word is not a carrier receipt), to put the password in a header, to send apple-script
without a temp guid, to assume the private api, to run one server for the fleet, and to retry through a
throttle. the lane refuses a number as the identity, an esim lane, a number you do not own, an icloud address
as the whole requirement, one apple id across accounts, one address as two identities, bulk from consumer
accounts, assuming apple will not notice, and the green bubble.

the two routes nobody drove are driven now: `message/query` carries the paging the app itself sends and sends
`after` only when it is asked for, and `chat/new` refuses to call the mac with no address and reports no guid
when the chat failed. both were written from the source read, not from a shape that seemed likely.

## the four ramps

prices are what each vendor asks for its smallest dedicated box, in the currency it quotes, because converting
here would invent an exchange rate nobody checked. three rows were read off the vendor's own page on 2026-12-24 and
are `verified: true`: HostMyApple's dedicated page lists the 3.0GHz i7 with 16GB at $59.99/mo, Scaleway's apple
silicon page lists the M1 with 8GB at EUR75/month or EUR0.11/hour, and MacDuty's page lists the 2020 M1 at US$58 a
month paid yearly plus VAT or US$8.79 a day. each row quotes the line it was read from in its `saw` field, so the
claim can be checked without trusting this paragraph.

one row is `verified: false` and `published: false`, which is a different thing from a price nobody got round to
reading: MacStadium publishes no price at all. its pricing page routes Orka, remote desktops and Mac Cloud Compute
to contact sales, five times over, and carries no figure, so the $109 in the row is what a search result said about
a page that does not say it. that row stays because the operator is real and the number is a placeholder, and it is
labelled as one rather than rounded into the table.

MacDuty was the row this exercise corrected: it said EUR109 for an M4, and the vendor's own page says US$58 for an
M1, US$84 for an M4, and a day rental from EUR7.99. a figure that came from a snippet was wrong in currency, in
chip and in price, which is the argument for reading pages rather than searching them.

| host | monthly | chip | where | what it is |
| --- | --- | --- | --- | --- |
| HostMyApple | $59.99 | intel i7, 16GB | us | the cheapest dedicated tier seen, and the oldest chip |
| Scaleway | €75 | M1, 8GB | eu | provisioned in minutes, hourly billing if a month is too much |
| MacStadium | contact sales | M1, 8GB | us | publishes no price: the $109 is a snippet, and the row says so |
| MacDuty | US$58 | M1, 8GB | eu | paid yearly plus VAT, or US$8.79/day, eu racks |

`heyphony`-style arithmetic, printed rather than asserted: twelve identities on Scaleway is €6.25 each before
any bridge or apple-account risk, and ten on HostMyApple is $6.00 each. that is the number the whole branch is
about, and it is the reason a mac is worth renting at all.

## the ramp

`plan --host --accounts` emits the order of operations rather than a shopping list, because the order is where
this lane fails:

```
bin/test-apple plan --host scaleway --accounts 12
```

it rents a dedicated box rather than a virtual slice, because a shared box cannot hold separate user sessions;
creates one macOS account per identity with automatic login off; installs the bridge once and runs one server
per account on ports 1234 upward with a distinct password each; signs each account into its own email-only
apple id; grants full disk access and accessibility per account; and then verifies from a real iphone, because
a bridge that starts is not a bridge that delivers.

## what this branch will not claim

- that an email-only identity is a phone number
- that a fleet of consumer accounts sending at volume survives apple's attention
- that this replaces sms for a recipient without iMessage
- that any price here is confirmed, because none of it has been billed yet

the last one is the rung this branch is still climbing: rent one box, stand up two identities, and watch a read
receipt come back from a phone that is not ours. until that happens, every ramp is a good argument rather than
a proven one.
