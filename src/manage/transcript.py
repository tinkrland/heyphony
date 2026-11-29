"""transcript: the words of a call, kept beside the texts around it.

a call produces audio and then nothing, which is the one place this repo was thinner than the text rail:
the inbox remembers every message and a call left no trace but a row that said it happened. this module
is the trace, and it is deliberately only the second half. the first half is an ear, and the ear is not
built here, because a speech model is a dependency this package does not take. it is named, chosen, and
handed a file:

    ear       what turns the audio into words
    --------  ------------------------------------------------------------------------------------
    whisper   whisper.cpp's cli on the host: no key, no network, the whole file stays local
    openai    any endpoint that speaks the audio transcriptions shape, key read from the environment
    command   a command of your own, handed the audio path on stdin

the store is one jsonl beside the rest of the state, one row per call, keyed by the call id the rail
already uses, so `heyphony inbox` and a transcript talk about the same call without either owning the
other. the audio itself is never copied into the store: a path and a hash are recorded so a row can be
checked against the file, and the file stays where the rail put it, under that rail's retention.

two rules, both of them the sort a person notices when they are missing:

    consent    a row is only written when the rail said, on the call, that the call was recorded. there
               is no switch that makes a silent recording storable, and the refusal names the reason
    retention  rows age out after HEYPHONY_TRANSCRIPT_DAYS (30 by default) and `prune` says how many it
               removed. it is a policy this store keeps, not a promise about anybody else's copies
"""

import hashlib
import json
import os
import shlex
import time
from pathlib import Path

EARS = {
    "whisper": {
        "what": "whisper.cpp on the host",
        "kind": "cli",
        "bin": "whisper-cli",
        "argv": ["-nt", "-f", "{audio}"],
        "auth": "none: no key and no network, the audio never leaves the machine",
        "evidence": "whisper.cpp ships whisper-cli, which takes a 16k wav and prints text on stdout; "
                    "no run has been made from here",
        "needs": ["whisper-cli"],
    },
    "openai": {
        "what": "any endpoint that speaks the audio transcriptions shape",
        "kind": "http",
        "base": "OPENAI_BASE_URL",
        "default_base": "https://api.openai.com/v1",
        "path": "/audio/transcriptions",
        "key": "OPENAI_API_KEY",
        "model_env": "HEYPHONY_EAR_MODEL",
        "default_model": "whisper-1",
        "auth": "a bearer key, read from the environment at call time, never an argument",
        "evidence": "the shape is documented by the vendors that share it; no request has been made "
                    "from here",
        "needs": ["OPENAI_API_KEY"],
    },
    "command": {
        "what": "a command of your own, handed the audio path on stdin",
        "kind": "custom",
        "env": "HEYPHONY_EAR_CMD",
        "auth": "whatever that command needs, which is not this module's business",
        "evidence": "the audio path arrives on stdin, so a command with spaces in it needs quotes and "
                    "nothing else",
        "needs": ["HEYPHONY_EAR_CMD"],
    },
}

REFUSED = {
    "no-ear": "no ear is set, so the audio was kept and nothing read it: set HEYPHONY_EAR=whisper, "
              "openai or command, or run `heyphony transcript ears`",
    "a-silent-recording": "store words from a call nobody was told about: consent is checked first",
    "the-audio-itself": "copy the audio into the store: a path and a hash are kept, the file stays put",
    "a-guess-at-the-words": "fill a transcript from the audio rail's own hints: a transcript comes from "
                            "an ear or it does not exist",
    "forever": "keep rows past their retention: 30 days by default, and `prune` reports what it removed",
}

DEFAULT_DAYS = 30


def store_path(path=None):
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "share")
    return Path(path or os.environ.get("HEYPHONY_TRANSCRIPTS") or base / "heyphony" / "transcripts.jsonl")


def retention_days(env=None):
    raw = (env if env is not None else os.environ).get("HEYPHONY_TRANSCRIPT_DAYS")
    try:
        days = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return days if days > 0 else DEFAULT_DAYS


def ears():
    return {name: dict(row) for name, row in EARS.items()}


def ear_name(env=None):
    """which ear this host was told to use, defaulting to the local one that needs no key."""
    env = env if env is not None else os.environ
    name = (env.get("HEYPHONY_EAR") or "whisper").strip().lower()
    return name if name in EARS else "whisper"


def ready(ear, env=None):
    """what this host is missing for that ear, named, so `add` can refuse before it spends."""
    env = env if env is not None else os.environ
    row = EARS.get(ear)
    if not row:
        return ["no such ear: " + ", ".join(sorted(EARS))]
    missing = []
    for need in row["needs"]:
        if need == row.get("bin"):
            from shutil import which
            if not which(need):
                missing.append(need)
        elif need == row.get("env"):
            if not shlex.split(env.get(need) or ""):
                missing.append(need)
        elif not (env.get(need) or "").strip():
            missing.append(need)
    return missing


def consent(said, at=None):
    """the rail's own word that the call was recorded. anything else is a refusal, including silence."""
    if said is True:
        return True, None
    if isinstance(said, dict) and said.get("recorded") is True:
        return True, None
    return False, REFUSED["a-silent-recording"]


def hash_of(audio):
    try:
        digest = hashlib.sha256()
        with open(audio, "rb") as handle:
            for block in iter(lambda: handle.read(65536), b""):
                digest.update(block)
        return digest.hexdigest()[:16]
    except OSError:
        return None


def row_for(call_id, text, ear, audio=None, segments=None, at=None, model=None):
    """one stored row. no audio, no key, and the ear that produced the words named in the row."""
    if not call_id:
        raise ValueError("a transcript row needs the call it belongs to")
    if not str(text or "").strip():
        raise ValueError("a transcript row with no words is not a transcript")
    return {"call": str(call_id), "at": int(at if at is not None else time.time()), "ear": ear,
            "model": model, "audio": str(audio) if audio else None,
            "audio_hash": hash_of(audio) if audio else None,
            "text": str(text).strip(),
            "segments": list(segments or []),
            "means": "the words this ear heard on that call, stored because the rail said it was recorded"}


def append(row, path=None):
    target = store_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def read(path=None, since_days=None, now=None):
    target = store_path(path)
    if not target.is_file():
        return []
    floor = None
    if since_days:
        floor = int((now if now is not None else time.time()) - since_days * 86400)
    rows = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and (floor is None or row.get("at", 0) >= floor):
            rows.append(row)
    return rows


def for_call(call_id, path=None):
    return [row for row in read(path) if row.get("call") == str(call_id)]


def prune(path=None, days=None, now=None):
    """drop rows past retention, keep everything else, and say how many went."""
    target = store_path(path)
    if not target.is_file():
        return {"removed": 0, "kept": 0, "days": days or retention_days(), "path": str(target)}
    limit = days or retention_days()
    moment = now if now is not None else time.time()
    floor = moment - limit * 86400
    kept, removed = [], 0
    for row in read(target):
        if row.get("at", 0) < floor:
            removed += 1
        else:
            kept.append(row)
    target.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in kept), encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return {"removed": removed, "kept": len(kept), "days": limit, "path": str(target)}


def _run(argv, stdin_text=None, timeout=300):
    import subprocess
    try:
        done = subprocess.run(argv, input=(stdin_text or ""), capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError) as err:
        return False, f"the ear did not run: {err}"
    if done.returncode != 0:
        return False, (done.stderr or done.stdout or "the ear exited non zero").strip()[:400]
    return True, done.stdout.strip()


def transcribe(audio, ear="whisper", env=None, run=None):
    """hand the file to the ear and bring the words back. no ear, no words, and the reason named."""
    env = env if env is not None else os.environ
    run = run or _run
    missing = ready(ear, env)
    if missing:
        return False, {"why": "this ear is not ready on this host", "missing": missing, "ear": ear}
    if not Path(str(audio)).is_file():
        return False, {"why": "no such audio file", "audio": str(audio), "ear": ear}
    if ear == "whisper":
        from shutil import which
        argv = [which("whisper-cli")] + [part.format(audio=str(audio)) for part in EARS["whisper"]["argv"]]
        ok, said = run(argv, None)
        return ok, {"text": said if ok else None, "why": None if ok else said, "ear": ear,
                    "model": "whisper.cpp", "argv": argv}
    if ear == "command":
        argv = shlex.split(env.get("HEYPHONY_EAR_CMD") or "")
        ok, said = run(argv, str(audio))
        return ok, {"text": said if ok else None, "why": None if ok else said, "ear": ear,
                    "model": None, "argv": argv}
    row = EARS["openai"]
    base = (env.get(row["base"]) or row["default_base"]).rstrip("/")
    model = env.get(row["model_env"]) or row["default_model"]
    ok, said = post_audio(base + row["path"], env.get(row["key"]), model, audio)
    return ok, {"text": said if ok else None, "why": None if ok else said, "ear": ear,
                "model": model, "argv": None}


def post_audio(url, key, model, audio, timeout=120):
    """one multipart post, because the shape is a file and a field, and urllib is already here."""
    import urllib.error
    import urllib.request
    import uuid

    boundary = "----heyphony" + uuid.uuid4().hex
    parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n".encode()]
    body = Path(str(audio)).read_bytes()
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                 f"filename=\"{Path(str(audio)).name}\"\r\nContent-Type: audio/wav\r\n\r\n".encode())
    parts.append(body)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(url, data=b"".join(parts), method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            payload = json.loads(reply.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as err:
        return False, f"the endpoint answered {err.code}"
    except (urllib.error.URLError, ValueError) as err:
        return False, f"the request did not complete: {err}"
    text = payload.get("text") if isinstance(payload, dict) else None
    if not str(text or "").strip():
        return False, "the endpoint answered without a transcript field"
    return True, text


AUDIO_TYPES = ("audio/amr", "audio/mpeg", "audio/mp3", "audio/mp4", "audio/ogg", "audio/wav",
               "audio/x-wav", "audio/webm", "audio/aac", "audio/3gpp")


def is_voice(content_type):
    """a voice note is an attachment with a sound in it, and nothing here guesses at the bytes."""
    return str(content_type or "").split(";")[0].strip().lower() in AUDIO_TYPES


def from_media(entry, kept, ear=None, path=None, env=None, run=None, now=None):
    """a voice note that was kept at arrival, read once and stored beside the texts around it.

    the row is keyed by the message, not by a call, because there was no call: `call` reads `sms:<id>` and
    `source` says which rail it came from. the audio stays where the media keeper put it; this keeps words.
    """
    env = env if env is not None else os.environ
    if ear is None:
        # ready() answers with what is MISSING, so an empty list is the ready one
        name = ear_name(env)
        ear = name if not ready(name, env) else None
    rows, skipped = [], []
    for item in kept or []:
        if not item.get("path") or not is_voice(item.get("content_type")):
            continue
        ident = "sms:" + str(entry.get("id") or "unknown")
        if ear is None:
            skipped.append({"path": item["path"], "why": REFUSED["no-ear"]})
            continue
        ok, said = transcribe(item["path"], ear, env, run)
        row = {"call": ident, "source": "message", "message": entry.get("id"),
               "at": int(now or time.time()), "ear": ear,
               "model": said.get("model") if ok else (EARS.get(ear) or {}).get("model"),
               "audio": item["path"], "audio_hash": item.get("sha256"),
               "text": said.get("text") if ok else None, "segments": [],
               "status": "read" if ok else "pending"}
        if ok:
            row["means"] = "the words of a voice note, from the ear named here"
        else:
            row["why"] = said
            row["means"] = "a voice note was kept and the ear did not answer yet; catch-up retries it"
        rows.append(row)
        append(row, path)
    return {"rows": rows, "skipped": skipped, "ear": ear,
            "means": (f"{len(rows)} voice note(s) read by {ear}" if rows else
                      "no voice note among the kept files, or no ear to read one")}


def catch_up(path=None, env=None, run=None):
    """every voice note whose ear did not answer, tried again. a pending row is a debt, not a loss."""
    env = env if env is not None else os.environ
    ear = ear_name(env)
    if ready(ear, env):
        return {"retried": 0, "read": 0, "why": REFUSED["no-ear"]}
    rows = read(path)
    retried = read_ok = 0
    for row in rows:
        if row.get("status") != "pending" or not row.get("audio"):
            continue
        retried += 1
        ok, said = transcribe(row["audio"], ear, env, run)
        if ok:
            row.update({"status": "read", "text": said.get("text"), "ear": ear,
                        "model": said.get("model")})
            row.pop("why", None)
            read_ok += 1
    if retried:
        rewrite(rows, path)
    return {"retried": retried, "read": read_ok, "ear": ear}


def rewrite(rows, path=None):
    """the one place rows are rewritten in place, because catch-up answers a row rather than adding one."""
    target = Path(str(path)) if path else store_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def explain(rows=None):
    rows = rows if rows is not None else read()
    if not rows:
        return ("no transcripts are stored. `heyphony transcript add --audio file.wav --call <id>` is the "
                "only way a row appears, and it needs an ear and a rail that said the call was recorded")
    calls = len({row.get("call") for row in rows})
    return (f"{len(rows)} transcript row(s) across {calls} call(s), kept for {retention_days()} days; "
            "the audio is not in this store, only its path and a hash")
