"""run the heyphony suite in a clean tenki.cloud sandbox: the branch, nothing preinstalled, no state."""
import os
import sys

import tenki

REPO = "https://github.com/tinkrland/heyphony.git"
BRANCH = "barring"
TOKEN = os.environ.get("GITHUB_TOKEN_7") or os.environ.get("GITHUB_TOKEN_6") or ""


def text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value or ""


def main():
    client = tenki.Client(api_key=os.environ["TENKI_API_KEY"])
    sandbox = client.create(name="heyphony-clean-test", wait=True, timeout=300)
    print("sandbox:", sandbox.id, sandbox.state, flush=True)

    def sh(command, timeout=900):
        result = sandbox.exec(["bash", "-lc", command], timeout=timeout)
        return result.exit_code, text(getattr(result, "stdout", None)) + text(getattr(result, "stderr", None))

    code, out = sh("python3 -V; git --version | head -1; nproc; free -m | head -2")
    print("== host\n" + out.strip(), flush=True)

    url = REPO.replace("https://", f"https://x-access-token:{TOKEN}@") if TOKEN else REPO
    code, out = sh(f"cd ~ && git clone --quiet --branch {BRANCH} {url} heyphony 2>&1 | tail -3; "
                   f"cd heyphony && git log --oneline -1 && git status --short | wc -l")
    print("== clone\n" + out.strip(), flush=True)

    print("== the suite, clean clone", flush=True)
    code, out = sh("cd ~/heyphony && python3 -B tests/selftest.py 2>&1 | tail -4", timeout=1800)
    print(f"rc={code}\n{out.strip()}", flush=True)

    print("== the suite again, with a hostile policy in this host's own config", flush=True)
    hostile = (
        "mkdir -p ~/.config/heyphony && "
        "printf '%s' '{\"classes\":[\"by_type\",\"all_incoming\"],\"block_types\":[\"mobile\"],"
        "\"block_virtual\":true,\"block_numbers\":[\"+447700900123\"],\"allow_listed\":true,\"home\":\"GB\"}' "
        "> ~/.config/heyphony/barring.json && "
        "printf '%s' '{\"on\":true,\"direction\":\"incoming\",\"numbers\":[\"+15550000002\"]}' "
        "> ~/.config/heyphony/fdn.json && "
        "cd ~/heyphony && python3 -B tests/selftest.py 2>&1 | tail -3")
    code, out = sh(hostile, timeout=1800)
    print(f"rc={code}\n{out.strip()}", flush=True)

    print("== what the three services answer on a fresh host", flush=True)
    code, out = sh("cd ~/heyphony && ./bin/heyphony fdn | head -5 && ./bin/heyphony bar check +447700900123 | "
                   "python3 -c 'import sys,json; d=json.load(sys.stdin); print(\"bar check:\", d[\"blocked\"], d[\"class\"], \"|\", d[\"line_type\"][\"line_type\"])' && "
                   "./bin/heyphony waiting plan wait | python3 -c 'import sys,json; d=json.load(sys.stdin); print(\"waiting:\", d[\"baresip\"], d[\"sip\"])' && "
                   "./bin/heyphony lookup +447700900123 | python3 -c 'import sys,json; d=json.load(sys.stdin)[\"line\"][\"line_type\"]; print(\"type:\", d[\"line_type\"], d[\"citation\"][:44])'")
    print(f"rc={code}\n{out.strip()}", flush=True)

    print("== tree after a run", flush=True)
    code, out = sh("cd ~/heyphony && git status --short | wc -l")
    print("changed files:", out.strip(), flush=True)
    print("SANDBOX", sandbox.id)


if __name__ == "__main__":
    sys.exit(main())
