"""bluebubbles: a client read off the server's own routes, not off a blog post.

this file exists because of a correction. the first version of this branch called bluebubbles "open source
adaptable" and named it the bridge worth choosing without opening the repository, which is a claim wearing a
citation's clothes. so the server was cloned and the routes were read: BlueBubblesApp/bluebubbles-server at
76d2b2e, and the three files that decide everything here are

    packages/server/src/server/api/http/api/v1/httpRoutes.ts     the route table, and its "api" root
    packages/server/src/server/api/http/api/v1/routers/messageRouter.ts   sendText and its body
    packages/server/src/server/api/http/api/v1/middleware/authMiddleware.ts   the password, in the query

what that reading settles, and what a guess would have got wrong:

    the password is a query parameter, not a header   authMiddleware reads guid, then password, then token
    apple-script needs a tempGuid and a message       a send without a tempGuid is a 400 before it is a send
    private-api is implied, not requested             an effectId, subject, reply or ddScan switches it
    a send error still arrives as a 200 envelope      data.error != 0 means the message failed, and the
                                                     serializer is the only place that says so

the one thing this client refuses to pretend: bluebubbles answering "Message sent!" is the mac's own word.
there is no carrier receipt behind it, so nothing here returns "delivered", and `send_text` reports exactly
the two states the server can prove, sent and failed.
"""
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid

API_ROOT = "/api/v1"
SOURCE = {"repo": "BlueBubblesApp/bluebubbles-server", "commit": "76d2b2e",
          "routes": "packages/server/src/server/api/http/api/v1/httpRoutes.ts",
          "router": "packages/server/src/server/api/http/api/v1/routers/messageRouter.ts",
          "auth": "packages/server/src/server/api/http/api/v1/middleware/authMiddleware.ts"}

# the auth middleware checks these in this order, and a fleet means one of each per seat
AUTH_PARAMS = ("guid", "password", "token")
AUTH_PARAM = "password"

# method decides which half of the mac answers: apple-script drives Messages.app, private-api needs the helper
METHODS = {
    "apple-script": {"needs": ["tempGuid", "message"], "why": "Messages.app through AppleScript, the default"},
    "private-api": {"needs": ["message or subject"],
                    "why": "the private api helper, required for effects, replies, subjects and read receipts"},
}

SEND_PATH = "/message/text"
PING_PATH = "/ping"
QUERY_PATH = "/message/query"
NEW_CHAT_PATH = "/chat/new"


def url(base, path, password=None):
    """one url, with the password where the middleware actually looks for it."""
    root = str(base or "").rstrip("/")
    if not root.startswith(("http://", "https://")):
        raise ValueError("a bluebubbles server is an http url: pass http://host:port")
    said = f"{root}{API_ROOT}{path}"
    if password:
        said += "?" + urllib.parse.urlencode({AUTH_PARAM: password})
    return said


def temp_guid():
    """the id the mac quotes back before it has a real guid, and the only id a caller can match on."""
    return str(uuid.uuid4()).upper()


def read_envelope(status, body):
    """the response every route shares, and the two places a failure can hide in it."""
    said = {"http": status, "ok": False, "status": None, "message": None, "data": None, "why": None}
    try:
        parsed = json.loads(body or "{}")
    except ValueError:
        said["why"] = "not json: a bluebubbles answer is an envelope, and this one was not"
        return said
    if not isinstance(parsed, dict):
        said["why"] = "not an envelope: the body was not an object"
        return said
    said["status"] = parsed.get("status", status)
    said["message"] = parsed.get("message") or (parsed.get("error") or {}).get("message")
    said["data"] = parsed.get("data")
    error = parsed.get("error")
    if isinstance(error, dict) and error.get("type"):
        said["error_type"] = error.get("type")
    if status == 401:
        said["why"] = "the server password was missing or wrong: it belongs in the query, not a header"
        return said
    if status == 429:
        said["why"] = "too many failed attempts: the server is throttling this address, and a retry now is a longer ban"
        return said
    if status == 400:
        said["why"] = said["message"] or "the body did not pass the route's own rules"
        return said
    if status >= 400:
        said["why"] = said["message"] or f"the server answered {status}"
        return said
    # a 200 is not a success: sendText throws IMessageError when data.error is not zero
    data = said["data"]
    if isinstance(data, dict) and data.get("error") not in (None, 0, "0"):
        said["why"] = "the mac could not send it, and said so inside a 200"
        said["ok"] = False
        return said
    said["ok"] = True
    return said


def request(base, path, password=None, body=None, method=None, opener=None):
    """one call, answered as (http status, body text). no network unless a caller asks for it."""
    target = url(base, path, password)
    verb = method or ("POST" if body is not None else "GET")
    payload = None if body is None else json.dumps(body).encode()
    opener = opener or urllib.request
    if callable(opener) and not hasattr(opener, "urlopen"):
        opener = type("Transport", (), {"urlopen": staticmethod(opener)})
    req = urllib.request.Request(target, data=payload, method=verb,
                                 headers={"Content-Type": "application/json"} if payload else {})
    try:
        with opener.urlopen(req, timeout=60) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as refused:
        return refused.code, (refused.read() or b"").decode("utf-8", "replace")


def ping(base, password=None, opener=None):
    """the cheapest question a fleet can ask: is this seat's server awake."""
    status, body = request(base, PING_PATH, password, opener=opener)
    said = read_envelope(status, body)
    said["awake"] = said["ok"]
    return said


def send_text(base, password, chat_guid, text, method="apple-script", temp=None, opener=None, **extra):
    """one message to one chat. apple-script is the default, and it insists on a tempGuid."""
    said = {"ok": False, "sent": False, "method": method, "chat": chat_guid, "tempGuid": None}
    if method not in METHODS:
        said["why"] = "no such method: " + ", ".join(sorted(METHODS))
        return said
    if not str(chat_guid or "").strip():
        said["why"] = "a send needs a chatGuid: iMessage;-;+15551234567, or whatever the chat query returned"
        return said
    if not str(text or "").strip():
        said["why"] = "a send needs words"
        return said
    body = {"chatGuid": str(chat_guid).strip(), "message": str(text), "method": method}
    if method == "apple-script":
        body["tempGuid"] = temp or temp_guid()
        said["tempGuid"] = body["tempGuid"]
    body.update({k: v for k, v in extra.items() if v is not None})
    if any(key in body for key in ("effectId", "subject", "selectedMessageGuid", "ddScan", "attributedBody")):
        # the route decides this, not the caller: those fields imply the private api and override the method
        said["method"] = "private-api"
        body["method"] = "private-api"
    status, answer = request(base, SEND_PATH, password, body=body, opener=opener)
    read = read_envelope(status, answer)
    said.update({"ok": read["ok"], "sent": read["ok"], "http": read["http"], "why": read["why"],
                 "message": read["message"], "guid": (read["data"] or {}).get("guid")
                 if isinstance(read["data"], dict) else None})
    said["means"] = ("the mac says it handed this to messages.app, which is not a carrier receipt: "
                     "nothing here reports delivered")
    return said


def query_messages(base, password, limit=20, offset=0, after=None, opener=None):
    """the inbox side: the same route the app itself calls, with its own offset paging."""
    body = {"limit": int(limit), "offset": int(offset), "with": ["chats", "handles"]}
    if after:
        body["after"] = int(after)
    status, answer = request(base, QUERY_PATH, password, body=body, opener=opener)
    read = read_envelope(status, answer)
    rows = read["data"] if isinstance(read["data"], list) else []
    return {"ok": read["ok"], "http": read["http"], "rows": rows, "why": read["why"],
            "means": "what this seat's mac already has, which is why a fleet reads every seat and not one"}


def new_chat(base, password, addresses, opener=None):
    """a chat has to exist before a guid can be quoted at it."""
    said = {"ok": False, "addresses": list(addresses or [])}
    if not said["addresses"]:
        said["why"] = "a chat needs at least one address"
        return said
    status, answer = request(base, NEW_CHAT_PATH, password, body={"addresses": said["addresses"]}, opener=opener)
    read = read_envelope(status, answer)
    said.update({"ok": read["ok"], "http": read["http"], "why": read["why"],
                 "guid": (read["data"] or {}).get("guid") if isinstance(read["data"], dict) else None})
    return said


def fleet(seats, host="127.0.0.1"):
    """a plan's seats, as urls: the whole reason one mac is a fleet is that each seat is its own server."""
    rows = []
    for seat in seats or []:
        rows.append({"user": seat.get("user"), "port": seat.get("port"),
                     "base": f"http://{host}:{seat.get('port')}",
                     "password": seat.get("password"),
                     "means": "one server, one apple id, one password: nothing here is shared with another seat"})
    return {"seats": rows, "count": len(rows),
            "means": "a loop over seats is the fleet, and the loop is the only thing that knows they are one host"}


def plan_check(seats, host="127.0.0.1", opener=None):
    """ask every seat whether it is awake, and say which are not, without pretending any of them sent anything."""
    said = {"awake": [], "asleep": [], "unchecked": [], "host": host}
    for seat in (seats or []):
        base = f"http://{host}:{seat.get('port')}"
        try:
            answer = ping(base, seat.get("password"), opener=opener)
        except ValueError as error:
            said["unchecked"].append({"user": seat.get("user"), "why": str(error)})
            continue
        row = {"user": seat.get("user"), "port": seat.get("port"), "http": answer.get("http")}
        (said["awake"] if answer.get("awake") else said["asleep"]).append(row)
    said["means"] = ("awake is the server answering its own ping, which is not the same as the apple id being "
                     "signed in: only a send from one seat to a real phone proves that")
    return said


REFUSED = {
    "delivered": "report a delivered state from bluebubbles: the mac's word is sent, and a carrier receipt is "
                 "somebody else's word that this lane never receives",
    "one-server-for-the-fleet": "share one bluebubbles server across seats: the password is per server, so "
                                "sharing it is sharing an apple id",
    "a-header-password": "send the password in a header: the middleware reads the query, and a header is a 401",
    "apple-script-without-a-temp-guid": "send through apple-script with no tempGuid: the route refuses it, and a "
                                        "retry without one is the same refusal",
    "assume-the-private-api": "promise effects, replies or read receipts from the private api without the helper "
                              "installed on that mac",
    "retry-through-a-throttle": "retry a 429 immediately: the server is banning this address for longer each time",
}
