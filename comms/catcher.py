"""the catcher for the umbrella's lanes: every webhook lane in the tree, found by folder.

a lane is a webhook when it exposes `handle(raw, headers, env)`, and its folder name is the route, so a new
lane is reachable the moment its module lands rather than when somebody remembers to add a row here. three
lanes predate that shape and are named in `LEGACY` with the reason each is still caught by this file.

the route answers with the lane's own status and body, except that a stored envelope is reported instead of
the lane's placeholder: `{"stored": ..., "reason": ..., "lane": ...}`. a 204 is sent with no body at all,
because kakaotalk reads the ack as an ack and nothing else. when a lane returns an `answer`, that method is the
whole response body, because telegram executes it and ignores anything else we would have said.
"""
import inspect
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from comms import envelope, gates, intake, media, registry, replies
from comms.recognica import cards as cardbook

ALIASES = {"mail": "email"}

LEGACY = {
    "email": "the lane verifies and this file normalises, ported from prixie before lanes had handle()",
    "imessage": "gates.v0 over the raw body with spectrum's nesting, no handle() on the lane yet",
    "whatsapp": "gates.waha, sha256 or sha512 by header, waha's nesting, no handle() on the lane yet",
}


def webhooks():
    """lane name -> module, for the lanes that answer their own posts."""
    found = {}
    for name in registry.folders():
        module = registry._load(name)
        if callable(getattr(module, "handle", None)):
            found[name] = module
    return found


def routes():
    """every path this server answers: the lanes that handle themselves, the legacy three, and the aliases."""
    return sorted(set(webhooks()) | set(LEGACY) | set(ALIASES))


def _query(parsed):
    return {k: v[0] for k, v in parse_qs(parsed.query).items()}


def pick(payload, *keys):
    """walk down a few layers: vendors nest their own payloads differently every release."""
    def walk(layer, depth=0):
        if not isinstance(layer, dict) or depth > 3:
            return None
        for k in keys:
            if layer.get(k):
                return layer[k]
        for value in layer.values():
            if isinstance(value, dict):
                found = walk(value, depth + 1)
                if found:
                    return found
        return None
    return walk(payload)


def _attachments(payload):
    """an email's attachments, by the three names the providers use for the same thing.

    an attachment that names nothing readable is skipped rather than raising: a provider that sends a
    content type and no url, id or name is telling us a file exists and nothing about where, and the
    honest place for that is the lane's `media` note, not a 500 that loses the message's text as well.
    """
    out = []
    for item in (payload or {}).get("attachments") or []:
        if not isinstance(item, dict):
            continue
        mime = item.get("content_type") or item.get("mimetype")
        name = item.get("filename") or item.get("name")
        url = item.get("download_url") or item.get("url")
        held = item.get("attachment_id") or item.get("id")
        if not (url or held or name):
            continue
        out.append(media.part(media.kind_for(mime, name), url=url, mime=mime, name=name,
                              size=item.get("size") or item.get("length"), id=held))
    return media.parts(out)


def _waha_media(payload):
    """waha hands a url when it downloaded the file, and a mimetype with no url when it did not.

    `hasMedia` true with a null url is the normal case when MEDIA_DOWNLOAD is off, and it is not a failure to
    report as one: the part keeps the message id and says what would fetch it, rather than inventing a url or
    dropping the fact that somebody sent a photo.
    """
    if not (payload or {}).get("hasMedia"):
        return None
    held = payload.get("media") or {}
    mime, name, url = held.get("mimetype"), held.get("filename"), held.get("url")
    if held.get("error"):
        note = f"waha could not download it: {held['error']}"
    elif url:
        note = "waha's own media url"
    else:
        note = "waha did not download it: MEDIA_DOWNLOAD is off, so the id is all that was kept"
    try:
        return media.parts([media.part(media.kind_for(mime, name), url=url, mime=mime, name=name,
                                       id=payload.get("id"), auth=note)])
    except ValueError:
        return None


def normalize(channel, payload):
    """the legacy path: three lanes whose intake is shaped here rather than in the lane."""
    if channel == "email":
        sender = pick(payload, "from", "sender")
        body = pick(payload, "text", "html", "body")
        subject = pick(payload, "subject", "title")
    elif channel == "imessage":
        message = payload.get("message", {}) or {}
        sender = (message.get("sender") or {}).get("id")
        body = message.get("text") or pick(payload, "body", "text")
        subject = None
    else:
        sender = pick(payload, "from", "chatId", "author")
        body = pick(payload, "body", "text")
        subject = None
    entry = envelope.envelope(channel, id=pick(payload, "message_id", "id", "guid"),
                              sender=sender, recipient=pick(payload, "to", "chatId"),
                              subject=subject, body=body, at=pick(payload, "date", "timestamp", "at"),
                              media=_attachments(payload) if channel == "email" else (
                                  _waha_media(payload) if channel == "whatsapp" else None),
                              raw=payload)
    if not entry["at"]:
        entry["at"] = int(time.time())
    return entry


def verify(channel, raw, headers, env=None):
    if channel == "email":
        return registry._load("email").verify(headers, raw, env)
    if channel == "imessage":
        import os
        return gates.v0(raw, headers, (env or os.environ).get("PHOTON_SIGNING_SECRET", ""))
    if channel == "whatsapp":
        import os
        return gates.waha(raw, headers, (env or os.environ).get("WAHA_HMAC_KEY", ""))
    import os
    return gates.slack(raw, headers, (env or os.environ).get("SLACK_SIGNING_SECRET", ""))


def make_handler(path=None, env=None):
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status, body=None):
            self.send_response(status)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.end_headers()
            if body is not None:
                self.wfile.write(json.dumps(body).encode())

        def _plain(self, status, text):
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(str(text).encode())

        def _store(self, entry, lane):
            known = cardbook.resolve(cardbook.load(env), entry["channel"], entry["sender"] or "")
            if known.get("card"):
                entry["card"] = known["card"]
            # one message, once: a carrier retrying a post it already delivered is an ack, not a second message
            return intake.accept(entry, path, env)

        def _lane(self, module, raw, headers, parsed, segments):
            """hand the post to the lane, which is the only verifier this branch has for it."""
            params = inspect.signature(module.handle).parameters
            extra = {}
            if "path" in params:
                # viber's contract: the path secret is the segment after the route, so that is what it gets
                extra["path"] = "/".join(segments[1:])
            if "query" in params:
                extra["query"] = _query(parsed)
            return module.handle(raw, headers, env, **extra)

        def do_POST(self):
            parsed = urlparse(self.path)
            segments = [s for s in parsed.path.split("/") if s]
            route = segments[0] if segments else "email"
            channel = ALIASES.get(route, route)
            # the body is drained before any routing decision. answering with unread bytes still in the socket
            # makes the kernel reset the connection, and the sender sees a broken pipe instead of the 404 it
            # was just given, then retries. a wrong path is a cheap answer, a reset is an expensive one.
            length = int(self.headers.get("Content-Length") or 0)
            raw = (self.rfile.read(length) if length else b"{}").decode("utf-8", "replace")
            headers = {k.lower(): v for k, v in self.headers.items()}
            lanes = webhooks()
            if channel in lanes:
                answer = self._lane(lanes[channel], raw, headers, parsed, segments)
                plan = answer.get("reply")
                if plan:
                    # a reply plan in a 204's body is a reply nobody sends: the ack cannot carry the answer,
                    # so the answer is queued while its token is alive and a sender picks it up after.
                    target = (answer.get("envelope") or {}).get("sender")
                    try:
                        # the row names the message as well as the token: the answer is written later, by
                        # somebody who needs to know what was asked, not only who asked it.
                        replies.queue(channel, {**plan, "target": target}, env,
                                      message=answer.get("envelope"))
                    except OSError:
                        pass  # a full disk must not become a missed ack: the carrier would retry a message we hold
                status = int(answer.get("status") or 200)
                entry = answer.get("envelope") or (answer.get("body") or {}).get("envelope")
                if status == 204:
                    # the ack carries no body, and the message it acknowledged is still stored
                    if entry:
                        self._store(entry, channel)
                    self._reply(204)
                    return
                told = answer.get("answer")
                if told:
                    # telegram runs a method carried in the webhook's own response and reads nothing else, so a
                    # stored-envelope report here is a button that spins until it times out. the envelope is
                    # still stored first: the answer stops the spinner, it does not replace the intake.
                    if entry:
                        self._store(entry, channel)
                    self._reply(status, told)
                    return
                if entry:
                    self._reply(status, self._store(entry, channel))
                    return
                self._reply(status, answer.get("body") or {})
                return
            if channel in LEGACY:
                ok, why = verify(channel, raw, headers, env)
                if not ok:
                    self._reply(401, {"rejected": why})
                    return
                try:
                    payload = json.loads(raw)
                except ValueError:
                    payload = {"unparsed": raw}
                entry = normalize(channel, payload)
                self._reply(200, self._store(entry, channel))
                return
            self._reply(404, {"error": f"no such lane: {route}", "routes": routes()})

        def do_GET(self):
            parsed = urlparse(self.path)
            segments = [s for s in parsed.path.split("/") if s]
            channel = ALIASES.get(segments[0], segments[0]) if segments else ""
            module = webhooks().get(channel)
            if module is not None and callable(getattr(module, "verify_url", None)):
                # wecom will not save a callback url until the challenge comes back in plaintext
                q = _query(parsed)
                said = module.verify_url(q.get("token"), q.get("msg_signature"), q.get("timestamp"),
                                         q.get("nonce"), q.get("echostr"), env)
                if said.get("status") == 200:
                    self._plain(200, said.get("plain") or "")
                    return
                self._reply(said.get("status") or 400, said.get("body") or {})
                return
            self._reply(200, {"lanes": registry.states(env), "webhooks": sorted(webhooks()),
                              "legacy": sorted(LEGACY), "no_route": registry.routeless()})

        def log_message(self, *a):
            pass

    return Handler


def serve(port=8098, path=None, env=None):
    httpd = HTTPServer(("0.0.0.0", port), make_handler(path, env))
    httpd.serve_forever()
