"""wechat: the enterprise product, because the personal app has no api at all.

this lane is wecom (企业微信, wechat work), and the distinction is not pedantry. personal wechat exposes no api to
anybody: every "wechat bot" in the wild is a scraper holding borrowed cookies, and the umbrella refuses that in
its own words. wecom is a different product with a documented callback, and it is the only honest way to say
"wechat" in this tree.

read from developer.work.weixin.qq.com on 2026-11-30, the callback configuration page. three things a guess
would have got wrong, all of them the reason this file has crypto in it:

    the signature is sha1 over the sorted token, timestamp, nonce and ciphertext, concatenated and not joined
    the body is aes-256-cbc over base64 of (16 random bytes + 4 byte length + message + receive id)
    the aes key is the 43 character encodingaeskey with an equals sign appended, and the iv is its first 16 bytes

a url verification is a GET with echostr, and the answer is the decrypted plaintext inside one second, which is
a different kind of fast from a webhook ack.
"""
import base64
import hashlib
import hmac
import json
import os

from comms import media
import struct
import xml.etree.ElementTree as ElementTree

LANE = {
    "name": "wechat", "folder": "wechat",
    "carrier": "wecom (wechat work) callback, plus a group robot webhook for outbound",
    "intake": "sha1 signature over the encrypted body, then aes-256-cbc -> one envelope per text message",
    "relay": "group robot webhook, one key at a time",
    "gate": ("WECOM_TOKEN", "WECOM_ENCODING_AES_KEY", "WECOM_ROBOT_KEY"),
    "media": "wired",
    "state": "built",
    "evidence": "the signature, the aes decrypt and the robot send are here, read from the carrier's own callback "
                "page on 2026-11-30, and the suite drives a real encrypt and decrypt round trip; no real callback "
                "has arrived",
}


def sign(token, timestamp, nonce, payload):
    """sha1 of the four parts sorted as strings, which is what makes a replayed nonce a different signature."""
    parts = sorted([str(token), str(timestamp), str(nonce), str(payload)])
    return hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()


def verify(token, msg_signature, timestamp, nonce, payload):
    if not token:
        return False, "WECOM_TOKEN unset: the lane is closed, not open"
    if not msg_signature:
        return False, "missing msg_signature"
    expected = sign(token, timestamp, nonce, payload)
    if not hmac.compare_digest(expected, str(msg_signature)):
        return False, "signature does not match: not wecom, or the body was rewritten on the way"
    return True, "ok"


def _key(encoding_aes_key):
    raw = str(encoding_aes_key or "")
    if len(raw) != 43:
        raise ValueError("an encodingaeskey is 43 characters, and this one is not")
    return base64.b64decode(raw + "=")


def decrypt(encoding_aes_key, cipher_text):
    """aes-256-cbc, then strip the padding, the 16 random bytes and the 4 byte length in front of the message."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = _key(encoding_aes_key)
    blob = base64.b64decode(cipher_text)
    if len(blob) % 16 or not blob:
        raise ValueError("a wecom ciphertext is a whole number of aes blocks")
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    plain = decryptor.update(blob) + decryptor.finalize()
    pad = plain[-1] if plain else 0
    if not 1 <= pad <= 32:
        raise ValueError("bad padding: the key is wrong or the body was not produced by wecom")
    plain = plain[:-pad]
    if len(plain) < 20:
        raise ValueError("a wecom plaintext is random bytes, a length and a message")
    length = struct.unpack(">I", plain[16:20])[0]
    message = plain[20:20 + length].decode("utf-8")
    receive_id = plain[20 + length:].decode("utf-8")
    return message, receive_id


def encrypt(encoding_aes_key, message, receive_id=""):
    """the same transform backwards, so the suite can prove the decrypt against a body it made itself."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = _key(encoding_aes_key)
    body = message.encode("utf-8")
    plain = os.urandom(16) + struct.pack(">I", len(body)) + body + str(receive_id).encode("utf-8")
    pad = 32 - (len(plain) % 32)
    plain += bytes([pad]) * pad
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).encryptor()
    return base64.b64encode(encryptor.update(plain) + encryptor.finalize()).decode()


def _xml_field(text, name):
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return ""
    node = root.find(name)
    return (node.text or "") if node is not None else ""


def verify_url(token, msg_signature, timestamp, nonce, echostr, env=None):
    """the GET wecom sends before it will save a callback url, answered with plaintext inside one second."""
    env = env if env is not None else os.environ
    ok, why = verify(token, msg_signature, timestamp, nonce, echostr)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        message, receive_id = decrypt(env.get("WECOM_ENCODING_AES_KEY"), echostr)
    except ValueError as error:
        return {"status": 400, "body": {"error": str(error)}}
    return {"status": 200, "plain": message, "receive_id": receive_id}


def _media(kind, message_xml):
    """wecom names a MediaId that its own api fetches, and a picture also carries a PicUrl that opens."""
    said = {"image": "photo", "voice": "voice", "video": "video", "file": "file"}.get(kind)
    if not said:
        return None
    media_id = _xml_field(message_xml, "MediaId")
    url = _xml_field(message_xml, "PicUrl") if said == "photo" else ""
    if not media_id and not url:
        return None
    return media.parts([media.part(said, id=media_id, url=url, name=_xml_field(message_xml, "FileName"),
                                   auth="corp secret" if media_id else None)])


def normalize(message_xml, receive_id=""):
    """one decrypted message -> the umbrella's envelope, or a refusal with its reason."""
    kind = _xml_field(message_xml, "MsgType")
    if not kind:
        return {"ok": False, "why": "no MsgType in this message: it is not a wecom message body"}
    sender = _xml_field(message_xml, "FromUserName")
    held = _media(kind, message_xml)
    if kind != "text" and not held:
        return {"ok": False, "why": f"MsgType {kind} is intake too, just not a message"}
    body = _xml_field(message_xml, "Content")
    return {"ok": True, "envelope": {
        "id": f"wechat:{_xml_field(message_xml, 'MsgId') or _xml_field(message_xml, 'CreateTime')}",
        "channel": "wechat",
        "direction": "in",
        "sender": sender,
        "recipient": receive_id or _xml_field(message_xml, "ToUserName"),
        "subject": "",
        "body": body,
        "media": held,
        "at": _xml_field(message_xml, "CreateTime"),
        "thread": sender,
        "reply_to": "",
        "raw": message_xml,
    }}


def handle(raw_body, headers, env=None, query=None):
    """the POST side: verify the outer signature, decrypt the inner xml, then shape one envelope."""
    env = env if env is not None else os.environ
    query = query or {}
    envelope_xml = raw_body or ""
    cipher_text = _xml_field(envelope_xml, "Encrypt")
    if not cipher_text:
        return {"status": 400, "body": {"error": "no Encrypt in this body: wecom posts an encrypted envelope"}}
    ok, why = verify(env.get("WECOM_TOKEN"), query.get("msg_signature"), query.get("timestamp"),
                     query.get("nonce"), cipher_text)
    if not ok:
        return {"status": 401, "body": {"error": why}}
    try:
        message_xml, receive_id = decrypt(env.get("WECOM_ENCODING_AES_KEY"), cipher_text)
    except ValueError as error:
        return {"status": 400, "body": {"error": str(error)}}
    shaped = normalize(message_xml, receive_id)
    if not shaped["ok"]:
        return {"status": 200, "body": {"ok": True, "means": shaped["why"]}}
    return {"status": 200, "body": {"ok": True, "envelope": shaped["envelope"]}}


def reply_plan(text, env=None):
    """the robot webhook: one url with a key in it, one json body, no token exchange to keep alive."""
    env = env if env is not None else os.environ
    key = env.get("WECOM_ROBOT_KEY")
    if not key:
        return {"sendable": False, "why": "WECOM_ROBOT_KEY unset: a wecom robot webhook is the outbound half"}
    return {"sendable": True, "method": "POST",
            "url": f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={key}",
            "body": {"msgtype": "text", "text": {"content": text}},
            "means": "a group robot answers a room and not a person, and wecom returns errcode 0 for ok"}

def media_plan(text="", env=None, reply_to=None):
    """the group robot takes one image per message, as base64 with its md5, and quotes nothing.

    read from tencent's own robot page: msgtype image with base64 and md5 of the bytes before encoding, 2M
    before encoding, jpg or png only. there is no video, no file, no second attachment and no reply parameter,
    so this refuses a list and refuses a quote instead of sending something that looks like it honoured them.
    """
    env = env if env is not None else os.environ
    if not env.get("WECOM_ROBOT_KEY"):
        return {"sendable": False, "why": "WECOM_ROBOT_KEY unset: the group robot is closed"}
    if str(reply_to or "").strip():
        return {"sendable": False,
                "why": "the wecom group robot has no reply or quote parameter, so a quoted reply would arrive "
                       "as an ordinary message in the room"}
    return {"sendable": False,
            "why": "the group robot's image message is base64 bytes with an md5, jpg or png, 2M before encoding, "
                   "one per message: a url is not something this endpoint accepts and this mouth does not hold bytes",
            "needs": "a caller holding the bytes, or the app-message route rather than the robot webhook"}
