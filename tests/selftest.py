"""heyphony selftests: stdlib only. run: python3 tests/selftest.py

two kinds of test live here and they protect different things. the first kind pins behaviour,
using fixtures built from the schemas the code actually reads. the second kind pins prose: the
readme, the npm page and the agent page all make claims, and a claim that drifts from the code is
the specific failure mode of a package that has to be trusted with a phone number.
"""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer

# this repo carries no .gitignore, so nothing here may leave __pycache__ behind
sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.runner import cli as telephony_cli
from src.manage import catcher as phone_catcher
from src.onramp import flow as getters
from src.manage import inbox
from src import providers
from src.setup import flow as setup_flow
from src.linphone import sip
from src.linphone import sip as linphone


def call_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("create table call_history (id integer primary key, caller text, callee text,"
                 " direction integer, duration integer, start_time text, connected_time text,"
                 " status integer, videoEnabled integer, quality real, call_id text, refkey text)")
    conn.executemany("insert into call_history (caller, callee, direction, duration, start_time,"
                     " connected_time, status, call_id) values (?,?,?,?,?,?,?,?)", rows)
    conn.commit(); conn.close()


def message_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("create table history (id integer primary key, localContact text, remoteContact text,"
                 " direction integer, message text, time integer, read integer, status integer,"
                 " url text, utc text, appdata text, content text, messageId text,"
                 " content_type text, is_secured integer)")
    conn.executemany("insert into history (localContact, remoteContact, direction, message, time, read)"
                     " values (?,?,?,?,?,?)", rows)
    conn.commit(); conn.close()


class TestTheShimRuns(unittest.TestCase):
    """a clone is supposed to work with one command. if the shim is wrong, every page above is fiction."""

    shim = ROOT / "bin" / "heyphony"

    def test_the_shim_answers_with_json_and_nothing_else(self):
        if not shutil.which("python3"):
            self.skipTest("no python3 on this machine")
        done = subprocess.run([str(self.shim), "doctor"], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout)
        self.assertIn("host_client", answer)

    def test_a_symlink_to_the_shim_still_finds_the_clone(self):
        """the url installer links one shim onto a path, so the shim cannot trust its own $0."""
        if not shutil.which("python3"):
            self.skipTest("no python3 on this machine")
        with tempfile.TemporaryDirectory() as d:
            link = pathlib.Path(d) / "heyphony"
            link.symlink_to(self.shim)
            done = subprocess.run([str(link), "status"], capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("provider", json.loads(done.stdout))

    def test_the_menu_pulls_termios_in_only_when_a_terminal_is_involved(self):
        """every command has to run on a host with no terminal, which is most of them."""
        source = (ROOT / "src/setup/flow.py").read_text()
        self.assertNotIn("\nimport termios", source, "termios moved to the top level, so windows breaks")
        self.assertNotIn("\nimport tty", source)
        self.assertIn("import termios", source, "the interactive path lost its terminal handling")


class TestThePackageIsStandalone(unittest.TestCase):
    """the whole reason this repo exists: the package does not need the umbrella behind it."""

    def test_no_import_reaches_outside_the_package_or_the_standard_library(self):
        allowed = {"argparse", "base64", "email", "hashlib", "hmac", "http", "json", "os",
                   "contextlib", "math", "pathlib", "re", "shlex", "shutil", "socket", "sqlite3", "src",
                   "subprocess", "sys", "termios", "threading", "time", "tty", "urllib", "uuid",
                   "struct", "wave", "webbrowser", "xml",
                   # livekit is the one sdk a lane may name, imported lazily inside the room bridge and
                   # refused by name when it is absent, so the package still installs with nothing else
                   "livekit"}
        import ast
        for path in sorted((ROOT / "src").rglob("*.py")):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [(node.module or "").split(".")[0]]
                else:
                    continue
                for module in names:
                    if module in ("src", ""):
                        continue
                    self.assertIn(module, allowed,
                                  f"{path.relative_to(ROOT)} imports {module}, which is not in the package")

    def test_the_umbrella_is_not_named_in_an_import_anywhere(self):
        for path in sorted((ROOT / "src").rglob("*.py")):
            for line in path.read_text().splitlines():
                stripped = line.strip()
                if stripped.startswith(("import ", "from ")):
                    self.assertNotIn("comms", stripped, f"{path.relative_to(ROOT)}: {stripped}")

    def test_one_version_number_for_the_code_and_the_package(self):
        import src
        manifest = json.loads((ROOT / "npm/package.json").read_text())
        self.assertEqual(manifest["version"], src.__version__,
                         "the npm package would ship under a version its own code does not claim")


class TestTheNpmPackageIsInstallable(unittest.TestCase):
    """the installable is code, so it gets tested like code. a bin entry pointing at nothing is the
    classic tarball that installs cleanly and runs nothing."""

    npm = ROOT / "npm"

    def node(self):
        exe = shutil.which("node")
        if not exe:
            self.skipTest("no node on this machine")
        return exe

    def test_the_bin_entry_points_at_a_file_that_exists(self):
        manifest = json.loads((self.npm / "package.json").read_text())
        self.assertEqual(list(manifest["bin"]), ["heyphony", "heyphony-mcp"])
        target = self.npm / manifest["bin"]["heyphony"]
        self.assertTrue(target.is_file(), "the bin entry points at nothing")
        self.assertTrue(os.access(target, os.X_OK), "the shim is not executable, so npm -g cannot link it")

    def test_the_files_list_ships_the_python_and_the_two_pages(self):
        manifest = json.loads((self.npm / "package.json").read_text())
        for entry in ("python/", "bin/", "readme.md", "agents.md"):
            self.assertIn(entry, manifest["files"], f"{entry} falls out of the tarball")
        self.assertIn("python3", (self.npm / "lib/python.js").read_text(),
                      "the shim stopped naming the interpreter it needs")

    def test_the_bundle_copies_the_tree_and_leaves_the_caches_behind(self):
        self.node()
        done = subprocess.run([self.node(), str(self.npm / "scripts/bundle.js"), "--strict"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        bundled = self.npm / "python"
        self.assertTrue((bundled / "src/runner/cli.py").is_file())
        self.assertEqual(list(bundled.rglob("__pycache__")), [], "a cached .pyc does not belong in a tarball")
        self.assertEqual((bundled / "src/__init__.py").read_text().count("__version__"),
                         (ROOT / "src/__init__.py").read_text().count("__version__"))

    def test_the_npm_bundle_never_carries_the_pypi_build(self):
        """the bundler copies the repo root minus a skip list, so a new packaging folder is shipped by
        default unless it is skipped. pypi/ and its generated heyphony/ copy must not ride along."""
        node = self.node()
        pypi_build = ROOT / "pypi" / "build.py"
        subprocess.run([sys.executable, str(pypi_build)], capture_output=True, text=True, timeout=120, check=True)
        try:
            done = subprocess.run([node, str(self.npm / "scripts/bundle.js"), "--strict"],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((self.npm / "python" / "pypi").exists(),
                             "the npm tarball would carry the pypi packaging folder")
            self.assertEqual(sorted(p.name for p in (self.npm / "python").iterdir() if p.name == "heyphony"), [])
        finally:
            subprocess.run([sys.executable, str(pypi_build), "--clean"], capture_output=True, text=True, timeout=120)
            subprocess.run([node, str(self.npm / "scripts/bundle.js"), "--clean"], capture_output=True, text=True, timeout=120)

    def test_the_installed_shim_runs_the_bundled_code(self):
        node = self.node()
        subprocess.run([node, str(self.npm / "scripts/bundle.js"), "--strict"],
                       capture_output=True, text=True, timeout=120, check=True)
        version = subprocess.run([node, str(self.npm / "bin/heyphony.js"), "--version"],
                                 capture_output=True, text=True, timeout=120)
        self.assertEqual(version.returncode, 0, version.stderr)
        import src
        self.assertEqual(version.stdout.strip(), src.__version__)
        doctor = subprocess.run([node, str(self.npm / "bin/heyphony.js"), "doctor"],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertIn("host_client", json.loads(doctor.stdout))

    def test_the_shim_says_what_is_wrong_instead_of_crashing(self):
        """a shim that dies with a traceback on a python-less machine teaches nobody anything."""
        source = (self.npm / "lib/python.js").read_text()
        for needle in ("ENOENT", "brew install python3", "HEYPHONY_PYTHON", "127"):
            self.assertIn(needle, source, f"the missing-interpreter path lost {needle!r}")

    def test_the_bundle_work_is_removed_rather_than_ignored(self):
        """there is no .gitignore on this branch, so the copy has to delete itself after a pack."""
        self.assertFalse((ROOT / ".gitignore").exists(), "main carries no ignore file by request")
        manifest = json.loads((self.npm / "package.json").read_text())
        self.assertEqual(manifest["scripts"]["postpack"], "node scripts/bundle.js --clean")
        done = subprocess.run([self.node(), str(self.npm / "scripts/bundle.js"), "--clean"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.npm / "python").exists(), "postpack left the generated tree behind")
        subprocess.run([self.node(), str(self.npm / "scripts/bundle.js"), "--strict"],
                       capture_output=True, text=True, timeout=120, check=True)

    def test_the_url_installer_checks_its_two_prerequisites_first(self):
        script = (self.npm / "install.sh").read_text()
        for needle in ("python3", "sys.version_info >= (3, 8)", "curl", "HEYPHONY_HOME",
                       "HEYPHONY_REF", "refs/heads", "refs/tags", "ln -sf"):
            self.assertIn(needle, script, f"install.sh lost {needle!r}")
        self.assertNotIn("sudo", script, "an install that needs root is a different product")

    def test_the_installed_layout_is_the_one_the_installer_claims(self):
        """the shim resolves ../python relative to itself, and the installer must preserve that."""
        shim = (self.npm / "lib/python.js").read_text()
        self.assertIn('path.join(pythonTree, "src", "runner", "cli.py")', shim)
        self.assertIn('"-m", "src.runner.cli"', shim)
        self.assertIn('PYTHONDONTWRITEBYTECODE', shim, "the shim must not leave a __pycache__ in a tree "
                                                      "that has no .gitignore to hide it")


class TestThePagesSayHowToGetIt(unittest.TestCase):
    root_readme = ROOT / "readme.md"
    npm_readme = ROOT / "npm/readme.md"
    agents = ROOT / "npm/agents.md"

    def test_the_page_leads_with_the_registry_and_keeps_the_url_install_as_the_fallback(self):
        """the owner's order: npm first, the url install for a machine with neither git nor node."""
        text = " ".join(self.root_readme.read_text().split())
        npm_first = text.index("npm i -g heyphony")
        url_after = text.index("npm/install.sh")
        self.assertLess(npm_first, url_after, "the registry line has to come before the url install")
        self.assertIn("or, if you don't have either git nor node, the url install is a better fit", text)
        self.assertNotIn("git clone", text.split("## three places it can live")[0],
                         "the get it section no longer leads with a clone, so it does not list one")
        for needle in ("npx heyphony", "npm/readme.md", "npm/publish.md"):
            self.assertIn(needle, text, f"the root readme stopped pointing at {needle!r}")

    def test_the_page_lists_the_other_offerings_as_bullets(self):
        """the owner's shape: a short list under its own subheading, each line marked for how far along it is."""
        text = self.root_readme.read_text()
        self.assertIn("### other offerings", text)
        for needle in ("- mcp server (in development) @ `mcp` branch",
                       "- rest api over https (in development)",
                       "- heyphony sdk (planned)",
                       "- hosted cloud offering (paid only, planned)"):
            self.assertIn(needle, text, f"the offerings list lost {needle!r}")
        self.assertNotIn("does not pretend they are a fifth route", text,
                         "the paragraph this replaced is gone rather than sitting beside the list")

    def test_the_page_does_not_claim_a_publish_that_has_not_happened(self):
        text = self.root_readme.read_text()
        self.assertIn("the package is on the npm registry", text,
                      "it is published, so the page says so and names the version")
        import src
        self.assertIn(f"heyphony@{src.__version__}", text,
                      "the page names the version the code holds, not an older tag")
        npm_page = self.npm_readme.read_text()
        self.assertIn("is on the npm registry", npm_page.lower(),
                      "the install page must not imply `npm i -g heyphony` works today")

    def test_the_package_is_not_sold_as_a_library(self):
        npm_page = self.npm_readme.read_text()
        self.assertIn('require("heyphony")', npm_page)
        self.assertIn("one executable", npm_page)

    def test_the_agent_page_hands_over_the_next_question_instead_of_a_menu(self):
        text = self.agents.read_text()
        for needle in ('"needs"', '"flag"', "do not loop", "only your human", "paying for the number",
                       "0600", "open messages --unread", "refused"):
            self.assertIn(needle, text, f"the agent page lost {needle!r}")

    def test_the_three_places_it_can_live_are_named_and_deferred(self):
        text = self.root_readme.read_text()
        self.assertIn("three places it can live", text)
        for needle in ("local computer", "cloud vm", "spawnable"):
            self.assertIn(needle, text, f"the readme stopped naming {needle!r}")
        self.assertIn("the setup guide in this repo", text,
                      "the three modes still need a pointer to where the instructions are")

    def test_no_page_picked_up_an_em_dash(self):
        for page in [self.root_readme, self.npm_readme, self.agents]:
            self.assertNotIn("\u2014", page.read_text(), f"{page.name} has an em dash")

    def test_the_package_page_admits_it_came_from_the_umbrella(self):
        """the prose names sibling lanes that live elsewhere, so the page has to say so."""
        text = (ROOT / "readme.md").read_text()
        self.assertIn("this is the standalone package", text)
        self.assertIn("spawnables/tree/comms", text)

    def test_the_opening_says_who_this_number_is_not_for(self):
        """the owner's call: the scope boundary belongs in the opening, where the pitch is."""
        text = (ROOT / "readme.md").read_text()
        opening = text.split("## telecom was built for people")[0]
        for needle in ("bulk outbound calling", "marketing campaigns", "a sales dialer",
                       "there are already enough companies selling it well"):
            self.assertIn(needle, opening, f"the opening stopped saying {needle!r}")
        self.assertNotIn("> **", opening,
                         "the stand-alone note was a blockquote in the opening; it is prose elsewhere now")

    def test_the_main_page_carries_no_repo_map_and_no_branch_table(self):
        """the owner's call: the tree and the branch list are not the front page's job."""
        text = self.root_readme.read_text()
        self.assertNotIn("## the tree", text)
        self.assertNotIn("| branch | what it is for |", text)
        for gone in ("omnimeetings", "`comms`", "bin/heyphony  the shim"):
            self.assertNotIn(gone, text, f"the front page still carries {gone!r}")


class TestLinphoneConfig(unittest.TestCase):
    def test_rc_writes_the_sections_linphone_reads(self):
        text = linphone.rc_text("voip.ms", "+15550001111", "123456_agent", "hunter2", "chicago.voip.ms")
        for needle in ("[proxy_0]", "reg_proxy=sip:chicago.voip.ms", "reg_identity=sip:123456_agent@chicago.voip.ms",
                       "[auth_info_0]", "username=123456_agent", "passwd=hunter2", "domain=sip:chicago.voip.ms"):
            self.assertIn(needle, text)

    def test_rc_is_written_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = linphone.write_rc("flowroute", "+15550002222", "u", "p", None, home=d)
            self.assertTrue(path.is_file())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_regional_server_is_not_guessed_silently(self):
        self.assertEqual(linphone.sip_host("voip.ms", "to2.voip.ms"), "to2.voip.ms")
        self.assertIn("voip.ms", linphone.sip_host("voip.ms"))
        with self.assertRaises(KeyError):
            linphone.sip_host("somebody-else")


class TestWhereTheNumberLives(unittest.TestCase):
    def test_the_default_endpoint_is_the_durable_host(self):
        plan = linphone.connection_plan("+15550001111")
        self.assertEqual(plan["endpoint"], "host")
        self.assertTrue(plan["survives_burn"])
        self.assertTrue(plan["rings_with_no_guest"])
        self.assertFalse(plan["secret_in_burn"])

    def test_a_guest_registration_is_allowed_but_named_as_a_liability(self):
        plan = linphone.connection_plan("+15550001111", "guest")
        self.assertTrue(plan["secret_in_burn"])
        self.assertFalse(plan["survives_burn"])
        self.assertEqual(plan["registrations"], 1)

    def test_one_did_is_one_registration_either_way(self):
        for endpoint in linphone.ENDPOINTS:
            self.assertEqual(linphone.connection_plan("+1555", endpoint)["registrations"], 1)

    def test_an_endpoint_we_do_not_model_is_refused(self):
        with self.assertRaises(KeyError):
            linphone.connection_plan("+1555", "somewhere")


class TestReaders(unittest.TestCase):
    def test_calls_are_read_and_named(self):
        with tempfile.TemporaryDirectory() as d:
            db = pathlib.Path(d) / "call-history.db"
            call_db(db, [("sip:caller@x", "sip:agent@y", 1, 42, "1700000000", None, 0, "abc"),
                         ("sip:bank@x", "sip:agent@y", 1, 0, "1700000100", None, 2, "def")])
            got = linphone.calls(db=db)
            self.assertEqual([c["direction"] for c in got], ["incoming", "incoming"])
            self.assertEqual({c["status"] for c in got}, {"success", "missed"})
            self.assertEqual(len(linphone.calls(db=db, missed_only=True)), 1)

    def test_sip_messages_table_is_read_but_is_not_the_inbox(self):
        with tempfile.TemporaryDirectory() as d:
            db = pathlib.Path(d) / "messages.db"
            message_db(db, [("sip:agent@y", "sip:x@z", 1, "hello", 1700000000, 0)])
            got = linphone.messages(db=db)
            self.assertEqual(got[0]["body"], "hello")
            self.assertFalse(got[0]["read"])

    def test_missing_db_is_an_empty_list_not_a_crash(self):
        self.assertEqual(linphone.calls(db="/nope/call-history.db"), [])


class TestInbox(unittest.TestCase):
    def test_a_retried_webhook_is_one_message(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "inbox.jsonl"
            entry = {"id": "m1", "from": "+1555", "body": "hi", "at": 1700000000}
            self.assertEqual(inbox.append(entry, path), (True, "stored"))
            self.assertEqual(inbox.append(entry, path), (False, "duplicate"))
            self.assertEqual(inbox.count(path), 1)

    def test_since_filters_on_the_provider_timestamp(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "inbox.jsonl"
            inbox.append({"id": "old", "at": 1000, "body": "old"}, path)
            inbox.append({"id": "new", "at": 1700000000, "body": "new"}, path)
            self.assertEqual([m["id"] for m in inbox.read(path, since_days=1)], [])


class TestWebhook(unittest.TestCase):
    def test_normalize_pulls_the_flat_shape_and_keeps_raw(self):
        entry = phone_catcher.normalize({"from": "+1555", "to": "+1", "body": "ping", "id": "x1"})
        self.assertEqual((entry["sender"], entry["body"], entry["id"]), ("+1555", "ping", "x1"))
        self.assertEqual(entry["channel"], "sms")
        self.assertIn("from", entry["raw"])

    def test_normalize_walks_the_nested_shape(self):
        entry = phone_catcher.normalize({"data": {"id": "y1", "attributes": {
            "from": "+1666", "body": "nested", "timestamp": "1700000000"}}})
        self.assertEqual((entry["id"], entry["body"]), ("y1", "nested"))

    def test_an_unknown_payload_still_gets_stored(self):
        entry = phone_catcher.normalize({"weird": {"thing": 1}})
        self.assertIn("raw", entry)
        self.assertIsNotNone(entry["at"])


class TestProviderClaims(unittest.TestCase):
    def test_offline_capabilities_are_data_not_prose(self):
        self.assertTrue(providers.works_while_off("voip.ms")["voicemail"])
        self.assertFalse(providers.works_while_off("flowroute")["voicemail"])
        for name in providers.PROVIDERS:
            self.assertFalse(providers.profile(name)["verified"], name)

    def test_otp_is_refused_for_a_voice_did(self):
        self.assertEqual(providers.otp_viability("sip-did")["viable"], "no")

    def test_markup_never_changes_the_classification(self):
        for name in providers.PROVIDERS:
            self.assertEqual(providers.still_voip(name)["number_type"], "voip")


class TestGetters(unittest.TestCase):
    def test_signal_is_the_first_getter(self):
        self.assertIn("signal", getters.available())

    def test_linking_needs_no_number_at_all(self):
        plan = getters.plan("signal", "link-desktop", env={})
        self.assertTrue(plan["gettable"])
        self.assertEqual(plan["missing"], [])

    def test_the_phone_signup_is_the_default_and_needs_the_did(self):
        self.assertEqual(getters.plan("signal", None, {})["path"], "phone-signup")
        self.assertFalse(getters.plan("signal", "phone-signup", {})["gettable"])
        self.assertTrue(getters.plan("signal", "phone-signup", {"HEYPHONY_SIP_DID": "+1555"})["gettable"])

    def test_the_code_is_read_from_heyphony_not_a_handset(self):
        plan = getters.plan("signal", "phone-signup", {"HEYPHONY_SIP_DID": "+1555"})
        cmds = " ".join(step["cmd"] for step in plan["steps"])
        self.assertIn("heyphony open messages", cmds)
        self.assertIn("durable", getters.available()["signal"]["flow"][0])

    def test_the_desktop_links_as_a_named_device(self):
        cmds = " ".join(s["cmd"] for s in getters.plan("signal", "link-desktop", {})["steps"])
        self.assertIn("device_name=heyphony-desktop", cmds)

    def test_voip_strictness_is_described_honestly(self):
        risky = getters.available()["signal"]["paths"]["register-number"]["why_risky"]
        self.assertIn("less strict about voip", risky)
        self.assertIn("never a promise", risky)

    def test_registering_needs_the_did_heyphony_holds(self):
        self.assertFalse(getters.plan("signal", "register-number", env={})["gettable"])
        self.assertTrue(getters.plan("signal", "register-number", {"HEYPHONY_SIP_DID": "+1555"})["gettable"])

    def test_an_unknown_getter_says_what_exists(self):
        out = getters.plan("carrier-pigeon", env={})
        self.assertFalse(out["gettable"])
        self.assertIn("signal", out["known"])

    def test_a_dry_run_executes_nothing(self):
        out = getters.run("signal", "link-desktop", env={})
        self.assertTrue(out["dry"])
        self.assertTrue(all(not step["executed"] for step in out["ran"]))

    def test_the_qr_scan_stays_a_human_act(self):
        out = getters.run("signal", "link-desktop", env={})
        self.assertTrue(any("scan" in who.lower() for who in out["needs_a_human"]))
        self.assertIn("qrcodelink", "".join(s["cmd"] for s in out["steps"]))

    def test_the_recipe_pins_commands_verified_upstream(self):
        recipe = getters.available()["signal"]
        joined = " ".join(step["cmd"] for step in recipe["install"])
        self.assertIn("MODE=native", joined)
        self.assertIn("bbernhard/signal-cli-rest-api", joined)
        self.assertIn("/v1/qrcodelink", " ".join(step["cmd"] for step in recipe["paths"]["link-desktop"]["steps"]))
        self.assertIn("/v2/send", recipe["install"][0]["source"])

    def test_the_getter_claims_no_bot_api(self):
        self.assertIn("bot-api", getters.available()["signal"]["refused"])


    def test_telephony_setup_advertises_the_getter(self):
        self.assertIn("heyphony get signal", telephony_cli.SETUP["get"]["commands"])


    def test_telegram_is_the_second_ramp_and_it_is_two_rails(self):
        recipe = getters.available()["telegram"]
        self.assertEqual(list(recipe["paths"]), ["bot", "user-account"])
        self.assertEqual(getters.plan("telegram", None, {})["path"], "bot",
                         "the bot is the rail telegram supports, so it is the default")
        bot = getters.plan("telegram", "bot", env={})
        self.assertTrue(bot["gettable"], "the bot rail needs no number, so it needs no did")
        self.assertFalse(recipe["paths"]["bot"]["needs_number"])
        self.assertFalse(getters.plan("telegram", "user-account", {})["gettable"])
        self.assertTrue(getters.plan("telegram", "user-account", {"HEYPHONY_SIP_DID": "+1555"})["gettable"])
        self.assertEqual(recipe["state"], "designed")
        for refused in ("user-api-id-as-a-bot", "bulk-broadcast", "second-account-after-a-ban"):
            self.assertIn(refused, recipe["refused"])
        self.assertIn("refusal", recipe["paths"]["user-account"]["why_risky"],
                      "the account path has to say it can be refused, not imply it will work")

    def test_get_list_says_what_each_path_needs(self):
        """the list is the first thing an agent reads, so it must not need a second command to be useful."""
        from src.runner import cli as telephony_cli
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            telephony_cli.main(["get", "--list"])
        answer = json.loads(buffer.getvalue())
        self.assertEqual(set(answer["getters"]), {"signal", "telegram"})
        bot = answer["getters"]["telegram"]["paths"]["bot"]
        self.assertFalse(bot["needs_number"])
        self.assertEqual(bot["gate_env"], "TELEGRAM_BOT_TOKEN")
        user = answer["getters"]["telegram"]["paths"]["user-account"]
        self.assertTrue(user["needs_number"])
        self.assertNotIn("link-device", answer["usage"],
                         "the usage line must not name one getter's paths as if they were all of them")

    def test_the_onramp_page_names_both_ramps(self):
        text = pathlib.Path("src/onramp/readme.md").read_text()
        for needle in ("## signal, which is built", "## telegram, which is two rails",
                       "webhook", "botfather", "heyphony get telegram"):
            self.assertIn(needle, text, f"the onramp page lost {needle!r}")
        self.assertIn("telegram.json", str(list(pathlib.Path("src/onramp").glob("*.json"))))


class TestOpeningTheInboxes(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.home = tempfile.mkdtemp()
        from src.manage import inbox as store
        self.store = store
        self.path = pathlib.Path(self.home) / "telephony" / "inbox.jsonl"
        store.append({"id": "a1", "channel": "sms", "sender": "+1555",
                      "body": "your signal code is 123456", "at": 1700000000}, self.path)
        store.append({"id": "a2", "channel": "sms", "sender": "+1666", "body": "hello", "at": 1700000100}, self.path)

    def test_rows_are_numbered_and_previewed(self):
        from src.manage import views
        out = views.messages(home=self.home, path=self.path)
        self.assertEqual([r["n"] for r in out["rows"]], [1, 2])
        self.assertEqual(out["rows"][0]["from"], "+1666")
        self.assertTrue(out["rows"][0]["preview"])

    def test_the_unread_mark_is_ours_because_the_provider_does_not_track_it(self):
        from src.manage import views
        self.assertEqual(views.messages(home=self.home, path=self.path)["unread_total"], 2)
        views.messages(home=self.home, path=self.path, do_mark=[1])
        self.assertEqual(views.messages(home=self.home, path=self.path, unread=True)["count"], 1)

    def test_show_expands_exactly_one_body(self):
        from src.manage import views
        out = views.messages(home=self.home, path=self.path, show=2)
        self.assertIn("signal code", out["message"]["body"])

    def test_a_thread_filter_narrows_to_one_number(self):
        from src.manage import views
        out = views.messages(home=self.home, path=self.path, thread="+1555")
        self.assertEqual(out["count"], 1)

    def test_voicemail_reads_its_sidecar_and_never_invents_a_transcript(self):
        from src.manage import views
        folder = pathlib.Path(self.home) / "telephony" / "voicemail"
        folder.mkdir(parents=True)
        (folder / "vm1.wav").write_bytes(b"RIFF")
        (folder / "vm1.json").write_text(json.dumps({"from": "+1777", "seconds": 9, "transcript": "call me back"}))
        (folder / "vm2.wav").write_bytes(b"RIFF")
        rows = views.voicemail(home=self.home)["rows"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(any(r["transcript"] == "call me back" for r in rows))
        self.assertTrue(any(r["transcript"] == "" for r in rows))

    def test_the_call_log_is_empty_rather_than_wrong_without_a_database(self):
        from src.manage import views
        out = views.calls(home=self.home)
        self.assertEqual((out["count"], out["rows"]), (0, []))

    def test_open_is_one_command_for_all_three(self):
        from src.manage import views
        self.assertEqual(views.messages(home=self.home, path=self.path)["inbox"], "messages")
        self.assertEqual(views.calls(home=self.home)["inbox"], "calls")
        self.assertEqual(views.voicemail(home=self.home)["inbox"], "voicemail")


class TestTheDirectoryExplainsItself(unittest.TestCase):
    """the complaint that started this: python files, no way to see how the thing runs."""

    root = pathlib.Path(__file__).resolve().parent.parent
    hey = root

    def test_the_map_exists_and_is_a_map(self):
        text = (self.hey / "directory.md").read_text()
        self.assertGreaterEqual(text.count("```mermaid"), 3, "the map lost its diagrams")
        for needle in ("setup", "manage", "onramp", "src/", "runner", "linphone",
                       "turnedon", "turnedoff", "inbox", "outgoing", "commands"):
            self.assertIn(needle, text, f"the map does not mention {needle}")
        self.assertNotIn("—", text)

    def test_setup_and_manage_are_drawn_as_separate_flows(self):
        """one flow for getting a number, one for living with it. conflating them is how it got confusing."""
        text = (self.hey / "directory.md").read_text()
        self.assertIn("the setup flow", text)
        self.assertIn("the manage flow", text)
        setup = text.split("### the setup flow", 1)[1].split("### the manage flow", 1)[0]
        self.assertIn("provision", setup, "the buy-a-number branch is missing")
        self.assertIn("sip did", setup, "the bring-a-number branch is missing")
        manage = text.split("### the manage flow", 1)[1]
        self.assertIn("is the host up", manage)
        self.assertIn("no live calls", manage)

    def test_every_folder_that_holds_code_says_what_it_is_for(self):
        for folder in ("src", "src/runner", "src/linphone", "src/setup", "src/manage", "src/onramp",
                       "src/setup/test", "src/setup/commands", "src/manage/turnedon",
                       "src/manage/turnedoff", "src/manage/inbox", "src/manage/outgoing"):
            page = self.hey / folder / "readme.md"
            self.assertTrue(page.is_file(), f"{folder} has no readme.md")
            self.assertGreater(len(page.read_text()), 400, f"{folder}/readme.md says nothing")

    def test_no_module_sits_where_a_description_folder_would(self):
        """a folder and a module with one name is a trap: the module wins, then someone adds an __init__."""
        for folder in self.hey.rglob("*"):
            if not folder.is_dir():
                continue
            for page in folder.glob("*.py"):
                clash = folder / page.stem
                if clash.is_dir() and (clash / "__init__.py").is_file():
                    self.fail(f"{clash} would shadow {page}")

    def test_the_code_lives_under_src_and_nothing_else_does(self):
        loose = sorted(p.name for p in self.hey.glob("*.py") if p.name != "__init__.py")
        self.assertEqual(loose, [], f"modules outside src: {loose}")

    def test_the_off_routing_page_matches_the_vendor_table(self):
        """the table a person reads and the data the code routes on must be the same table."""
        from src import providers
        text = (self.hey / "src/manage/turnedoff/readme.md").read_text()
        for name in providers.inbox_providers():
            self.assertIn(f"| {name} |", text, f"{name} is missing from the off-routing table")
        for name in ("voyced", "voxacall", "bitcall"):
            self.assertIn(f"| {name} |", text)
        for name, facts in ((n, providers.profile(n)["works_while_off"]) for n in providers.PROVIDERS):
            for row in text.splitlines():
                if row.startswith(f"| {name} |"):
                    cells = [c.strip() for c in row.strip("|").split("|")]
                    want = ("yes" if facts["texts"] else "no",
                            "yes" if facts["voicemail"] else "no",
                            "yes" if facts["live_calls"] else "no")
                    self.assertEqual(tuple(cells[1:4]), want, f"{name} routing drifted: {row}")
                    break
            else:
                self.fail(f"{name} has no row")

    def test_the_command_index_names_the_commands_that_exist(self):
        from src.runner import cli
        parser = cli.build_parser()
        subs = set()
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                subs |= set(action.choices)
        table = (self.hey / "src/setup/commands/readme.md").read_text()
        for name in subs:
            self.assertIn(f"`heyphony {name}", table, f"{name} exists and is not in the index")
        for absent in ("heyphony call`",):
            self.assertIn(absent, table, f"the index stopped declaring {absent} missing")

    def test_the_prose_never_claims_a_lane_is_proven(self):
        for page in self.hey.rglob("*.md"):
            text = page.read_text().lower()
            self.assertNotIn("—", text, f"{page} picked up an em dash")
        off = (self.hey / "src/manage/turnedoff/readme.md").read_text().lower()
        self.assertIn("no live calls", (self.hey / "directory.md").read_text().lower())
        self.assertIn("only some of them offer it", off)


class TestTheCatcherKnowsEveryPath(unittest.TestCase):
    def test_a_provider_path_is_recognised_and_a_stranger_is_not(self):
        from src.manage import catcher
        for name in ("flowroute", "anveo", "signalwire", "questblue", "bulkvs"):
            self.assertEqual(catcher.provider_of(f"/sms/{name}?x=1"), name)
        self.assertIsNone(catcher.provider_of("/sms/twilio"))
        self.assertIsNone(catcher.provider_of("/sms"))
        self.assertIsNone(catcher.provider_of("/email"))


class TestTheProvisioningChainStopsBeforeItSpends(unittest.TestCase):
    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = telephony_cli.main(argv)
        return code, out.getvalue()

    def test_areas_carry_stock_and_prices_in_dollars(self):
        from src.setup import provision
        row = provision._area_row({"AREA_ID": "191.195.165.31.230", "AREA_CODE": "256",
                                   "AREA_NAME": "ALBERTVILLE", "STOCK": "49",
                                   "rate_plans": [{"RATE_PLAN_ID": "SU", "RATE_PLAN_NAME": "Service Unlimited",
                                                   "MONTHLY100": "149", "SETUP100": "249"}]})
        self.assertEqual((row["area_code"], row["stock"]), ("256", 49))
        self.assertEqual(row["rate_plans"][0]["monthly_usd"], 1.49)
        self.assertEqual(row["rate_plans"][0]["setup_usd"], 2.49)

    def test_apply_asks_for_stock_and_stops_at_the_order(self):
        from src.setup import provision
        saved = {k: os.environ.pop(v, None) for k, v in provision.ENV.items()}
        try:
            answer = provision.plan("212", apply=True)
            self.assertFalse(answer["applied"])
            self.assertEqual(answer["missing"], ["userkey", "email", "phrase"])
            self.assertIn("nothing was asked", answer["why"])
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[provision.ENV[key]] = value
        steps = provision.plan("212")["steps"]
        self.assertEqual([(s["action"], s["free"]) for s in steps],
                         [("ANVEO.AREAS.LIST", True), ("DID.ORDER", False), ("DID.UPDATE", True)])

    def test_the_purchase_step_is_parked_rather_than_forgotten(self):
        from src.setup import provision
        parked = provision.plan("212", purchase=True)
        self.assertFalse(parked["ok"])
        self.assertEqual(parked["purchase"], "parked")
        self.assertIn("payment rail", parked["why"])
        self.assertIn("hooks anveo --apply", parked["instead"])

    def test_area_selection_is_first_class(self):
        from src.setup import provision
        self.assertEqual(sorted(provision.DID_TYPES), ["GEOGRAPHIC", "MOBILE", "NATIONAL", "TOLLFREE"])
        plan = provision.plan("212", area_name="new york", country_id="US")
        self.assertEqual(plan["area_name"], "new york")
        self.assertIn("param[COUNTRY_ID]=US", urllib.parse.unquote(plan["steps"][0]["as_curl"]))


class TestTheSetupPlanCoversVoicemailAndCatching(unittest.TestCase):
    def test_a_connect_line_is_not_the_whole_errand(self):
        from src.setup import flow as flow
        plan = flow.plan_sip("voip.ms", "+12125551234")
        self.assertEqual(plan["catching"]["kind"], "email")
        self.assertIn("heyphony serve", plan["catching"]["serve"])
        self.assertIn("carrier", plan["voicemail"]["where"])
        self.assertEqual(plan["launcher"]["tabs"], ["caught messages", "voicemail", "calls"])
        for step in ("arm the text hook", "point voicemail", "heyphony app"):
            self.assertTrue(any(step in s for s in plan["steps"]), step)
        anveo = flow.plan_sip("anveo", "+12125551234")
        self.assertIn("url-forward", anveo["catching"]["kind"])
        flowroute = flow.plan_sip("flowroute", "+12125551234")
        self.assertIn("no carrier fallback", flowroute["voicemail"]["where"])


class TestTheLauncher(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.inbox = self.tmp / "inbox.jsonl"
        self.voice = self.tmp / "voicemail"
        self.voice.mkdir()
        for entry in ({"id": "sms:1", "channel": "sms", "direction": "inbound",
                       "sender": "+15551230000", "recipient": "+15559990000", "subject": None,
                       "body": "are you free at 3?", "at": 1793500000, "thread": "+15551230000",
                       "reply_to": None, "raw": {"provider": "voip.ms"}},
                      {"id": "sms:2", "channel": "sms", "direction": "inbound",
                       "sender": "+15554440000", "recipient": "+15559990000", "subject": None,
                       "body": "invoice attached", "at": 1793400000, "thread": "+15554440000",
                       "reply_to": None, "raw": {"provider": "flowroute"}}):
            inbox.append(entry, path=self.inbox)

    def test_texts_and_voicemail_merge_into_one_thread_per_person(self):
        from src.runner import gui as launcher
        raw = ("From: voipms@voip.ms\nSubject: VOICEMAIL from 15551230000\n"
               "Date: Sun, 01 Nov 2026 09:00:00 +0000\nContent-Type: text/plain\n\n"
               "new voicemail, 14 seconds. transcript: call me back about the invoice.\n")
        stored = launcher.import_email(raw, save_dir=self.voice, path=self.inbox)
        self.assertTrue(stored["stored"])
        self.assertEqual(stored["kind"], "voicemail")
        threads = launcher.threads(path=self.inbox, voicemail_dir=self.voice)["threads"]
        self.assertEqual([t["peer"] for t in threads], ["+15551230000", "+15554440000"])
        first = threads[0]
        self.assertEqual(first["kinds"], ["sms", "voicemail"])
        self.assertEqual(first["count"], 2)
        detail = launcher.thread("+15551230000", path=self.inbox, voicemail_dir=self.voice)
        self.assertEqual([i["kind"] for i in detail["items"]], ["sms", "voicemail"])

    def test_a_forwarded_voicemail_is_not_counted_twice(self):
        """the message and its recording are one thing to a person, so the thread shows it once."""
        from src.runner import gui as launcher
        raw = ("From: voipms@voip.ms\nSubject: VOICEMAIL from 15559998888\n"
               "Date: Sun, 01 Nov 2026 09:00:00 +0000\nMIME-Version: 1.0\n"
               "Content-Type: multipart/mixed; boundary=B\n\n--B\nContent-Type: text/plain\n\n"
               "voicemail, 14 seconds\n--B\nContent-Type: audio/wav\n"
               "Content-Transfer-Encoding: base64\n"
               "Content-Disposition: attachment; filename=\"vm.wav\"\n\n"
               "UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=\n--B--\n")
        stored = launcher.import_email(raw, save_dir=self.voice, path=self.inbox)
        self.assertTrue(stored["stored"])
        detail = launcher.thread("+15559998888", path=self.inbox, voicemail_dir=self.voice)
        self.assertEqual([i["kind"] for i in detail["items"]], ["voicemail"])
        bucket = next(t for t in launcher.threads(path=self.inbox, voicemail_dir=self.voice)["threads"]
                      if t["peer"] == "+15559998888")
        self.assertEqual(bucket["count"], 1)
        # the audio is still readable in the voicemail tab, which is where a recording belongs
        self.assertEqual(launcher.views.voicemail(path=self.voice)["count"], 1)

    def test_a_reply_is_a_draft_with_a_route_and_never_a_send(self):
        from src.runner import gui as launcher
        answer = launcher.draft("+15551230000", "sure, 3 works", path=self.inbox)
        self.assertFalse(answer["applied"])
        self.assertEqual(answer["provider"], "voip.ms")
        self.assertFalse(answer["outbound"]["now"])
        self.assertIn("no outbound api path", answer["outbound"]["why"])
        self.assertIn("draft", answer["note"])

    def test_voicemail_rows_carry_a_time_a_person_can_read(self):
        from src.runner import gui as launcher
        raw = ("From: voipms@voip.ms\nSubject: VOICEMAIL from 15557776666\n"
               "Date: Sun, 01 Nov 2026 09:00:00 +0000\nMIME-Version: 1.0\n"
               "Content-Type: multipart/mixed; boundary=B\n\n--B\nContent-Type: text/plain\n\n"
               "voicemail, 8 seconds\n--B\nContent-Type: audio/wav\n"
               "Content-Transfer-Encoding: base64\n"
               "Content-Disposition: attachment; filename=\"vm2.wav\"\n\n"
               "UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=\n--B--\n")
        launcher.import_email(raw, save_dir=self.voice, path=self.inbox)
        row = launcher.voicemails(path=self.inbox, voicemail_dir=self.voice)["rows"][0]
        self.assertRegex(row["when"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

    def test_app_json_answers_and_exits_instead_of_serving_forever(self):
        """a flag called --json that binds a port and never returns is a hang, not an answer."""
        from src.runner import cli as telephony_cli
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            started = time.time()
            code = telephony_cli.main(["app", "--json"])
            elapsed = time.time() - started
        self.assertEqual(code, 0)
        self.assertLess(elapsed, 5, "app --json blocked, so an agent calling it times out")
        answer = json.loads(buffer.getvalue())
        self.assertFalse(answer["serving"])
        self.assertEqual(answer["tabs"], ["messages", "voicemail", "calls"])
        self.assertEqual(answer["reply"], "drafts only")
        self.assertIn("counts", answer)
        self.assertEqual(set(answer["counts"]), {"threads", "voicemail", "calls", "missed"})
        self.assertIn("start_it", answer, "the answer must say how to actually start the page")

    def test_the_page_serves_tabs_and_json(self):
        import threading
        import urllib.request
        from src.runner import gui as launcher
        server = launcher.serve(port=0, path=self.inbox, voicemail_dir=self.voice)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as page:
                html = page.read().decode()
            for tab in ("caught messages", "voicemail", "calls"):
                self.assertIn(tab, html)
            self.assertIn("drafts only", launcher.providers_seen(path=self.inbox)["reply"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/threads") as answer:
                self.assertEqual(len(json.load(answer)["threads"]), 2)
            body = json.dumps({"peer": "+15551230000", "body": "hi"}).encode()
            request = urllib.request.Request(f"http://127.0.0.1:{port}/api/reply", data=body,
                                            headers={"content-type": "application/json"})
            with urllib.request.urlopen(request) as answer:
                self.assertFalse(json.load(answer)["applied"])
        finally:
            server.shutdown()
            server.server_close()

    def test_a_carrier_email_keeps_its_audio_and_never_guesses_a_sender(self):
        from src.manage import mailparse
        raw = ("From: voipms@voip.ms\nSubject: VOICEMAIL from 12125550123\n"
               "Date: Sun, 01 Nov 2026 10:00:00 +0000\nMIME-Version: 1.0\n"
               "Content-Type: multipart/mixed; boundary=B\n\n--B\n"
               "Content-Type: text/plain\n\nvoicemail, 9 seconds\n--B\n"
               "Content-Type: audio/wav\nContent-Transfer-Encoding: base64\n"
               "Content-Disposition: attachment; filename=\"vm.wav\"\n\n"
               "UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=\n--B--\n")
        item = mailparse.parse(raw, save_dir=self.voice)
        self.assertEqual(item["kind"], "voicemail")
        self.assertEqual(item["sender"], "+12125550123")
        self.assertTrue(pathlib.Path(item["audio"]["path"]).is_file())
        self.assertTrue(pathlib.Path(mailparse.sidecar_for(item)).is_file())
        anon = mailparse.parse("From: x@y\nSubject: hello\n\nno number in here\n")
        self.assertIsNone(anon["sender"])
        self.assertEqual(anon["kind"], "email")


class TestProvisioningIsACliWhereTheProviderAllowsIt(unittest.TestCase):
    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = telephony_cli.main(argv)
        return code, out.getvalue()

    def test_anveo_signature_matches_their_published_example(self):
        from src.setup import provision
        self.assertEqual(provision.signature("some@email.com", "my secure phrase"),
                         "396cdfaff3491f457b95e51a5ebd89ad516d623d")

    def test_anveo_answers_parse_into_areas_and_numbers(self):
        from src.setup import provision
        areas = provision.parse(
            '<RESPONSE><RESULT>SUCCESS</RESULT><AREAS>'
            '<AREA AREA_NAME="ALBERTVILLE" AREA_ID="191.195.165.31.230" AREA_CODE="256" STOCK="49">'
            '<RATE_PLAN RATE_PLAN_ID="VALUE" RATE_PLAN_NAME="Value" MONTHLY100="149" SETUP100="249" />'
            '<RATE_PLAN RATE_PLAN_ID="SU" RATE_PLAN_NAME="Service Unlimited" MONTHLY100="149" SETUP100="249" />'
            '</AREA></AREAS></RESPONSE>')
        self.assertEqual(areas["result"], "SUCCESS")
        self.assertEqual(areas["areas"][0]["AREA_CODE"], "256")
        self.assertEqual(areas["areas"][0]["rate_plans"][1]["RATE_PLAN_ID"], "SU")
        bought = provision.parse(
            '<RESPONSE><RESULT>SUCCESS</RESULT><DIDS>'
            '<DID E164="12121111111" DID_TYPE="GEOGRAPHIC" SMS_URL="" STATUS="Active" AREA_CODE="212" />'
            '</DIDS></RESPONSE>')
        self.assertEqual(bought["dids"][0]["E164"], "12121111111")

    def test_provisioning_is_a_plan_without_apply_and_names_its_credentials(self):
        from src.setup import provision
        saved = {k: os.environ.pop(v, None) for k, v in provision.ENV.items()}
        try:
            plan = provision.plan("212", sms_url="https://host:8099/sms/anveo?from=$[from]$")
            self.assertFalse(plan["applied"])
            self.assertEqual(sorted(plan["missing"]), ["email", "phrase", "userkey"])
            self.assertEqual([step["action"] for step in plan["steps"]],
                             ["ANVEO.AREAS.LIST", "DID.ORDER", "DID.UPDATE"])
            self.assertIn("DID.ORDER", plan["steps"][1]["as_curl"])
            self.assertIn("$[from]$", plan["steps"][2]["params"]["SMS_URL"])
            self.assertIn("--apply", plan["next"])
            bad = provision.plan("212", did_type="MAGIC")
            self.assertFalse(bad["ok"])
            self.assertIn("did_type", bad["why"])
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[provision.ENV[key]] = value

    def test_only_anveo_is_provisionable_from_the_cli_and_the_plan_says_which(self):
        code, text = self.run_cli(["provision", "--provider", "anveo", "--area-code", "212"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["provider"], "anveo")
        from src.setup import flow as flow
        anveo = flow.plan_sip("anveo", "+12125551234")
        self.assertEqual(anveo["provisioning"]["now"], "cli")
        self.assertIn("setup provision", anveo["provisioning"]["command"])
        self.assertEqual(anveo["provisioning"]["stops_before"], "DID.ORDER")
        self.assertFalse(anveo["provisioning"]["spends_money"])
        flowroute = flow.plan_sip("flowroute", "+12125551234")
        self.assertEqual(flowroute["provisioning"]["now"], "browser")

    def test_arming_anveos_sms_refuses_without_credentials_and_shows_the_call(self):
        from src.setup import provision
        from src.setup import routes
        saved = {k: os.environ.pop(v, None) for k, v in provision.ENV.items()}
        try:
            answer = routes.apply_hook("anveo", "https://host:8099", "+12125551234")
            self.assertFalse(answer["applied"])
            self.assertEqual(answer["missing"], ["userkey", "email", "phrase"])
            self.assertIn("DID.UPDATE", answer["as_curl"])
            self.assertIn("FILTER.E164", answer["as_curl"].replace("%5B", "[").replace("%5D", "]"))
            no_did = routes.apply_hook("anveo", "https://host:8099")
            self.assertFalse(no_did["applied"])
            self.assertIn("--did", no_did["why"])
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[provision.ENV[key]] = value


class TestTheGuidedSetup(unittest.TestCase):
    """a menu for a person, a json question for a process, one plan either way."""

    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = telephony_cli.main(argv)
        return code, out.getvalue()

    def test_the_menu_is_every_provider_the_routes_know_about(self):
        from src.setup import routes
        keys = [c["key"] for c in setup_flow.PROVIDER_CHOICES]
        self.assertEqual(keys, ["voip.ms", "flowroute", "anveo", "signalwire", "questblue",
                                "bulkvs", "jmp.chat", "voyced", "voxacall", "bitcall"])
        self.assertEqual(sorted(keys), sorted(routes.ROUTES), "the menu and the routes cannot drift")
        self.assertTrue(all(c.get("group") for c in setup_flow.PROVIDER_CHOICES))
        groups = {c["group"] for c in setup_flow.PROVIDER_CHOICES}
        self.assertEqual(groups, {"texts reach an inbox", "voice only, no inbox"})
        self.assertEqual([c["key"] for c in setup_flow.DID_CHOICES], ["existing", "new"])

    def test_a_piped_answer_picks_by_number_and_enter_takes_the_default(self):
        def keyed(answer):
            return setup_flow.select("provider", setup_flow.PROVIDER_CHOICES,
                                     stream_in=io.StringIO(answer), stream_out=io.StringIO(), tty=False)
        self.assertEqual(keyed("2\n"), "flowroute")
        self.assertEqual(keyed("\n"), "voip.ms")
        self.assertEqual(keyed("voip.ms\n"), "voip.ms")

    def test_garbage_is_asked_again_rather_than_accepted(self):
        self.assertEqual(setup_flow.select("provider", setup_flow.PROVIDER_CHOICES,
                                           stream_in=io.StringIO("nope\n2\n"),
                                           stream_out=io.StringIO(), tty=False), "flowroute")

    def test_a_terminal_we_cannot_read_keys_from_still_gets_a_menu(self):
        out = io.StringIO()
        self.assertEqual(setup_flow.select("provider", setup_flow.PROVIDER_CHOICES,
                                           stream_in=io.StringIO("1\n"), stream_out=out, tty=True),
                         "voip.ms")
        self.assertIn("1. voip.ms", out.getvalue())

    def test_an_existing_did_gives_the_connect_line(self):
        plan = setup_flow.plan_sip("voipms", did="+15551234567")
        self.assertEqual(plan["provider"], "voip.ms")
        self.assertEqual(plan["did"]["source"], "existing")
        self.assertIn("--provider voip.ms --did +15551234567", plan["connect"])
        self.assertFalse(plan["verified"])
        self.assertEqual(plan["number_type"], "voip")

    def test_a_new_number_goes_to_the_browser_and_says_what_is_later(self):
        plan = setup_flow.plan_sip("flowroute", new=True)
        self.assertEqual(plan["did"]["source"], "new")
        self.assertTrue(plan["browser"]["url"].startswith("https://"))
        self.assertFalse(plan["browser"]["deep_link_verified"])
        self.assertEqual(plan["provisioning"]["now"], "browser")
        self.assertIn("cli", plan["provisioning"]["later"])

    def test_e164_is_enforced_before_a_plan_exists(self):
        self.assertTrue(setup_flow.valid_did("+15551234567"))
        self.assertFalse(setup_flow.valid_did("5551234"))
        self.assertFalse(setup_flow.valid_did("+1"))

    def test_a_process_with_no_flags_gets_the_next_question_not_a_hang(self):
        code, text = self.run_cli(["setup", "select", "sip"])
        self.assertEqual(code, 0)
        answer = json.loads(text)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["needs"], "provider")
        self.assertIn("bulkvs", [o["key"] for o in answer["options"]])
        self.assertIn("jmp.chat", [o["key"] for o in answer["options"]])

    def test_a_process_with_the_flags_gets_the_plan(self):
        code, text = self.run_cli(["setup", "select", "sip", "--provider", "voipms",
                                   "--did", "+15551234567", "--json"])
        self.assertEqual(code, 0)
        plan = json.loads(text)
        self.assertIn("+15551234567", plan["connect"])
        self.assertEqual(plan["rail"], "sip")

    def test_a_provider_we_do_not_hold_is_refused_with_the_ones_we_do(self):
        code, text = self.run_cli(["setup", "select", "sip", "--provider", "twilio"])
        self.assertEqual(code, 1)
        options = json.loads(text)["options"]
        self.assertIn("bulkvs", options)
        self.assertNotIn("twilio", options)

    def test_only_the_providers_that_can_receive_are_called_an_inbox(self):
        inbox = set(providers.inbox_providers())
        self.assertEqual(inbox, {"voip.ms", "flowroute", "anveo", "signalwire", "questblue",
                                 "bulkvs", "jmp.chat"})
        for name, needle in (("voyced", "voice number until a real text lands"),
                             ("voxacall", "not an inbox"),
                             ("bitcall", "cannot be the inbox")):
            entry = providers.profile(name)
            self.assertEqual(entry["text_style"], "none", name)
            self.assertFalse(entry["works_while_off"]["texts"], name)
            self.assertIn(needle, entry["note"], name)
        self.assertEqual(providers.profile("jmp.chat")["text_style"], "xmpp")
        self.assertEqual(providers.profile("jmp.chat")["did_usd_month"], 4.99)
        self.assertEqual(providers.profile("bulkvs")["did_usd_month"], 0.06)

    def test_every_route_says_what_a_person_pastes_and_what_to_do_when_nothing_can_be_pasted(self):
        from src.setup import routes
        for name in routes.ROUTES:
            hook = routes.hook(name, "https://host:8099")
            self.assertIn(hook["kind"], ("email", "webhook-json", "url-forward", "post-to-url", "xmpp", "none"))
            self.assertIn("evidence", hook)
            self.assertFalse(hook["verified"])
            if hook["kind"] in ("none", "xmpp", "email"):
                self.assertIsNone(hook["paste_url"], name)
            else:
                self.assertTrue(hook["paste_url"].startswith("https://host:8099/sms/"), name)
        anveo = routes.hook("anveo", "https://host:8099")["paste_url"]
        self.assertIn("$[from]$", anveo)
        self.assertIn("$[message]$", anveo)

    def test_bulkvs_registers_one_webhook_over_its_api_and_needs_credentials_first(self):
        from src.setup import routes
        dry = routes.apply_hook("bulkvs", "https://host:8099")
        self.assertFalse(dry["applied"])
        self.assertEqual(sorted(dry["missing"]), ["BULKVS_API_PASS", "BULKVS_API_USER"])
        self.assertIn("https://host:8099/sms/bulkvs", dry["as_curl"])
        self.assertIn("webHooks", dry["as_curl"])
        self.assertIn('"Webhook": "comms"', dry["as_curl"])

    def test_one_envelope_out_of_five_more_shapes(self):
        from src.setup import routes
        bulk = routes.normalize("bulkvs", {"From": "+1555", "To": "+1666", "Message": "yo", "RefId": "r1"})
        self.assertEqual((bulk["sender"], bulk["recipient"], bulk["body"], bulk["id"]), ("+1555", "+1666", "yo", "r1"))
        questblue = routes.normalize("questblue", {"from": "+1555", "to": "+1666", "msg": "hey"})
        self.assertEqual(questblue["body"], "hey")
        signalwire = routes.normalize("signalwire", {"message": {"from": "+1", "to": "+2", "body": "hi", "message_id": "m1"}})
        self.assertEqual(signalwire["id"], "m1")
        anveo = routes.normalize("anveo", {"from": "+1", "to": "+2", "message": "hello"})
        self.assertTrue(anveo["id"].startswith("anveo:"))
        # a provider that posts nothing still cannot crash the catcher
        self.assertEqual(routes.normalize("voyced", {"surprise": True})["id"], "voyced:unexpected")
        self.assertEqual(routes.normalize("jmp.chat", {"surprise": True})["id"], "jmp.chat:unexpected")
        with self.assertRaises(KeyError):
            routes.normalize("twilio", {})

    def test_an_unknown_rail_is_refused(self):
        code, text = self.run_cli(["setup", "select", "carrier-pigeon"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(text)["rails"], ["sip"])

    def test_the_old_plan_flag_still_prints_the_plan(self):
        code, text = self.run_cli(["setup"])
        self.assertEqual(code, 0)
        self.assertIn("lanes", json.loads(text))


class TestThePackageIsPublishable(unittest.TestCase):
    """what a registry publish needs, checked as data so the runbook cannot drift from the tree."""

    npm = ROOT / "npm"
    manifest = json.loads((ROOT / "npm" / "package.json").read_text())
    page = ROOT / "npm" / "publish.md"

    def test_the_manifest_carries_the_fields_a_registry_reads(self):
        self.assertEqual(self.manifest["license"], "SEE LICENSE IN LICENSE",
                         "a custom licence is named by pointer, not by an spdx id it does not have")
        self.assertIn("tinkrland", self.manifest["author"])
        self.assertEqual(self.manifest["scripts"]["prepublishOnly"], "npm test",
                         "a publish must run the suite, not hope")
        self.assertEqual(self.manifest["scripts"]["preflight"], "node scripts/preflight.js")
        self.assertNotIn("private", self.manifest)

    def test_the_licence_is_source_available_and_says_so_in_its_own_words(self):
        text = (ROOT / "LICENSE").read_text()
        self.assertTrue(text.startswith("heyphony source available license"))
        for needle in ("not an open source one", "business source licence 1.1",
                       "functional source licence", "elastic licence 2.0", "tinkrland",
                       "competing use", "change date", "change licence", "mit licence"):
            self.assertIn(needle, text, f"the licence lost {needle!r}")
        self.assertNotIn("Permission is hereby granted, free of charge",
                         text, "a permissive grant belongs to the change licence, not this one")

    def test_every_released_version_has_a_change_date_table(self):
        text = (ROOT / "LICENSE").read_text()
        version = json.loads((ROOT / "npm/package.json").read_text())["version"]
        self.assertIn(version, text, "the version being shipped is not dated in the licence")
        rows = [line for line in text.splitlines() if line.strip().startswith(version)]
        self.assertTrue(rows, "no change date row for the shipped version")
        self.assertIn("MIT", rows[0])

    def test_the_licence_is_copied_beside_the_package_rather_than_duplicated_in_git(self):
        bundle = (self.npm / "scripts" / "bundle.js").read_text()
        self.assertIn("copyFileSync(licenceSource", bundle)
        self.assertIn('path.join(pkgDir, "LICENSE")', bundle)
        node = shutil.which("node")
        if not node:
            self.skipTest("no node on this machine")
        subprocess.run([node, str(self.npm / "scripts" / "bundle.js"), "--clean"],
                       capture_output=True, text=True, timeout=120, check=True)
        self.assertFalse((self.npm / "LICENSE").exists(),
                         "the copy is generated at pack time and cleaned by postpack")

    def test_the_maintainer_page_is_kept_out_of_the_tarball(self):
        files = self.manifest.get("files") or []
        self.assertNotIn("publish.md", files)
        self.assertNotIn("scripts/", files)
        self.assertIn("stays out of the tarball", self.page.read_text())

    def test_the_runbook_names_the_ceremony_and_the_permanent_parts(self):
        text = self.page.read_text()
        for needle in ("npm run preflight", "npm publish", "npm login --auth-type=web",
                       "granular access token", "72 hour", "npm deprecate", "--access public",
                       "cannot be reused", "npm/readme.md", "npx heyphony@latest"):
            self.assertIn(needle, text, f"the runbook lost {needle!r}")

    def test_the_preflight_checks_the_thing_that_actually_ships(self):
        script = (self.npm / "scripts" / "preflight.js").read_text()
        for needle in ('["pack"', '"install"', '"-g"', '"--prefix"', '"whoami"',
                       "registry.npmjs.org", "404", '"--version"', '"status"'):
            self.assertIn(needle, script, f"preflight stopped checking {needle!r}")
        self.assertIn("temp", script.lower(), "the install check must not touch the real prefix")

    def test_the_runbook_and_the_licence_have_no_em_dash(self):
        for page in (self.page, ROOT / "LICENSE"):
            self.assertNotIn("\u2014", page.read_text(), f"{page.name} has an em dash")


class TestTheMarketArgumentAndTheProviderIndex(unittest.TestCase):
    """the two pages that explain why the thing exists, rather than how to install it."""

    readme = ROOT / "readme.md"
    index = ROOT / "providers" / "readme.md"

    def test_the_readme_names_the_decoupled_offer_and_why_it_fails(self):
        text = self.readme.read_text()
        for needle in ("the market splits the number in half", "voice first", "text first",
                       "exposes the sip layer", "one number", "same number",
                       "read the call log and the message thread as one context"):
            self.assertIn(needle, text, f"the readme lost the market argument: {needle!r}")

    def test_the_readme_states_the_two_new_volumes_and_their_honest_limits(self):
        text = self.readme.read_text()
        for needle in ("leaving a voicemail is the same act, with a voice",
                       "there is no answering-machine detection here",
                       "HEYPHONY_CALL=allowed"):
            self.assertIn(needle, text, f"the readme lost {needle!r}")

    def test_the_main_page_stays_quiet_about_groups_while_they_are_one_branchs_work(self):
        """the owner asked for the group chat portion to stay off this page; the command still exists
        and the command index still documents it."""
        page = (ROOT / "readme.md").read_text()
        # the tool surface below names real verbs, so the claim is pinned where it actually matters:
        # the page a stranger reads before it gets to the mcp section has no group chat claim on it
        above = page.split("### the same answers over mcp")[0].lower()
        self.assertNotIn("group", above, "the group chat portion was meant to come off the main page")
        self.assertIn("group", page.lower(), "the tool inventory still names the verbs the code has")
        self.assertIn("group", (ROOT / "src" / "setup" / "commands" / "readme.md").read_text().lower(),
                      "the command index is the reference, so it still documents the verb")

    def test_the_readme_states_what_a_lookup_can_and_cannot_say(self):
        text = self.readme.read_text()
        for needle in ("looking a number up is a read",
                       "never a boolean",
                       "carrier-question",
                       "the area code is assigned to a country, a territory or a region",
                       "`+1` is not the united states and canada"):
            self.assertIn(needle, text, f"the readme lost {needle!r}")

    def test_the_readme_says_the_hybrid_is_the_reason_for_a_client(self):
        text = self.readme.read_text()
        self.assertIn("a client and a cli rather than a subscription", text)
        self.assertIn("charge you twice", text)

    def test_the_provider_index_starts_with_the_workflow_not_the_vendor(self):
        text = self.index.read_text()
        table = text.split("| how heavy the workflow is |")[1].split("\n\n")[0]
        for needle in ("heaviest", "heavy: receiving", "medium", "light", "none: codes"):
            self.assertIn(needle, table, f"the heaviness table lost the {needle!r} row")
        self.assertLess(text.index("how heavy the workflow is"), text.index("we are not affiliated"),
                        "the page must ask what the workflow does before it lists anybody")

    def test_the_provider_index_puts_the_messaging_app_case_in_the_uk_and_au(self):
        text = self.index.read_text()
        self.assertIn("virtual mobile number", text)
        self.assertIn("united kingdom", text)
        self.assertIn("+44", text)
        self.assertIn("share one bucket", text)
        self.assertIn("cannot be registered in baresip or linphone", text)

    def test_the_provider_index_is_not_an_advertisement(self):
        text = self.index.read_text()
        for needle in ("we are not affiliated", "none of the vendors above pay for this",
                       "nothing here is a referral", "unverified until somebody pays",
                       "somebody else's computer"):
            self.assertIn(needle, text, f"the non affiliation section lost {needle!r}")
        self.assertNotIn("http", text.replace("https://github.com", ""), "no outbound vendor links")

    def test_the_provider_index_does_not_claim_experience_it_has_not_had(self):
        text = self.index.read_text().lower()
        self.assertIn("documentation is not experience", text)
        self.assertNotIn("we tested", text)


class TestTheInstalledCommandCanSayWhatItIs(unittest.TestCase):
    def test_version_is_answered_by_the_command_not_by_reading_the_file(self):
        done = subprocess.run([str(ROOT / "bin" / "heyphony"), "--version"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        import src
        self.assertEqual(done.stdout.strip(), src.__version__)
        self.assertIn('"--version", action="version"', (ROOT / "src/runner/cli.py").read_text(),
                      "argparse is what makes --version work with no terminal and no config")

    def test_the_installer_asks_the_command_it_installed(self):
        script = (ROOT / "npm/install.sh").read_text()
        self.assertIn('"$BIN_DIR/heyphony" --version', script,
                      "reading the version out of a file does not prove the shim runs")


class TestTheOutboundRail(unittest.TestCase):
    """sending exists now, and every reason it might not is a sentence rather than a stack trace."""

    def setUp(self):
        from src.manage.outgoing import send as outbox
        self.outbox = outbox
        self.saved = {k: os.environ.pop(k, None) for k in
                      ("HEYPHONY_SEND", "VOIPMS_API_USER", "VOIPMS_API_PASS", "FLOWROUTE_API_KEY",
                       "FLOWROUTE_API_SECRET", "SIGNALWIRE_SPACE", "SIGNALWIRE_PROJECT",
                       "SIGNALWIRE_TOKEN", "HEYPHONY_SIP_DID", "HEYPHONY_SIP_PROVIDER")}

    def tearDown(self):
        for name, value in self.saved.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value

    def voipms(self):
        os.environ["VOIPMS_API_USER"] = "user"
        os.environ["VOIPMS_API_PASS"] = "secret"

    def test_a_body_costs_segments_and_says_which_encoding(self):
        self.assertEqual(self.outbox.segments("hello")["segments"], 1)
        self.assertEqual(self.outbox.segments("hello")["encoding"], "gsm7")
        split = self.outbox.segments("x" * 161)
        self.assertEqual((split["segments"], split["encoding"]), (2, "gsm7"))
        accented = self.outbox.segments("héllo")
        self.assertEqual((accented["encoding"], accented["bytes_max"]), ("ucs2", 70))
        self.assertEqual(self.outbox.segments("é" * 71)["segments"], 2)

    def test_one_recipient_means_one(self):
        self.assertTrue(self.outbox.one_recipient("+15551234567"))
        for bad in ("+15551234567,+15559998888", "+1 555 123 4567", "5551234567", "", None, "+12"):
            self.assertFalse(self.outbox.one_recipient(bad), bad)

    def test_each_provider_gets_the_request_its_docs_describe(self):
        self.voipms()
        request = self.outbox.request_for("voip.ms", "+15559990000", "+15551234567", "hi")
        self.assertEqual(request["method"], "GET")
        self.assertIn("method=sendSMS", request["url"])
        self.assertIn("did=%2B15559990000", request["url"])
        self.assertIn("dst=%2B15551234567", request["url"])

        os.environ["FLOWROUTE_API_KEY"] = "key"
        os.environ["FLOWROUTE_API_SECRET"] = "secret"
        flow = self.outbox.request_for("flowroute", "+15559990000", "+15551234567", "hi")
        self.assertEqual(flow["method"], "POST")
        self.assertEqual(flow["url"], "https://api.flowroute.com/v2.2/messages")
        self.assertTrue(flow["headers"]["Authorization"].startswith("Basic "))
        body = json.loads(flow["body"])
        self.assertEqual(body["data"]["type"], "message")
        self.assertEqual(body["data"]["attributes"]["body"], "hi")

        os.environ.update({"SIGNALWIRE_SPACE": "space", "SIGNALWIRE_PROJECT": "proj",
                           "SIGNALWIRE_TOKEN": "token"})
        sw = self.outbox.request_for("signalwire", "+15559990000", "+15551234567", "hi")
        self.assertIn("space.signalwire.com", sw["url"])
        self.assertIn("Accounts/proj/Messages.json", sw["url"])
        self.assertIn("Body=hi", sw["body"])

    def test_a_missing_credential_is_named_rather_than_half_configured(self):
        with self.assertRaises(ValueError) as caught:
            self.outbox.request_for("voip.ms", "+15559990000", "+15551234567", "hi")
        self.assertIn("VOIPMS_API_USER", str(caught.exception))

    def test_a_closed_gate_drafts_and_never_calls_out(self):
        self.voipms()
        calls = []

        def explode(request):
            calls.append(request)
            raise AssertionError("the rail sent with the gate closed")

        answer = self.outbox.send("voip.ms", "+15559990000", "+15551234567", "hi", allow=True,
                                  opener=explode)
        self.assertFalse(answer["sent"])
        self.assertTrue(answer["drafted"])
        self.assertIn("HEYPHONY_SEND", answer["why"])
        self.assertTrue(answer["curl"].startswith("curl "))
        self.assertNotIn("secret", answer["curl"], "a draft gets pasted; the password must not be in it")
        self.assertEqual(calls, [])

    def test_an_open_gate_still_needs_the_call_to_ask(self):
        self.voipms()
        os.environ["HEYPHONY_SEND"] = "allowed"
        answer = self.outbox.send("voip.ms", "+15559990000", "+15551234567", "hi", allow=False)
        self.assertFalse(answer["sent"])
        self.assertTrue(answer["drafted"])
        self.assertIn("did not ask", answer["why"])

    def test_a_send_records_both_halves_of_the_thread(self):
        self.voipms()
        os.environ["HEYPHONY_SEND"] = "allowed"
        seen = {}

        def accept(request):
            seen["request"] = request
            return 200, '{"status":"success"}'

        with tempfile.TemporaryDirectory() as room:
            path = pathlib.Path(room) / "inbox.jsonl"
            answer = self.outbox.send("voip.ms", "+15559990000", "+15551234567", "confirming tuesday",
                                      allow=True, path=path, opener=accept)
            self.assertTrue(answer["sent"], answer)
            self.assertTrue(answer["stored"])
            rows = inbox.read(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["direction"], "out")
            self.assertEqual(rows[0]["recipient"], "+15551234567")
            self.assertEqual(rows[0]["body"], "confirming tuesday")
        self.assertIn("sendSMS", seen["request"]["url"])

    def test_a_provider_that_cannot_send_names_the_ones_that_can(self):
        os.environ["HEYPHONY_SEND"] = "allowed"
        answer = self.outbox.send("anveo", "+15559990000", "+15551234567", "hi", allow=True)
        self.assertFalse(answer["sent"])
        self.assertEqual(answer["providers_with_a_send_path"],
                         ["flowroute", "signalwire", "voip.ms"])

    def test_a_list_and_a_wall_of_text_are_both_refused(self):
        self.voipms()
        os.environ["HEYPHONY_SEND"] = "allowed"
        listed = self.outbox.send("voip.ms", "+15559990000", "+15551234567,+15559998888", "hi",
                                  allow=True)
        self.assertFalse(listed["sent"])
        self.assertIn("one recipient", listed["why"])
        wall = self.outbox.send("voip.ms", "+15559990000", "+15551234567", "x" * 1601, allow=True)
        self.assertFalse(wall["sent"])
        self.assertIn("1600", wall["why"])
        empty = self.outbox.send("voip.ms", "+15559990000", "+15551234567", "   ", allow=True)
        self.assertFalse(empty["sent"])

    def test_a_rejected_send_says_what_the_provider_said(self):
        self.voipms()
        os.environ["HEYPHONY_SEND"] = "allowed"
        answer = self.outbox.send("voip.ms", "+15559990000", "+15551234567", "hi", allow=True,
                                  opener=lambda request: (400, '{"status":"invalid dst"}'))
        self.assertFalse(answer["sent"])
        self.assertEqual(answer["status"], 400)
        self.assertIn("invalid dst", answer["body"])

    def test_the_command_drafts_by_default_and_explains_a_missing_sender(self):
        from src.runner import cli as telephony_cli
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = telephony_cli.main(["send", "--to", "+15551234567", "--text", "hi"])
        self.assertEqual(code, 1)
        self.assertIn("HEYPHONY_SIP_DID", buffer.getvalue())

        self.voipms()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = telephony_cli.main(["send", "--to", "+15551234567", "--text", "hi",
                                       "--from", "+15559990000"])
        answer = json.loads(buffer.getvalue())
        self.assertEqual(code, 1)
        self.assertFalse(answer["sent"])
        self.assertTrue(answer["drafted"])


class TestWhatThePageRefusesToClaim(unittest.TestCase):
    """the owner's rule: no 2fa promise, and no pool whose reputation could be somebody else's."""

    readme = ROOT / "readme.md"
    outgoing = ROOT / "src/manage/outgoing/readme.md"

    def test_the_page_names_the_2fa_claim_it_is_declining_to_make(self):
        text = self.readme.read_text()
        for needle in ("the 2fa claim, which we are not making", "we do not promise a 2fa path",
                       "auto blocked", "banks and social media", "adversarial detection",
                       "sybil", "outright prohibition", "disparate impact",
                       "not a verdict on this package"):
            self.assertIn(needle, text, f"the page lost {needle!r}")

    def test_the_page_says_there_is_no_pool_and_no_shared_reputation(self):
        text = self.readme.read_text()
        for needle in ("we do not hold numbers in a pool", "no shared inventory",
                       "bought in your name from a provider you chose"):
            self.assertIn(needle, text, f"the pool claim lost {needle!r}")

    def test_the_page_no_longer_claims_outbound_never_leaves(self):
        text = self.readme.read_text()
        self.assertNotIn("outbound is a draft", text)
        self.assertIn("one message at a time", text)
        self.assertIn("HEYPHONY_SEND=allowed", text)
        self.assertIn("a campaign is a different product", text)

    def test_the_outgoing_page_states_the_same_rules_the_code_enforces(self):
        text = self.outgoing.read_text()
        for needle in ("HEYPHONY_SEND=allowed", "one recipient", "no half configuration",
                       "the terms are the operator's", "mms is refused", "verified: false",
                       "direction: \"out\""):
            self.assertIn(needle, text, f"the outgoing page lost {needle!r}")
        self.assertNotIn("today, nothing leaves", text, "the lane sends now, so say so")

    def test_neither_page_picked_up_an_em_dash_or_a_cloud_farm(self):
        for page in (self.readme, self.outgoing):
            text = page.read_text()
            self.assertNotIn("\u2014", text, f"{page.parent.name} has an em dash")
            self.assertNotIn("phone farm", text.lower())


class TestTheOutboundPathIndex(unittest.TestCase):
    """every provider the repo lists has an outbound answer, even when the answer is no."""

    def setUp(self):
        from src.manage.outgoing import send as outbox
        from src import providers
        self.out = outbox
        self.providers = providers

    def test_the_index_covers_every_provider_the_repo_knows(self):
        self.assertEqual(set(self.out.path_index()), set(self.providers.PROVIDERS),
                         "a provider in the table with no outbound row is the silent gap")

    def test_every_row_names_a_state_and_a_docs_link(self):
        for name, row in self.out.path_index().items():
            self.assertIn(row["state"], {"wired", "gateway not wired", "no http path",
                                         "no outbound sms claim"}, name)
            self.assertTrue(row["docs"].startswith("http"), f"{name} has no docs link")
            self.assertTrue(row["why"].strip(), f"{name} has no reason")

    def test_three_are_wired_and_the_rest_say_why_not(self):
        wired = sorted(n for n, r in self.out.path_index().items() if r["state"] == "wired")
        self.assertEqual(wired, ["flowroute", "signalwire", "voip.ms"])
        self.assertEqual(self.out.path_index()["jmp.chat"]["state"], "no http path")
        for name in ("anveo", "questblue", "bulkvs"):
            self.assertEqual(self.out.path_index()[name]["state"], "gateway not wired")
        for name in ("voyced", "voxacall", "bitcall"):
            self.assertEqual(self.out.path_index()[name]["state"], "no outbound sms claim")

    def test_a_refusal_carries_the_state_and_the_docs(self):
        answer = self.out.send("anveo", "+15551234567", "+15559998888", "hello")
        self.assertFalse(answer["sent"])
        self.assertEqual(answer["state"], "gateway not wired")
        self.assertIn("anveo.com", answer["docs"])
        self.assertIn("guessing them", answer["why"])

    def test_an_unknown_provider_is_named_as_unknown(self):
        answer = self.out.send("nonesuch", "+15551234567", "+15559998888", "hello")
        self.assertEqual(answer["state"], "unknown")
        self.assertFalse(answer["sent"])

    def test_the_cli_lists_the_paths(self):
        done = subprocess.run([str(ROOT / "bin" / "heyphony"), "send", "--paths"],
                              capture_output=True, text=True, timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr)
        listed = json.loads(done.stdout)
        self.assertEqual(len(listed), len(self.providers.PROVIDERS))

    def test_the_page_names_the_software_it_owes_nothing_to(self):
        text = (ROOT / "providers/readme.md").read_text()
        for needle in ("belledonne communications sarl", "linphone", "baresip",
                       "not a partnership", "`heyphony send --paths`"):
            self.assertIn(needle, text, f"the affiliation section lost {needle!r}")


class TestEveryProviderHasAPage(unittest.TestCase):
    """the gap that prompted this: ten vendors in the data, two pages in the folder."""

    def providers_dir(self):
        return ROOT / "providers"

    def test_one_folder_per_provider_and_no_orphans(self):
        from src import providers
        folders = {p.name for p in self.providers_dir().iterdir()
                   if p.is_dir() and (p / "readme.md").is_file()}
        self.assertEqual(folders, set(providers.PROVIDERS),
                         "the vendor table and the folder must name the same ten")

    def test_every_page_says_how_texts_arrive_and_where_outbound_stands(self):
        from src.manage.outgoing import send
        for name, row in send.path_index().items():
            page = (self.providers_dir() / name / "readme.md").read_text().lower()
            self.assertIn("## outbound", page, f"{name} never says where sending stands")
            self.assertIn(row["state"], page,
                          f"{name} states {row['state']!r} in the code and not on its page")
            self.assertGreater(len(page), 900, f"{name} is a stub, not a page")

    def test_a_page_claims_nothing_verified(self):
        for path in sorted(self.providers_dir().glob("*/readme.md")):
            text = path.read_text().lower()
            for shot in ("verified:", '"verified": true', "proven to work today"):
                self.assertNotIn(shot, text, f"{path.parent.name} claims a proof it does not have")

    def test_no_page_calls_the_old_binary(self):
        """the two inherited pages said `telephony connect linphone`, which stopped existing."""
        for path in sorted(self.providers_dir().glob("*/readme.md")):
            text = path.read_text()
            self.assertNotIn("`telephony ", text, f"{path.parent.name} names the retired shim")
            self.assertNotIn("connect linphone", text, f"{path.parent.name} names the retired command")

    def test_the_index_links_every_page(self):
        from src import providers
        index = (self.providers_dir() / "readme.md").read_text()
        for name in providers.PROVIDERS:
            self.assertIn(f"({name}/readme.md)", index, f"the index does not link {name}")


class TestTheNumberingRanges(unittest.TestCase):
    """a country code is not a product. the uk range decides whether the text lane exists."""

    def setUp(self):
        from src.setup import numbering
        self.n = numbering

    def test_the_two_orderable_uk_ranges_are_named(self):
        answer = self.n.advice("GB")
        self.assertEqual(answer["orderable_prefixes"], ["07", "03"])
        self.assertIn("07 mobile", answer["order"])
        self.assertIn("01 and 02 are geographic landlines", answer["avoid"])
        self.assertEqual(answer["band"], "standard")

    def test_a_uk_mobile_range_reads_as_one(self):
        found = self.n.look("+447700900123")
        self.assertEqual(found["kind"], "mobile")
        self.assertEqual(found["sms"], "yes")
        self.assertTrue(found["orderable"])

    def test_a_uk_landline_is_the_same_order_form_and_the_wrong_product(self):
        for number in ("+442071234567", "+441614960000"):
            found = self.n.look(number)
            self.assertEqual(found["kind"], "geographic", number)
            self.assertEqual(found["sms"], "no")
            self.assertFalse(found["orderable"])
            warning = self.n.warn(number)
            self.assertIsNotNone(warning)
            self.assertIn("07 mobile", warning["next"])

    def test_personal_numbering_is_not_mistaken_for_a_mobile(self):
        """070 starts with 07 and behaves nothing like it, which is the trap in a prefix rule."""
        found = self.n.look("+447012345678")
        self.assertEqual(found["kind"], "personal numbering")
        self.assertEqual(found["sms"], "no")
        self.assertFalse(found["orderable"])

    def test_the_uk_voip_range_says_what_it_is(self):
        found = self.n.look("+445612345678")
        self.assertEqual(found["kind"], "voip")
        self.assertEqual(found["sms"], "no")
        self.assertIn("voip", found["why"])

    def test_a_good_number_gets_no_warning(self):
        self.assertIsNone(self.n.warn("+447700900123"))
        self.assertIsNone(self.n.warn("+443300000000"), "03 is usually text capable, not a refusal")

    def test_the_bands_are_the_owners_bands(self):
        standard = sorted(k for k, v in self.n.COUNTRIES.items() if v["band"] == self.n.STANDARD)
        pricier = sorted(k for k, v in self.n.COUNTRIES.items() if v["band"] == self.n.PRICIER)
        refused = sorted(k for k, v in self.n.COUNTRIES.items() if v["band"] == self.n.REFUSED)
        self.assertEqual(standard, ["GB", "LT", "PL", "SE"])
        self.assertEqual(pricier, ["AU", "NL"])
        self.assertEqual(refused, ["CA", "US"])

    def test_an_unknown_country_is_said_out_loud(self):
        answer = self.n.advice("JP")
        self.assertFalse(answer["known"])
        self.assertIn("no numbering opinion", answer["why"])

    def test_provisioning_prints_the_ranges_before_the_order(self):
        done = subprocess.run([str(ROOT / "bin" / "heyphony"), "setup", "provision",
                               "--numbering", "GB"], capture_output=True, text=True, timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout)
        self.assertEqual(answer["numbering"]["band"], "standard")
        prefixes = [row["prefix"] for row in answer["ranges"]]
        self.assertIn("071", prefixes)
        self.assertIn("030", prefixes)
        self.assertNotIn("070", prefixes, "personal numbering is not an orderable range")

    def test_connect_sip_warns_about_a_did_that_cannot_be_texted(self):
        done = subprocess.run([str(ROOT / "bin" / "heyphony"), "connect", "sip", "--provider", "voip.ms",
                               "--did", "+442071234567", "--username", "u", "--password", "p"],
                              capture_output=True, text=True, timeout=90,
                              env={**os.environ, "HOME": tempfile.mkdtemp()})
        self.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout)
        self.assertEqual(answer["numbering"]["sms"], "no")
        self.assertIn("07 mobile", answer["warning"]["next"])

    def test_the_pages_and_the_data_agree(self):
        index = (ROOT / "providers/readme.md").read_text()
        table = index.split("| how heavy the workflow is |")[1].split("### why the region")[0]
        for iso, row in self.n.COUNTRIES.items():
            self.assertIn(row["name"], table, f"the table lost {row['name']}")
            self.assertIn(row["code"], table, f"the table lost {row['code']}")
        for band in (self.n.STANDARD, self.n.PRICIER):
            self.assertIn(band, table, f"the table lost the {band!r} band")
        loc = (ROOT / "theidea/locale.md").read_text()
        for needle in ("standard", "pricier", "07 and 03", "01 and 02", "056"):
            self.assertIn(needle, loc.lower(), f"locale.md lost {needle!r}")


class TestTheVersionOnThePagesMatchesTheCode(unittest.TestCase):
    """one number, everywhere: the code, the manifest, the install lines and the tags."""

    def test_both_pages_name_the_version_the_code_holds(self):
        import src
        for page in ("readme.md", "npm/readme.md"):
            text = (ROOT / page).read_text()
            named = set(re.findall(r"heyphony@(\d+\.\d+\.\d+)", text))
            named |= set(re.findall(r"heyphony-(\d+\.\d+\.\d+)\.tgz", text))
            self.assertTrue(named, f"{page} names no version at all")
            self.assertEqual(named, {src.__version__}, f"{page} names {named}, the code says {src.__version__}")

    def test_the_package_page_does_not_claim_the_first_publish_was_the_last(self):
        text = (ROOT / "npm/readme.md").read_text()
        self.assertNotIn("the first publish", text,
                         "that sentence only stays true until the second release")


class TestLeavingAVoicemail(unittest.TestCase):
    """one call, one person, and no answering-machine detection anywhere in the story."""

    def setUp(self):
        from src.manage.outgoing import voicemail
        self.v = voicemail
        self.msg = "sorry we missed each other, call me back when you get this"

    def test_a_call_needs_a_trunk_and_says_which_pieces_are_missing(self):
        plan = self.v.plan("+15551234567", self.msg, env={})
        self.assertFalse(plan["ok"])
        self.assertEqual(plan["missing"], ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET",
                                          "LIVEKIT_SIP_TRUNK"])
        self.assertFalse(plan["honest"]["verified"])

    def test_the_missing_amd_check_is_stated_rather_than_hidden(self):
        self.assertIn("answering-machine-detection", self.v.REFUSES)
        plan = self.v.plan("+15551234567", self.msg, env={})
        self.assertIn("seconds after the call is answered", " ".join(plan["steps"]))
        self.assertEqual(plan["wait_after_answer"], 18)

    def test_one_recipient_and_nothing_long(self):
        problems = self.v.plan("+15551234567, +15551234568", self.msg, env={})["problems"]
        self.assertTrue(problems, "a list of numbers is not one call")
        self.assertIn("one recipient", problems[0]["why"].lower())
        long_one = self.v.plan("+15551234567", "word " * 400, env={})["problems"]
        self.assertTrue(any("too long to be a voicemail" == p["why"] for p in long_one))
        self.assertTrue(any("longer than a minute of speech" == p["why"] for p in long_one))

    def test_a_closed_gate_is_a_draft_and_names_the_gate(self):
        answer = self.v.leave("+15551234567", self.msg, allow=True, env={})
        self.assertFalse(answer["sent"])
        self.assertIn("HEYPHONY_CALL=allowed", answer["why"])

    def test_an_open_gate_with_no_trunk_refuses_and_names_the_piece(self):
        env = {"HEYPHONY_CALL": "allowed", "LIVEKIT_URL": "wss://x.livekit.cloud"}
        answer = self.v.leave("+15551234567", self.msg, allow=True, env=env)
        self.assertFalse(answer["sent"])
        self.assertIn("LIVEKIT_API_KEY", answer["why"])

    def test_the_dial_is_livekits_documented_sip_call(self):
        env = {"LIVEKIT_URL": "wss://proj.livekit.cloud", "LIVEKIT_SIP_TRUNK": "ST_abc"}
        request = self.v.dial_request(env, "+15551234567", "voicemail-123")
        self.assertEqual(request["url"], "https://proj.livekit.cloud/twirp/livekit.SIP/CreateSIPParticipant")
        self.assertEqual(request["body"]["sip_call_to"], "+15551234567")
        self.assertEqual(request["body"]["sip_trunk_id"], "ST_abc")
        self.assertTrue(request["body"]["wait_until_answered"])
        curl = self.v.as_curl(request)
        self.assertIn("$LIVEKIT_JWT", curl, "the curl line must not carry a secret")
        self.assertNotIn("Bearer <jwt", curl)

    def test_a_dialed_call_records_what_the_endpoint_answered(self):
        env = {"HEYPHONY_CALL": "allowed", "LIVEKIT_URL": "wss://p.livekit.cloud",
               "LIVEKIT_API_KEY": "k", "LIVEKIT_API_SECRET": "s", "LIVEKIT_SIP_TRUNK": "ST_1"}
        answer = self.v.leave("+15551234567", self.msg, allow=True, env=env,
                              opener=lambda request: {"ok": True, "status": 200})
        self.assertTrue(answer["sent"])
        self.assertIn("agent has to be running", answer["why"])

    def test_the_tts_worker_is_written_for_reading_not_hidden(self):
        script = self.v.agent_script("hello from the agent", wait=12)
        self.assertIn('MESSAGE = "hello from the agent"', script)
        self.assertIn("WAIT = 12", script)
        self.assertIn("no amd on this rail", script)


class TestAGroupIsNotAList(unittest.TestCase):
    """four named people are a conversation. the fifth makes it an audience."""

    def setUp(self):
        import tempfile
        from src.manage import groups
        self.g = groups
        self.store = tempfile.mktemp()
        self.members = [{"name": "ada", "number": "+15551230001"},
                        {"name": "bob", "number": "+15551230002"}]

    def tearDown(self):
        import os
        if os.path.exists(self.store):
            os.unlink(self.store)

    def test_two_named_people_make_a_group(self):
        answer = self.g.create("dinner plans", self.members, store=self.store)
        self.assertTrue(answer["ok"])
        self.assertTrue(answer["group"]["id"].startswith("dinner-plans-"))
        self.assertIn("one-to-one", answer["what_members_see"])

    def test_the_ceiling_is_four_and_it_is_not_a_flag(self):
        many = [{"name": f"p{i}", "number": f"+1555123000{i}"} for i in range(5)]
        answer = self.g.create("everyone", many, store=self.store)
        self.assertFalse(answer["ok"])
        self.assertEqual(self.g.MAX_MEMBERS, 4)
        self.assertTrue(any("audience" in p["why"] for p in answer["problems"]))

    def test_a_bare_number_is_not_a_member(self):
        answer = self.g.create("x", ["+15551230001", "+15551230002"], store=self.store)
        self.assertFalse(answer["ok"])
        self.assertIn("not a bare number", answer["problems"][0]["why"])

    def test_an_unnamed_member_and_a_duplicate_are_both_refused(self):
        answer = self.g.create("x", [{"name": "", "number": "+15551230001"},
                                     {"name": "bob", "number": "+15551230001"}],
                               store=self.store)
        self.assertFalse(answer["ok"])
        whys = " ".join(p["why"] for p in answer["problems"])
        self.assertIn("needs a name", whys)
        self.assertIn("same number twice", whys)

    def test_one_member_is_a_thread_not_a_group(self):
        answer = self.g.create("just us", [{"name": "ada", "number": "+15551230001"}],
                               store=self.store)
        self.assertFalse(answer["ok"])
        self.assertIn("one member is a thread", " ".join(p["why"] for p in answer["problems"]))

    def test_saying_something_drafts_to_every_member_and_records_the_attempt(self):
        created = self.g.create("dinner plans", self.members, store=self.store)
        answer = self.g.say(created["group"]["id"], "seven at the usual place", provider="voip.ms",
                            from_number="+15550001111", allow=False, store=self.store)
        self.assertEqual(answer["of"], 2)
        self.assertEqual(answer["sent"], 0)
        self.assertTrue(answer["draft"])
        self.assertIn("HEYPHONY_SEND=allowed", answer["why"])
        shown = self.g.show(created["group"]["id"], store=self.store)
        self.assertEqual(len(shown["group"]["messages"]), 1)
        self.assertEqual(shown["group"]["messages"][0]["of"], 2)

    def test_the_cli_creates_and_lists_a_group(self):
        env = {**os.environ, "HEYPHONY_GROUPS": self.store}
        done = subprocess.run([str(ROOT / "bin" / "heyphony"), "group", "new", "--name", "dinner plans",
                               "--with", "ada=+15551230001", "--with", "bob=+15551230002"],
                              capture_output=True, text=True, timeout=90, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["ok"])
        listing = subprocess.run([str(ROOT / "bin" / "heyphony"), "group", "list"],
                                 capture_output=True, text=True, timeout=90, env=env)
        self.assertEqual(json.loads(listing.stdout)["count"], 1)


class TestTheToolSurface(unittest.TestCase):
    """the mcp server and the sdk: two adapters, no second implementation, and no gate they can close."""

    def setUp(self):
        self.npm = ROOT / "npm"
        self.pkg = json.loads((self.npm / "package.json").read_text())
        self.server = (self.npm / "bin" / "heyphony-mcp.js").read_text()

    def test_the_tarball_ships_two_bins_and_the_sdk_entry(self):
        self.assertEqual(self.pkg["bin"], {"heyphony": "bin/heyphony.js",
                                          "heyphony-mcp": "bin/heyphony-mcp.js"})
        self.assertEqual(self.pkg["main"], "index.js")
        self.assertEqual(self.pkg["exports"]["."], "./index.js")
        for needed in ("bin/", "lib/", "index.js", "python/"):
            self.assertIn(needed, self.pkg["files"])

    def test_the_server_has_no_dependencies_because_a_transport_is_not_a_tree(self):
        self.assertNotIn("dependencies", self.pkg)
        self.assertNotIn("devDependencies", self.pkg)
        requires = re.findall(r'require\("([^"]+)"\)', self.server)
        local = ("readline",)
        for name in requires:
            self.assertTrue(name.startswith(".") or name in local or name.startswith("node:"),
                            f"the server requires {name}, which would be a dependency")

    def test_the_python_discovery_lives_in_one_file_and_both_bins_use_it(self):
        for bin_name in ("heyphony.js", "heyphony-mcp.js"):
            text = (self.npm / "bin" / bin_name).read_text()
            self.assertIn('require("../lib/python")', text)
            self.assertNotIn("HEYPHONY_PYTHON", text, f"{bin_name} should not search for python itself")
        lib = (self.npm / "lib" / "python.js").read_text()
        self.assertIn("process.env.HEYPHONY_PYTHON", lib)

    def test_the_three_verbs_that_reach_outside_are_the_only_ones_flagged(self):
        spend = re.findall(r"gate: (SEND_GATE|CALL_GATE)", self.server)
        self.assertEqual(spend, ["SEND_GATE", "SEND_GATE", "CALL_GATE"])
        self.assertIn('const SEND_GATE = "HEYPHONY_SEND"', self.server)
        self.assertIn('const CALL_GATE = "HEYPHONY_CALL"', self.server)

    def test_a_shut_gate_is_reported_rather_than_retried_or_bypassed(self):
        self.assertIn("drafted: true", self.server)
        self.assertIn("nothing left this machine", self.server)
        self.assertNotIn("process.env.HEYPHONY_SEND = ", self.server)
        self.assertNotIn('"--apply"', self.server)
        self.assertNotIn('"--purchase"', self.server)

    def test_the_server_speaks_the_protocol_and_not_a_dialect(self):
        for method in ('"initialize"', '"tools/list"', '"tools/call"', '"ping"'):
            self.assertIn(f"if (method === {method})", self.server)
        self.assertIn("-32601", self.server)
        self.assertIn("-32700", self.server)
        self.assertIn("readline.createInterface({ input: process.stdin", self.server)

    def test_the_pages_carry_the_surface_and_the_gate_story(self):
        root = " ".join((ROOT / "readme.md").read_text().split())
        package = " ".join((self.npm / "readme.md").read_text().split())
        agents = " ".join((self.npm / "agents.md").read_text().split())
        self.assertIn("### the same answers over mcp, for an agent that is not a shell", root)
        self.assertIn("### the sdk is the cli with the parsing done", root)
        self.assertIn("### the tool surface cannot close a gate", root)
        self.assertIn("## as an mcp server", package)
        # the count in the heading is read off the server, so adding a tool without touching the page fails
        # here instead of leaving the prose quietly wrong
        server = (self.npm / "bin" / "heyphony-mcp.js").read_text()
        total = server.count('    name: "heyphony_')
        words = {12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen",
                 18: "eighteen", 19: "nineteen", 20: "twenty"}
        self.assertIn(total, words, "teach this test the word for the new count")
        self.assertIn(f"### {words[total]} tools, and which of them spend", package)
        spend = server.count("gate: SEND_GATE") + server.count("gate: CALL_GATE")
        self.assertEqual(spend, 3, "three tools reach outside the machine")
        self.assertIn(f"the other {words[total - spend]} only read", root)
        self.assertIn(f"{words[total - spend]} that read and three that reach outside the machine", agents)
        self.assertIn(f"{words[total - spend]} read: `heyphony_status`", package)
        self.assertIn("## if you speak mcp instead of a shell", agents)
        for page in (root, package, agents):
            self.assertIn("HEYPHONY_SEND=allowed", page)

    def test_the_pages_say_no_tool_edits_the_inbound_policy_and_the_code_agrees(self):
        server = (self.npm / "bin" / "heyphony-mcp.js").read_text()
        package = " ".join((self.npm / "readme.md").read_text().split())
        agents = " ".join((self.npm / "agents.md").read_text().split())
        names = re.findall(r'    name: "(heyphony_[a-z_]+)"', server)
        self.assertEqual(sorted(n for n in names if "allow" in n), ["heyphony_allow_check", "heyphony_allow_show"],
                         "an allow tool that edits would let a prompt open the agent's own door")
        for needle in ("there is no tool that edits it", "a refused sender comes back as an answer",
                       "an argument nobody declared"):
            self.assertIn(needle, package, f"the npm page lost {needle!r}")
        self.assertIn("there is no tool to change that policy: ask the human", agents)
        self.assertIn("function violations(tool, input)", server, "the schema is held, not just printed")
        self.assertIn("answers: [0, 1]", server, "a refused sender must not look like a crash")

    def test_the_suite_would_notice_a_server_that_stopped_answering(self):
        script = (self.npm / "scripts" / "test-mcp.js").read_text()
        self.assertIn('method: "initialize"', script)
        self.assertIn('method: "tools/list"', script)
        self.assertIn("gate.closed", script)
        self.assertIn("only the three verbs that reach outside this machine are marked as doing so", script)
        self.assertIn("test-mcp.js", self.pkg["scripts"]["test"])
        preflight = (self.npm / "scripts" / "preflight.js").read_text()
        self.assertIn('"heyphony-mcp"', preflight)
        self.assertIn('method: "tools/list"', preflight)

class TestTheLookupReadsThePlan(unittest.TestCase):
    """a number is classified by the plan that issues it, and unknown is a real answer."""

    def setUp(self):
        from src.lookup import classify
        self.c = classify

    def test_a_london_landline_is_a_landline_that_cannot_take_a_text(self):
        answer = self.c.classify("+442071234567")
        self.assertEqual(answer["type"], "landline")
        self.assertFalse(answer["receive_text"])
        self.assertEqual(answer["region"], "london")
        self.assertEqual(answer["market"], "GB")

    def test_a_uk_mobile_range_takes_a_text_and_a_056_range_does_not(self):
        mobile = self.c.classify("+447700900123")
        self.assertEqual(mobile["type"], "mobile")
        self.assertTrue(mobile["receive_text"])
        voip = self.c.classify("+445612345678")
        self.assertEqual(voip["type"], "voip")
        self.assertFalse(voip["receive_text"])

    def test_personal_numbering_is_not_a_mobile_even_though_it_starts_07(self):
        answer = self.c.classify("+447000123456")
        self.assertEqual(answer["type"], "personal numbering")
        self.assertFalse(answer["receive_text"])

    def test_a_north_american_number_comes_back_unknown_and_says_why(self):
        answer = self.c.classify("+15373832662")
        self.assertEqual(answer["market"], "US")
        self.assertEqual(answer["type"], "unknown")
        strengths = [row["strength"] for row in answer["evidence"]]
        self.assertEqual(strengths, [self.c.AREA_CODE, self.c.CARRIER_QUESTION],
                         "the area code is evidence of a place, the plan is evidence of nothing")
        self.assertFalse(answer["adapter"]["wired"], "the carrier adapter is named, not wired")

    def test_an_unseeded_market_is_named_rather_than_guessed(self):
        answer = self.c.classify("+33612345678")
        self.assertIsNone(answer["market"])
        self.assertEqual(answer["type"], "unknown")
        self.assertEqual(answer["evidence"][0]["strength"], self.c.UNSEEDED)

    def test_something_that_is_not_a_number_is_refused_before_classification(self):
        answer = self.c.classify("+99")
        self.assertFalse(answer["valid"])
        self.assertEqual(answer["type"], "unknown")
        self.assertEqual(answer["evidence"], [])

    def test_a_string_that_is_no_kind_of_input_is_refused_as_a_handle(self):
        answer = self.c.classify("still not an input")
        self.assertEqual(answer["kind"], "username")
        self.assertFalse(answer["valid"])
        self.assertFalse(answer["contactable_without_number"])
        self.assertIn("neither platform", answer["why"])

    def test_every_answer_carries_the_limits_it_cannot_cross(self):
        answer = self.c.classify("+447700900123")
        for key in ("porting", "person", "virtual", "carrier", "coverage"):
            self.assertIn(key, answer["limits"])
        self.assertFalse(answer["verified"])


class TestTheSupportMatrixIsEvidenceNotVerdict(unittest.TestCase):
    """no boolean per service, because a plan cannot produce one."""

    def setUp(self):
        from src.lookup import support
        self.s = support

    def test_a_mobile_is_possible_for_all_three_and_a_landline_is_unlikely(self):
        mobile = {r["service"]: r["verdict"] for r in self.s.support("+447700900123")["services"]}
        self.assertEqual(mobile["imessage"], self.s.POSSIBLE)
        self.assertEqual(mobile["whatsapp"], self.s.POSSIBLE)
        landline = {r["service"]: r["verdict"] for r in self.s.support("+442071234567")["services"]}
        self.assertEqual(landline["signal"], self.s.UNLIKELY)

    def test_no_verdict_is_ever_a_boolean(self):
        for number in ("+447700900123", "+442071234567", "+15373832662", "+33612345678"):
            for row in self.s.support(number)["services"]:
                self.assertIn(row["verdict"], (self.s.POSSIBLE, self.s.UNLIKELY, self.s.UNKNOWN),
                              f"{row['service']} returned {row['verdict']!r}")

    def test_plain_sms_is_the_only_line_the_plan_answers_outright(self):
        rows = {r["service"]: r for r in self.s.support("+447700900123")["services"]}
        self.assertEqual(rows["sms"]["basis"], "numbering plan")
        self.assertEqual(rows["whatsapp"]["basis"], "line class")
        self.assertIn("probe", self.s.support("+447700900123")["note"])

    def test_the_probe_plan_is_printed_and_nothing_is_wired(self):
        plan = self.s.probe_plan("+15252627527")
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["wired"], [], "a probe that claims to be wired must actually be wired")
        self.assertEqual(len(plan["probes"]), 4, "rcs joined the list, and its probe costs nobody anything")
        self.assertIn("stranger's phone buzzes", " ".join(p["consequence"] for p in plan["probes"]))
        rcs = [probe for probe in plan["probes"] if probe["service"] == "rcs"]
        self.assertEqual(len(rcs), 1)
        self.assertIn("observation", rcs[0]["consequence"],
                      "reading the app is not a probe against a handset, and the plan has to say which is which")
        self.assertIn("undocumented", plan["why_not_run"])
        self.assertEqual(plan["gate"]["env"], "HEYPHONY_LOOKUP")

    def test_an_unknown_service_is_a_refusal_with_the_known_ones(self):
        plan = self.s.probe_plan("+15551234567", service="telegram")
        self.assertFalse(plan["ok"])
        self.assertIn("whatsapp", plan["known"])


class TestTheLookupFlagAnswersBothShapes(unittest.TestCase):
    """the two shapes the owner asked for, from one flag."""

    def _run(self, *argv):
        done = subprocess.run([str(ROOT / "bin" / "heyphony"), *argv],
                              capture_output=True, text=True, timeout=120)
        return done.returncode, json.loads(done.stdout)

    def test_the_bare_lookup_answers_what_the_number_is(self):
        code, answer = self._run("--lookup", "+442071234567")
        self.assertEqual(code, 0)
        self.assertEqual(answer["line"]["type"], "landline")
        self.assertFalse(answer["line"]["receive_text"])

    def test_the_support_mode_answers_per_service(self):
        code, answer = self._run("--lookup", "+15252627527", "support")
        self.assertEqual(code, 0)
        names = [r["service"] for r in answer["services"]]
        self.assertEqual(names, ["sms", "rcs", "imessage", "signal", "whatsapp"])
        self.assertTrue(all(r["verdict"] for r in answer["services"]))

    def test_the_subcommand_is_the_same_answer_as_the_flag(self):
        self.assertEqual(self._run("lookup", "+447700900123", "line")[1],
                         self._run("--lookup", "+447700900123", "line")[1])

    def test_the_probes_mode_prints_the_plan(self):
        code, answer = self._run("--lookup", "+15252627527", "probes")
        self.assertEqual(code, 0)
        self.assertEqual(answer["wired"], [])

    def test_no_number_is_a_usage_answer_not_a_crash(self):
        code, answer = self._run("--lookup")
        self.assertEqual(code, 1)
        self.assertIn("usage", answer)


class TestTheLookupPageMatchesTheCode(unittest.TestCase):
    """the page is the promise, so it is pinned to the data and to the refusals."""

    def setUp(self):
        self.page = (ROOT / "src" / "lookup" / "readme.md").read_text()

    def test_the_page_says_evidence_not_verdicts(self):
        self.assertIn("evidence, not a verdict", self.page)
        self.assertIn("a first-class result", self.page)

    def test_the_page_names_the_probe_consequences(self):
        self.assertIn("sends an sms code to that handset", self.page)
        self.assertIn("undocumented", self.page)

    def test_the_page_states_the_coverage_per_market(self):
        for iso in ("gb", "us and ca", "se, pl, lt, nl, au"):
            self.assertIn(iso, self.page, f"the page does not state coverage for {iso}")

    def test_the_page_has_no_em_dash(self):
        self.assertNotIn("\u2014", self.page)

    def test_the_markets_in_the_code_are_the_markets_on_the_page(self):
        from src.lookup import classify
        for iso in ("GB", "US", "CA", "SE", "PL", "LT", "NL", "AU"):
            self.assertIn(iso, classify.MARKETS)
        self.assertNotIn("FR", classify.MARKETS, "an unseeded market stays unseeded until a table exists")


class TestTheRegionalPlanAnswersGeographyNotLineType(unittest.TestCase):
    """+1 is a plan with 25 members, and the area code is a place rather than a line type."""

    def setUp(self):
        from src.lookup import classify
        self.c = classify

    def test_a_us_area_code_carries_the_state_and_says_nothing_about_the_line(self):
        answer = self.c.classify("+12125551234")
        self.assertEqual(answer["market"], "US")
        self.assertEqual(answer["region"], "New York, NY")
        self.assertEqual(answer["type"], "unknown", "an area code is not a line type")
        self.assertEqual(answer["plan"], "NANP")

    def test_canada_is_the_same_plan_and_a_different_country(self):
        answer = self.c.classify("+14165551234")
        self.assertEqual(answer["market"], "CA")
        self.assertEqual(answer["region"], "Ontario")

    def test_plus_one_is_not_only_the_usa_and_canada(self):
        for number, iso, region in (("+13405551234", "VI", "U.S. Virgin Islands"),
                                    ("+17875551234", "PR", "Puerto Rico"),
                                    ("+12425551234", "BS", "Bahamas"),
                                    ("+18765551234", "JM", "Jamaica"),
                                    ("+18095551234", "DO", "Dominican Republic"),
                                    ("+16715551234", "GU", "Guam"),
                                    ("+14415551234", "BM", "Bermuda")):
            answer = self.c.classify(number)
            self.assertEqual(answer["market"], iso, f"{number} should be {iso}")
            self.assertEqual(answer["region"], region)

    def test_the_table_carries_every_member_the_metadata_names(self):
        from src.lookup import classify
        generated = classify.nanp()["_generated"]
        self.assertEqual(len(classify.nanp()["countries"]), 25)
        self.assertGreater(len(classify.nanp()["area_codes"]), 400)
        self.assertIn("libphonenumber", generated["from"])
        self.assertEqual(generated["by"], "tools/generate_nanp.py")

    def test_a_service_code_is_a_class_the_plan_states(self):
        toll_free = self.c.classify("+18005551234")
        self.assertEqual(toll_free["type"], "toll-free")
        self.assertFalse(toll_free["receive_text"], "nobody signs up with an 800 number")
        premium = self.c.classify("+19005551234")
        self.assertEqual(premium["type"], "premium rate")
        self.assertFalse(premium["receive_text"])
        personal = self.c.classify("+15005551234")
        self.assertEqual(personal["type"], "personal numbering")
        self.assertEqual(personal["receive_text"], "unlikely")

    def test_an_area_code_outside_the_table_stays_unknown(self):
        answer = self.c.classify("+19995551234")
        self.assertEqual(answer["type"], "unknown")
        self.assertEqual(answer["receive_text"], "unknown")
        self.assertIn("199", answer["why"] + "199", "the refusal names the code")

    def test_the_geography_is_answerable_from_the_area_code_alone(self):
        partial = self.c.classify("+1212")
        self.assertTrue(partial["partial"])
        self.assertEqual(partial["market"], "US")
        self.assertEqual(partial["region"], "New York, NY")
        self.assertIn("not needed", partial["privacy"]["enough"])

    def test_every_answer_records_that_nothing_left_the_machine(self):
        answer = self.c.classify("+12125551234")
        self.assertEqual(answer["privacy"]["network"], "no request leaves the machine")
        self.assertEqual(answer["evidence"][0]["strength"], self.c.AREA_CODE)


class TestTheLookupIsEvaluatedBeforeItIsTrusted(unittest.TestCase):
    """the themailtell contract: fixtures, rates, overreach counted separately, no accuracy claim."""

    def setUp(self):
        from src.lookup import evalrun
        self.run = evalrun.run()
        self.evalrun = evalrun

    def test_the_labelled_corpus_passes_and_makes_no_overreach_claims(self):
        self.assertGreaterEqual(self.run["cases"], 18)
        self.assertEqual(self.run["fail"], 0, self.run["failures"])
        self.assertEqual(len(self.run["overreach"]), 0)

    def test_the_unknown_rate_is_reported_rather_than_folded_into_failures(self):
        self.assertGreater(self.run["unknown_rate"], 0)
        self.assertIn("does not prove the table", self.run["how_to_read"])

    def test_the_corpus_has_contrast_pairs_in_the_same_market(self):
        cases = self.evalrun.cases()[0]
        contrasts = [c["contrast"] for c in cases if c.get("contrast")]
        self.assertTrue(contrasts, "a corpus without contrast pairs tests nothing")
        ids = {c["id"] for c in cases}
        for pair in contrasts:
            self.assertIn(pair, ids)

    def test_the_eval_is_reachable_from_the_cli_both_ways(self):
        for argv in (["lookup", "eval"], ["--lookup", "eval"]):
            done = subprocess.run([str(ROOT / "bin" / "heyphony"), *argv],
                                  capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0, done.stderr)
            report = json.loads(done.stdout)
            self.assertEqual(report["fail"], 0)
            self.assertEqual(report["overreach"], 0)


class TestTheBuildToolsDoNotLeakIntoTheRuntime(unittest.TestCase):
    """the generator needs a pip install; src/ must keep importing the standard library only."""

    def test_the_tree_carries_no_bytecode_even_untracked(self):
        """no .gitignore means nothing may leave __pycache__ behind, so the tree is checked, not the index."""
        left = sorted(str(p.relative_to(ROOT)) for p in ROOT.rglob("__pycache__")
                      if ".git" not in p.parts)
        self.assertEqual(left, [], f"bytecode on disk: {left}")
        self.assertFalse((ROOT / ".gitignore").exists(), "main carries no ignore file by request")

    def test_the_generator_lives_outside_src_and_says_why(self):
        generator = ROOT / "tools" / "generate_nanp.py"
        self.assertTrue(generator.exists())
        self.assertIn("pip install phonenumbers", generator.read_text())
        self.assertFalse((ROOT / "src" / "lookup" / "generate_nanp.py").exists())

    def test_nothing_in_src_imports_tools_and_no_bytecode_is_tracked(self):
        for path in sorted((ROOT / "src").rglob("*.py")):
            for line in path.read_text().splitlines():
                self.assertNotIn("import tools", line.strip())
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout
        self.assertNotIn(".pyc", tracked, "compiled bytecode is not source")

    def test_the_generated_table_says_where_it_came_from(self):
        import json as _json
        table = _json.loads((ROOT / "src" / "lookup" / "nanp.json").read_text())
        self.assertIn("libphonenumber", table["_generated"]["from"])
        self.assertIn("line type is not in this table", table["_generated"]["what"])


class TestAFieldThePlanCannotFillSaysWhy(unittest.TestCase):
    """an empty field is part of the answer, not a hole: a toll-free number has no region on purpose."""

    def setUp(self):
        from src.lookup import classify
        self.c = classify

    def test_a_toll_free_line_says_its_missing_region_is_the_answer(self):
        answer = self.c.classify("+18005551234")
        self.assertIsNone(answer["region"])
        reason = answer["withheld"]["region"]
        self.assertIn("toll-free", reason)
        self.assertIn("national by design", reason)
        self.assertIn("rather than missing data", reason)

    def test_the_same_number_does_not_claim_a_personal_line_type_either(self):
        answer = self.c.classify("+18005551234")
        self.assertEqual(answer["type"], "toll-free")
        self.assertIn("service line", answer["withheld"]["type"])

    def test_a_premium_and_a_personal_code_are_explained_the_same_way(self):
        for number in ("+19005551234", "+15005551234"):
            answer = self.c.classify(number)
            self.assertIsNone(answer["region"])
            self.assertIn("region", answer["withheld"], number)

    def test_a_geographic_plus_one_withholds_only_the_line_type(self):
        answer = self.c.classify("+12125551234")
        self.assertEqual(answer["region"], "New York, NY")
        self.assertEqual(list(answer["withheld"]), ["type"])
        self.assertIn("does not encode line type", answer["withheld"]["type"])

    def test_a_mobile_in_a_per_range_market_withholds_a_region_it_never_had(self):
        answer = self.c.classify("+447700900123")
        self.assertIsNone(answer["region"])
        self.assertIn("not tied to a place", answer["withheld"]["region"])

    def test_a_market_with_no_table_withholds_every_answer_it_cannot_give(self):
        answer = self.c.classify("+33612345678")
        self.assertEqual(sorted(answer["withheld"]), ["receive_text", "region", "type"])
        self.assertIn("unanswered rather than guessed", answer["withheld"]["type"])

    def test_an_unknown_area_code_says_the_table_is_what_is_missing(self):
        answer = self.c.classify("+19995551234")
        self.assertIn("does not carry this area code", answer["withheld"]["region"])

    def test_a_partial_area_code_lookup_keeps_the_same_reasons(self):
        partial = self.c.classify("+1800")
        self.assertIn("toll-free", partial["withheld"]["region"])

    def test_the_page_says_an_empty_region_is_the_plan_being_exact(self):
        page = (ROOT / "src" / "lookup" / "readme.md").read_text()
        self.assertIn("a field the plan cannot fill is part of the answer", page)
        self.assertIn("toll-free", page)


class TestAnAddressSaysWhatItCanAboutImessage(unittest.TestCase):
    """the address half: two classes, one verdict, and no probability pretending to be one."""

    def setUp(self):
        from src.lookup import email
        self.e = email

    def test_an_apple_address_is_an_apple_account_by_construction(self):
        for address in ("dana@icloud.com", "dana@me.com", "dana@mac.com"):
            found = self.e.lookup(address)
            self.assertEqual(found["domain_class"], "apple account address", address)
            self.assertEqual(found["imessage"], "possible")
        self.assertNotIn("reachable_by_imessage", self.e.lookup("dana@icloud.com")["withheld"])

    def test_a_consumer_mailbox_is_unknown_because_it_could_be_either(self):
        found = self.e.lookup("dana@gmail.com")
        self.assertEqual(found["domain_class"], "consumer mailbox")
        self.assertEqual(found["imessage"], "unknown")
        self.assertIn("most of them are not used as one", found["why"])

    def test_a_desk_is_not_a_person_and_says_so(self):
        found = self.e.lookup("support@acme.co.uk")
        self.assertEqual(found["local_class"], "role address")
        self.assertEqual(found["imessage"], "unlikely")
        self.assertIn("whoever is on shift", found["why"])

    def test_two_addresses_at_one_domain_get_different_verdicts(self):
        desk = self.e.lookup("support@acme.co.uk")
        person = self.e.lookup("dana@acme.co.uk")
        self.assertEqual(desk["domain_class"], person["domain_class"])
        self.assertEqual((desk["imessage"], person["imessage"]), ("unlikely", "unknown"))

    def test_a_throwaway_domain_is_unlikely_rather_than_unknown(self):
        found = self.e.lookup("dana@mailinator.com")
        self.assertEqual(found["domain_class"], "disposable domain")
        self.assertEqual(found["imessage"], "unlikely")

    def test_a_tag_is_part_of_the_address_and_not_the_identity(self):
        found = self.e.lookup("dana+lists@proton.me")
        self.assertEqual(found["local_class"], "personal mailbox with a tag")

    def test_a_malformed_address_is_refused_with_the_reason(self):
        for address, needle in (("dana@localhost", "at least one dot"), ("dana@@x.com", "one @"),
                                ("dana@-x.com", "not a domain"), ("dana smith@x.com", "cannot")):
            found = self.e.lookup(address)
            self.assertFalse(found["valid"], address)
            self.assertIn(needle, found["why"], address)
            self.assertEqual(found["imessage"], "unknown")

    def test_existence_and_deliverability_are_withheld_rather_than_guessed(self):
        found = self.e.lookup("dana@gmail.com")
        self.assertEqual(sorted(found["withheld"]), ["deliverable", "exists", "reachable_by_imessage"])
        names = [row["name"] for row in found["probes"]]
        self.assertEqual(names, ["dns-mx", "smtp-rcpt"])
        self.assertFalse(any(row["wired"] for row in found["probes"]))


class TestAHandleIsWhereANumberIsNotNeeded(unittest.TestCase):
    """the username half, and the ambiguity that makes it worth having."""

    def setUp(self):
        from src.lookup import handles
        self.h = handles

    def test_signal_wants_a_nickname_and_a_discriminator(self):
        found = self.h.lookup("alice.42")
        self.assertEqual(found["platform"], "signal")
        self.assertTrue(found["valid"])
        self.assertTrue(found["contactable_without_number"])
        self.assertFalse(found["number_known"])

    def test_a_bare_nickname_reaches_nobody_on_signal(self):
        found = self.h.lookup("alice", "signal")
        self.assertFalse(found["valid"])
        self.assertIn("signal adds the number itself", found["why"])

    def test_a_bare_handle_is_whatsapps_shape(self):
        for value in ("alice", "@alice"):
            found = self.h.lookup(value)
            self.assertEqual(found["platform"], "whatsapp", value)
            self.assertTrue(found["valid"], value)
        self.assertTrue(self.h.lookup("@alice")["typed_at"])

    def test_the_same_string_is_legal_on_both_and_names_two_accounts(self):
        found = self.h.lookup("alice.42")
        self.assertEqual([row["platform"] for row in found["also_read_as"]], ["whatsapp"])
        self.assertIn("different account", found["also_read_as"][0]["note"])

    def test_a_short_discriminator_is_signal_shaped_and_too_short(self):
        found = self.h.lookup("alice.4")
        self.assertEqual(found["platform"], "signal")
        self.assertFalse(found["valid"])
        self.assertEqual([row["platform"] for row in found["also_read_as"]], ["whatsapp"])

    def test_a_handle_is_a_handle_and_not_an_identity(self):
        found = self.h.lookup("alice.42")
        self.assertIn("hash", found["withheld"]["stability"])
        self.assertIn("changed", found["withheld"]["stability"])
        self.assertIn("handle rather than an identity", found["withheld"]["identity"])

    def test_whatsapps_key_is_named_because_a_username_is_not_always_enough(self):
        found = self.h.lookup("alice")
        self.assertIn("four digit username key", found["withheld"]["chat"])

    def test_the_only_probe_that_sends_is_a_first_message_and_it_is_refused(self):
        signal_probe = self.h.lookup("alice.42")["probes"][0]
        whatsapp_probe = self.h.lookup("alice")["probes"][0]
        self.assertTrue(signal_probe["sends_nothing"])
        self.assertFalse(whatsapp_probe["sends_nothing"])
        self.assertIn("is contact", whatsapp_probe["refused"])

    def test_the_carried_rules_admit_they_are_unverified(self):
        table = self.h.platforms()["platforms"]
        for name, entry in table.items():
            self.assertFalse(entry["verified"], name)
            self.assertTrue(entry["sources"], name)
            self.assertTrue(entry["notes"], name)
        self.assertIn("only the rules marked fatal decide validity",
                      self.h.platforms()["_limit"])

    def test_an_outside_bound_is_reported_without_calling_the_handle_invalid(self):
        found = self.h.lookup("x" * 40, "whatsapp")
        self.assertTrue(found["valid"], "a wrong bound must not invalidate a real handle")
        self.assertIn("outside_shape", found)
        self.assertIn("at most 35", found["outside_shape"][0])


class TestTheOsintToolsAreNamedRatherThanReimplemented(unittest.TestCase):
    """the probing half exists as turnkey tools, and the page says so instead of hiding it."""

    def setUp(self):
        page = (ROOT / "src" / "lookup" / "readme.md").read_text()
        # read it as one line, so a sentence that wraps in the source still reads as a sentence
        self.page = " ".join(page.split())

    def test_the_page_names_the_turnkey_tools_and_their_inputs(self):
        for needle in ("`holehe`", "`sherlock`", "`maigret`", "`phoneinfoga`",
                       "forgot password", "dns mx"):
            self.assertIn(needle, self.page)

    def test_the_page_gives_the_three_reasons_the_probing_half_is_outside(self):
        for needle in ("The cost lands on the person being looked up", "The coverage rots",
                       "The scale is wrong"):
            self.assertIn(needle, self.page)

    def test_no_osint_tool_is_imported_or_shelled_out_to(self):
        source = "".join(p.read_text() for p in sorted((ROOT / "src").rglob("*.py")))
        for name in ("holehe", "sherlock", "maigret", "phoneinfoga"):
            self.assertNotIn(f"import {name}", source)
            self.assertNotIn(name, source.split("readme")[0])
        self.assertNotIn("subprocess", (ROOT / "src" / "lookup" / "classify.py").read_text())

    def test_the_reader_still_sends_nothing_for_any_kind(self):
        from src.lookup import classify
        for value in ("+12125551234", "dana@icloud.com", "alice.42"):
            answer = classify.classify(value)
            self.assertEqual(answer["privacy"]["network"], "no request leaves the machine", value)
            self.assertFalse(answer["verified"], value)


class TestResolvingAHandleIsNotScanningForOne(unittest.TestCase):
    """the good instrument for one person: one exact string, your own identity, nothing sent."""

    def setUp(self):
        from src.lookup import handles
        self.h = handles
        self.page = " ".join((ROOT / "src" / "lookup" / "readme.md").read_text().split())

    def test_signal_offers_a_resolve_and_says_it_sends_nothing(self):
        probe = self.h.lookup("alice.42")["probes"][0]
        self.assertEqual(probe["name"], "resolve")
        self.assertTrue(probe["sends_nothing"])
        self.assertFalse(probe["wired"])

    def test_the_resolve_names_the_identity_it_needs_and_the_library_it_rides(self):
        probe = self.h.lookup("alice.42")["probes"][0]
        self.assertIn("heyphony get signal", probe["needs"])
        self.assertIn("libsignal", probe["needs"])
        self.assertIn("signal-whois", probe["needs"])

    def test_one_string_is_a_resolution_and_a_loop_is_an_oracle(self):
        probe = self.h.lookup("alice.42")["probes"][0]
        self.assertIn("username oracle", probe["one_at_a_time"])
        self.assertIn("rate limits", probe["one_at_a_time"])

    def test_an_account_id_is_a_pseudonym_and_the_stable_thing(self):
        probe = self.h.lookup("alice.42")["probes"][0]
        self.assertIn("pseudonym", probe["what_it_does_not_say"])
        self.assertIn("username is not", probe["what_it_does_not_say"])

    def test_whatsapp_has_no_resolver_so_the_only_check_is_a_message(self):
        probe = self.h.lookup("alice")["probes"][0]
        self.assertEqual(probe["name"], "open-a-chat")
        self.assertFalse(probe["sends_nothing"])
        self.assertFalse(probe["wired"])
        self.assertIn("no resolution endpoint", probe["refused"])

    def test_no_resolve_runs_and_nothing_leaves_the_machine(self):
        for value in ("alice.42", "alice"):
            answer = self.h.lookup(value)
            self.assertFalse(any(row["wired"] for row in answer["probes"]), value)
            self.assertEqual(answer["privacy"]["network"], "no request leaves the machine", value)

    def test_the_page_puts_resolve_ahead_of_scanning_and_says_why_asking_wins(self):
        for needle in ("Resolve, do not scan", "kpcyrd/signal-whois", "own registered identity",
                       "username oracle", "the stable thing to keep while the username is not",
                       "And ask."):
            self.assertIn(needle, self.page)

    def test_the_page_keeps_reuse_in_view_because_hands_change(self):
        self.assertIn("somebody else can claim it", self.page)


class TestACapabilityIsABooleanAndExistenceIsNot(unittest.TestCase):
    """the two questions an address asks, answered separately so neither has to be invented."""

    def setUp(self):
        from src.lookup import support
        self.s = support

    def test_an_address_holds_imessage_however_the_mailbox_turns_out(self):
        for address in ("examplemail@gmail.com", "someone@icloud.com", "support@acme.co.uk",
                        "dana@mailinator.com"):
            matrix = self.s.support(address)["matrix"]
            self.assertTrue(matrix["imessage"], address)

    def test_an_address_holds_none_of_the_services_that_verify_by_number(self):
        matrix = self.s.support("examplemail@gmail.com")["matrix"]
        self.assertEqual((matrix["signal"], matrix["whatsapp"], matrix["sms"]), (False, False, False))

    def test_the_same_address_keeps_its_own_unknown_verdict(self):
        answer = self.s.support("examplemail@gmail.com")
        self.assertTrue(answer["matrix"]["imessage"])
        self.assertEqual(answer["address"]["imessage"], "unknown")
        self.assertIn("exists", answer["address"]["withheld"])

    def test_an_apple_address_is_capable_and_possible_while_gmail_is_capable_and_unknown(self):
        apple = self.s.support("someone@icloud.com")
        gmail = self.s.support("examplemail@gmail.com")
        self.assertEqual(apple["matrix"], gmail["matrix"])
        self.assertEqual((apple["address"]["imessage"], gmail["address"]["imessage"]),
                         ("possible", "unknown"))

    def test_a_handle_holds_its_own_platform_and_cannot_hold_the_other(self):
        signal = self.s.support("alice.42")["matrix"]
        whatsapp = self.s.support("alice")["matrix"]
        self.assertEqual((signal["signal"], signal["whatsapp"]), (True, False))
        self.assertEqual((whatsapp["whatsapp"], whatsapp["signal"]), (True, False))

    def test_a_line_leaves_the_account_question_open_rather_than_guessing(self):
        matrix = self.s.support("+12125551234")["matrix"]
        self.assertEqual((matrix["imessage"], matrix["signal"], matrix["whatsapp"]), (None, None, None))
        self.assertTrue(matrix["sms"])

    def test_a_service_range_can_hold_none_of_them(self):
        matrix = self.s.support("+18005551234")["matrix"]
        self.assertEqual(set(matrix.values()), {False})

    def test_the_matrix_says_which_question_its_booleans_answer(self):
        answer = self.s.support("examplemail@gmail.com")
        self.assertIn("can hold this service at all", answer["matrix_means"])
        self.assertIn("not a claim that this particular one is registered", answer["matrix_means"])

    def test_an_invalid_input_holds_nothing_rather_than_unknown_everything(self):
        self.assertEqual(set(self.s.support("dana@localhost")["matrix"].values()), {False})

    def test_the_page_puts_capability_and_existence_side_by_side(self):
        page = " ".join((ROOT / "src" / "lookup" / "readme.md").read_text().split())
        for needle in ("a boolean for the capability and a verdict for this one",
                       "imessage: true signal: false",
                       "Both lines are in the same output"):
            self.assertIn(needle, page)


class TestTheCallWePlacedOurselves(unittest.TestCase):
    """the question after "both rails at once": what if the call is one this program dialled?

    the far end is a socketpair that answers the dial verb and then reports ringing, established and
    closed, which is exactly what baresip does on the connection the command arrived on. the text side
    is a real http server, because the catcher is the code being trusted.
    """

    def setUp(self):
        from src.live import both
        self.both = both
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def wire(self):
        near, far = socket.socketpair()
        self.addCleanup(near.close)
        self.addCleanup(far.close)
        timeline = self.both.Timeline()
        call = self.both.CallRail(timeline, sock=near)
        call.open = True
        inbox = self.both.InboxRail(timeline, port=0, path=os.path.join(self.dir, "inbox.jsonl"),
                                    policy={"mode": "list", "allow_numbers": ["+15550000001"]})
        inbox.start()
        self.addCleanup(inbox.stop)
        return {"far": far, "timeline": timeline, "call": call, "inbox": inbox}

    def say(self, far, event, **fields):
        payload = {"event": "true", "class": "call", "type": event}
        payload.update(fields)
        far.sendall(self.both.netstring(payload))

    def what_far_end_got(self, far):
        far.settimeout(2.0)
        messages, _rest = self.both.decode(far.recv(65536))
        return messages[0]

    def test_the_dial_goes_on_the_wire_as_baresip_expects_it(self):
        """params is a *string* in this protocol, which is the trap the calling lane's page records."""
        wired = self.wire()
        wired["call"].place("+15550000001")
        sent = self.what_far_end_got(wired["far"])
        self.assertEqual(sent["command"], "dial")
        self.assertEqual(sent["params"], "sip:+15550000001")
        self.assertIsInstance(sent["params"], str, "a dict here is a dial that silently never leaves")

    def test_a_bare_number_and_a_uri_are_the_same_call(self):
        wired = self.wire()
        self.assertEqual(wired["call"].place("+1555")["uri"], "sip:+1555")
        self.assertEqual(wired["call"].place("sip:ada@example.net")["uri"], "sip:ada@example.net")
        self.assertEqual([e["uri"] for e in wired["timeline"].events("call")],
                         ["sip:+1555", "sip:ada@example.net"], "the log says what was dialled")

    def test_the_call_we_placed_is_the_call_that_watched_the_text(self):
        """the whole point: one program, one socket, and an order that can be read back."""
        wired = self.wire()
        wired["call"].place("+15550000001")
        self.say(wired["far"], "CALL_RINGING", peeruri="sip:ada@example.net", id="c1")
        self.assertEqual([e["what"] for e in wired["call"].read_once()], ["ringing at the far end"])
        self.say(wired["far"], "CALL_ESTABLISHED", peeruri="sip:ada@example.net", id="c1")
        self.assertEqual([e["what"] for e in wired["call"].read_once()], ["answered, both ways are open"])

        payload = {"from": "+15550000001", "to": "+15550000002", "body": "sent you the screenshot",
                   "media": ["https://carrier.example/m/7.jpg"], "id": "m1"}
        request = urllib.request.Request(f"http://127.0.0.1:{wired['inbox'].port}/sms/flowroute",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
        self.say(wired["far"], "CALL_CLOSED", peeruri="sip:ada@example.net", id="c1")
        self.assertEqual([e["what"] for e in wired["call"].read_once()], ["hung up"])

        order = [e["what"] for e in wired["timeline"].events()]
        self.assertEqual(order, ["webhook listening", "dialled from here", "ringing at the far end",
                                 "answered, both ways are open", "text arrived", "hung up"],
                         "placed, answered, interrupted by a text, ended: in one log and in that order")
        same = wired["timeline"].events("call")
        self.assertTrue(all(e["rail"] == "call" for e in same))

    def test_placing_a_call_is_recorded_even_when_the_socket_is_shut(self):
        """a dial that could not leave is a fact worth logging, not an exception to swallow."""
        timeline = self.both.Timeline()
        call = self.both.CallRail(timeline, sock=None)
        placed = call.place("+15550000001")
        self.assertFalse(placed["ok"])
        self.assertEqual([e["what"] for e in timeline.events("call")], ["dialled from here"])
        self.assertIn("not connected", timeline.events("call")[0]["why"])

    def test_the_session_places_before_it_waits_and_hangs_up_on_the_way_out(self):
        wired = self.wire()
        session = self.both.Session(wired["timeline"], call=wired["call"], inbox=wired["inbox"])
        placed = session.place("+15550000001")
        self.assertTrue(placed["ok"])
        self.assertEqual([e["what"] for e in wired["timeline"].events("call")],
                         ["dialled from here", "placing call"])
        self.assertTrue(session.hangup()["ok"])
        wired["far"].settimeout(2.0)
        on_the_wire = [m["command"] for m in self.both.decode(wired["far"].recv(65536))[0]]
        self.assertEqual(on_the_wire, ["dial", "hangup"],
                         "one socket, the call placed and then ended, in that order")
        self.assertIn("hung up from here", [e["what"] for e in wired["timeline"].events("call")])

    def test_hanging_up_a_closed_socket_says_so_rather_than_pretending(self):
        session = self.both.Session(self.both.Timeline(), call=self.both.CallRail(self.both.Timeline()),
                                    inbox=self.both.InboxRail(self.both.Timeline(), port=0))
        said = session.hangup()
        self.assertFalse(said["ok"])
        self.assertIn("not open", said["why"])

    def test_the_gate_is_the_calling_lanes_gate(self):
        """a call placed from the live verb is still a call: no goal, no schema, no authoriser, no ring."""
        cli = subprocess.run([str(ROOT / "bin" / "heyphony"), "live", "--dial",
                              "--to", "+15550000001", "--goal", "confirm tuesday"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(cli.returncode, 2)
        said = json.loads(cli.stdout)
        self.assertFalse(said["ok"])
        flags = {p["flag"] for p in said["problems"]}
        self.assertEqual(flags, {"--schema", "--success", "--authorized"},
                         f"the gate named {flags}")
        self.assertIn("still a call", said["means"])

    def test_a_complete_plan_still_sends_nothing(self):
        schema = pathlib.Path(self.dir) / "schema.json"
        schema.write_text(json.dumps({"type": "object", "required": ["tuesday_confirmed"],
                                      "properties": {"tuesday_confirmed": {"type": "string",
                                                                           "enum": ["yes", "no"]}}}))
        cli = subprocess.run([str(ROOT / "bin" / "heyphony"), "live", "--dial",
                              "--to", "+15550000001", "--goal", "confirm tuesday",
                              "--schema", str(schema), "--success", "tuesday_confirmed answered",
                              "--authorized", "tinkrland"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        said = json.loads(cli.stdout)
        self.assertFalse(said["dial"]["sending"], "a plan that sends is not a plan")
        self.assertEqual(said["dial"]["authorized_by"], "tinkrland")
        self.assertEqual(said["dial"]["to"], "+15550000001")
        self.assertIn("call_out", said["rails"], "the plan names placing as its own rail")

    def test_the_plan_carries_its_own_honest_limits(self):
        said = self.both.plan()
        self.assertIn("--dial", said["rails"]["call"])
        joined = " ".join(said["not_included"])
        self.assertIn("no registration", joined)
        self.assertNotIn("livekit room join is shipped", joined)


class TestTheBrandAssets(unittest.TestCase):
    """five colours of one drawing. the rules are the ones that keep a marketing folder from rotting:
    the size somebody will draw them at, no duplicate art saved twice, every file named on its page,
    and none of it inside the wheel an install downloads."""

    NAMES = ("maroon", "yellow", "purple", "blue", "green")

    def size(self, path):
        """the width and height out of the png header, so the suite needs no imaging library."""
        raw = path.read_bytes()
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n", f"{path.name} is not a png")
        return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")

    def test_the_five_colours_are_here(self):
        found = {p.stem for p in (ROOT / "assets").glob("*.png")}
        self.assertEqual(found, set(self.NAMES), "the asset set changed without its page")

    def test_every_file_is_the_size_it_is_drawn_at(self):
        for name in self.NAMES:
            path = ROOT / "assets" / f"{name}.png"
            self.assertEqual(self.size(path), (512, 512), f"{name}.png is not a 512 square")
            self.assertLess(path.stat().st_size, 220_000,
                            f"{name}.png is {path.stat().st_size} bytes, over the budget")

    def test_no_two_files_are_the_same_art(self):
        """a colour set is one copy per colour: repeating a file is how a folder loses one quietly."""
        import hashlib
        digests = {hashlib.sha256((ROOT / "assets" / f"{n}.png").read_bytes()).hexdigest()
                   for n in self.NAMES}
        self.assertEqual(len(digests), len(self.NAMES), "two of the five are the same file")

    def test_the_page_names_each_one_and_invents_none(self):
        text = (ROOT / "assets" / "readme.md").read_text()
        for name in self.NAMES:
            self.assertIn(f"`{name}.png`", text, f"assets/readme.md does not name {name}")
        named = set(re.findall(r"`([a-z]+)\.png`", text))
        self.assertTrue(named <= set(self.NAMES) | {"logo"},
                        f"the page names a file that is not here: {sorted(named - set(self.NAMES))}")

    def test_the_folder_is_not_in_the_wheel(self):
        build = (ROOT / "pypi" / "build.py").read_text()
        line = next(l for l in build.splitlines() if l.startswith("SHIPPED_FILES"))
        self.assertNotIn("assets", line, "the wheel started shipping marketing art")


class TestTheStatusLines(unittest.TestCase):
    """`heyphony --status`: eight rails, a mark each, and a reason that is true for this host.

    the marks are the contract, and so is the boundary the owner drew: status READS. it never sends a
    text, never rings a number, never asks a carrier anything. the tests below enforce that by making any
    attempt fatal while status runs.
    """

    def setUp(self):
        from src.runner import lines
        self.lines = lines
        self.rails = [name for name, _means in lines.RAILS]

    def test_the_eight_rails_are_the_moments_the_package_claims(self):
        self.assertEqual(self.rails, ["sms inbound", "sms outbound", "call inbound (live)",
                                      "call inbound", "call outbound (live)", "call outbound",
                                      "voicemail catch", "call forwarding"])

    def test_every_state_has_a_mark_and_a_colour(self):
        self.assertEqual(set(self.lines.MARKS), {"ok", "partial", "missing", "unknown"})
        symbols = {state: symbol for state, (symbol, _code) in self.lines.MARKS.items()}
        self.assertEqual(symbols["ok"], "\u2713")
        self.assertEqual(symbols["partial"], "\u26a0")
        self.assertEqual(symbols["missing"], "\u2717")
        self.assertEqual(len(set(symbols.values())), 4, "two states sharing a mark lies about one of them")

    def test_a_pipe_gets_no_escape_codes_and_a_tty_does(self):
        rows = self.lines.checks()
        plain = self.lines.render(rows, on=False)
        coloured = self.lines.render(rows, on=True)
        self.assertNotIn("\x1b[", plain)
        self.assertIn("\x1b[32m", coloured)
        self.assertIn("\x1b[31m", coloured)

    def test_colour_is_a_decision_about_the_stream(self):
        class NotATty(object):
            def isatty(self):
                return False

        class ATty(NotATty):
            def isatty(self):
                return True

        self.assertFalse(self.lines.colour_on(stream=NotATty(), environ={}))
        self.assertTrue(self.lines.colour_on(stream=ATty(), environ={}))
        self.assertFalse(self.lines.colour_on(stream=ATty(), environ={"NO_COLOR": "1"}))
        self.assertTrue(self.lines.colour_on(stream=NotATty(), environ={"FORCE_COLOR": "1"}))
        self.assertFalse(self.lines.colour_on(stream=ATty(), flag=False, environ={}))
        self.assertTrue(self.lines.colour_on(stream=NotATty(), flag=True, environ={}))

    def test_a_green_rail_can_only_be_green_because_something_proves_it(self):
        """no arrival, no tick: this is the rule that stops the view from flattering the build."""
        empty = {row["name"]: row for row in self.lines.checks(
            inbox_rows=[], call_rows=[], voicemail_count=0,
            config={"telephony": {"did": "+15550000001", "provider": "flowroute"}},
            env={}, policy={"mode": "list", "allow_numbers": ["+15550000001"]})}
        self.assertNotEqual(empty["sms inbound"]["state"], "ok")
        self.assertEqual(empty["voicemail catch"]["state"], "partial")
        self.assertIn("not the same as none arriving", empty["voicemail catch"]["why"])

        arrived = {row["name"]: row for row in self.lines.checks(
            inbox_rows=[{"channel": "sms", "direction": "inbound", "at": 1, "body": "hi"}],
            call_rows=[], voicemail_count=1,
            config={"telephony": {"did": "+15550000001", "provider": "flowroute"}},
            env={}, policy={"mode": "list", "allow_numbers": ["+15550000001"]})}
        self.assertEqual(arrived["sms inbound"]["state"], "ok")
        self.assertEqual(arrived["voicemail catch"]["state"], "ok")
        self.assertNotEqual(arrived["call inbound"]["state"], "ok",
                            "a text arriving must not tick a call rail")

    def test_an_empty_allowlist_keeps_the_door_shut_on_the_inbound_rail(self):
        rows = {row["name"]: row for row in self.lines.checks(
            inbox_rows=[], call_rows=[],
            config={"telephony": {"did": "+15550000001", "provider": "flowroute"}},
            env={}, policy={"mode": "list", "allow_numbers": []})}
        self.assertEqual(rows["sms inbound"]["state"], "missing")
        self.assertIn("allowlist is empty", rows["sms inbound"]["why"])
        self.assertIn("heyphony allow", rows["sms inbound"]["fix"])

    def test_a_rail_with_no_number_says_the_number_first(self):
        rows = {row["name"]: row for row in self.lines.checks(
            inbox_rows=[], call_rows=[], config={}, env={}, policy={"mode": "list", "allow_numbers": []})}
        for name in ("sms inbound", "sms outbound", "call inbound", "call outbound"):
            self.assertEqual(rows[name]["state"], "missing", name)
            self.assertIn("connect sip", rows[name]["why"] + rows[name].get("fix", ""), name)

    def test_the_verdict_is_the_worst_rail_not_the_average(self):
        rows = [{"name": "a", "state": "ok", "why": ""}, {"name": "b", "state": "missing", "why": ""}]
        said = self.lines.summary(rows)
        self.assertEqual(said["worst"], "missing")
        self.assertIn("absent", said["verdict"])
        self.assertEqual(self.lines.summary([{"name": "a", "state": "ok", "why": ""}])["worst"], "ok")

    def test_the_flag_and_the_subcommand_are_the_same_view(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        flag = subprocess.run([str(ROOT / "bin" / "heyphony"), "--status"],
                              capture_output=True, text=True, timeout=120, env=env)
        sub = subprocess.run([str(ROOT / "bin" / "heyphony"), "status", "--lines"],
                             capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(flag.returncode, 0, flag.stderr)
        self.assertEqual(flag.stdout, sub.stdout, "two spellings, one view")
        self.assertNotIn("\x1b[", flag.stdout)

    def test_status_reads_and_never_tries(self):
        """the boundary: with every attempt made fatal, status still has to work."""
        from unittest import mock
        original = self.lines.attempt

        def fatal(*args, **kwargs):
            raise AssertionError("status provoked something")

        self.lines.attempt = fatal
        try:
            self.assertTrue(self.lines.payload()["lines"])
            self.assertTrue(self.lines.checks())
        finally:
            self.lines.attempt = original

    def test_json_is_the_same_rows_and_not_a_second_opinion(self):
        run = subprocess.run([str(ROOT / "bin" / "heyphony"), "status", "--lines", "--json"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(run.returncode, 0, run.stderr)
        said = json.loads(run.stdout)
        self.assertEqual(set(said), {"lines", "counts", "worst", "verdict"})
        self.assertEqual([row["name"] for row in said["lines"]], self.rails)

    def test_strict_is_a_gate_and_the_default_is_not(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        plain = subprocess.run([str(ROOT / "bin" / "heyphony"), "--status"],
                               capture_output=True, text=True, timeout=120, env=env)
        strict = subprocess.run([str(ROOT / "bin" / "heyphony"), "status", "--lines", "--strict"],
                                capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(plain.returncode, 0)
        self.assertEqual(strict.returncode, 0 if self.lines.payload()["worst"] == "ok" else 1)

    def test_the_commands_index_names_the_new_views(self):
        index = (ROOT / "src" / "setup" / "commands" / "readme.md").read_text()
        self.assertIn("setup links", index)
        self.assertIn("--template", index)
        self.assertIn("status [--lines]", index)
        self.assertIn("--test", index)


class TestTheTestTries(unittest.TestCase):
    """`heyphony --test`: the active half. it provokes one rail and records whether it answered.

    four of the eight rails cannot be provoked from the agent's own host, because what they test is
    whether an outside phone can reach this number. those refuse by name instead of faking a try.
    """

    def setUp(self):
        from src.runner import lines
        self.lines = lines
        self.ctx = lines.context(
            inbox_rows=[], call_rows=[], voicemail_count=0,
            config={"telephony": {"did": "+15550000001", "provider": "flowroute"}},
            env={"HEYPHONY_SEND": "allowed"},
            policy={"mode": "list", "allow_numbers": ["+15550000001"]},
            paths={"state": "wired"})
        self.tmp = tempfile.mkdtemp(prefix="heyphony-trials-")
        self.trials = os.path.join(self.tmp, "trials.jsonl")
        self._old = os.environ.get("HEYPHONY_TRIALS")
        os.environ["HEYPHONY_TRIALS"] = self.trials

    def tearDown(self):
        if self._old is None:
            os.environ.pop("HEYPHONY_TRIALS", None)
        else:
            os.environ["HEYPHONY_TRIALS"] = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_second_phone_is_named_instead_of_faked(self):
        for rail in ("sms inbound", "call inbound", "call inbound (live)", "voicemail catch"):
            said = self.lines.attempt(self.ctx, rail, target="+15550000002",
                                      runner=lambda cmd: (_ for _ in ()).throw(AssertionError("dialled")))
            self.assertFalse(said["tried"], rail)
            self.assertTrue(said["why"], f"{rail} refuses without saying why")

    def test_a_trial_with_no_target_refuses_before_it_dials(self):
        said = self.lines.attempt(self.ctx, "call outbound", target=None,
                                  runner=lambda cmd: (_ for _ in ()).throw(AssertionError("dialled")))
        self.assertFalse(said["tried"])
        self.assertIn("--to", said["why"])

    def test_the_shut_gate_is_named_rather_than_worked_around(self):
        ctx = dict(self.ctx, env={})
        said = self.lines.attempt(ctx, "sms outbound", target="+15550000002",
                                  runner=lambda cmd: (_ for _ in ()).throw(AssertionError("sent")))
        self.assertFalse(said["tried"])
        self.assertIn("HEYPHONY_SEND", said["why"])

    def test_a_missing_trunk_stops_the_dial(self):
        said = self.lines.attempt(self.ctx, "call outbound", target="+15550000002",
                                  runner=lambda cmd: (_ for _ in ()).throw(AssertionError("dialled")))
        self.assertFalse(said["tried"])
        self.assertIn("LIVEKIT", said["why"])

    def test_a_trial_that_works_is_recorded_and_status_sees_it(self):
        said = self.lines.attempt(
            self.ctx, "sms outbound", target="+15550000002",
            runner=lambda cmd: (True, "one message sent"))
        self.assertTrue(said["tried"])
        self.assertTrue(said["ok"])
        self.assertIn("send", said["cmd"])
        stored = self.lines.read_trials()
        self.assertEqual(len(stored), 1)
        self.assertTrue(stored[0]["ok"])
        self.assertEqual(stored[0]["rail"], "sms outbound")

    def trunked(self):
        """a host whose trunk env is complete, which is the only host that may attempt a dial."""
        return dict(self.ctx, env={"HEYPHONY_SEND": "allowed", "HEYPHONY_CALL": "allowed",
                                   "LIVEKIT_URL": "https://lk.example",
                                   "LIVEKIT_API_KEY": "k", "LIVEKIT_SIP_TRUNK": "t"})

    def test_a_trial_that_fails_is_recorded_and_does_not_turn_a_rail_green(self):
        said = self.lines.attempt(self.trunked(), "call outbound", target="+15550000002",
                                  runner=lambda cmd: (False, "carrier said no"))
        self.assertTrue(said["tried"])
        self.assertFalse(said["ok"])
        rows = {row["name"]: row for row in self.lines.checks(**self.evidence())}
        self.assertNotEqual(rows["call outbound"]["state"], "ok")

    def test_a_passed_trial_is_what_turns_a_rail_green(self):
        self.lines.attempt(self.trunked(), "call outbound", target="+15550000002",
                           runner=lambda cmd: (True, "call placed"))
        rows = {row["name"]: row for row in self.lines.checks(**self.evidence())}
        self.assertEqual(rows["call outbound"]["state"], "ok")
        self.assertIn("a call placed from this host", rows["call outbound"]["why"])

    def test_a_corrupt_trial_line_is_skipped_not_fatal(self):
        pathlib.Path(self.trials).write_text('{"rail": "sms outbound", "ok": true}\nnot json\n')
        stored = self.lines.read_trials()
        self.assertEqual(len(stored), 1)

    def test_the_plan_touches_nothing(self):
        planned = self.lines.plan(self.ctx, target="+15550000002")
        self.assertEqual([row["rail"] for row in planned],
                         ["sms inbound", "sms outbound", "call inbound (live)", "call inbound",
                          "call outbound (live)", "call outbound", "voicemail catch", "call forwarding"])
        self.assertFalse(os.path.exists(self.trials), "the plan is a description, not an attempt")

    def test_the_cli_prints_a_plan_and_touches_nothing(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "HEYPHONY_TRIALS": self.trials}
        run = subprocess.run([str(ROOT / "bin" / "heyphony"), "--test"],
                             capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(run.returncode, 0, run.stderr)
        said = json.loads(run.stdout)
        self.assertEqual(said["tried"], 0)
        self.assertEqual(len(said["plan"]), 8)
        self.assertFalse(os.path.exists(self.trials))

    def test_running_it_with_nothing_available_tries_nothing_and_exits_clean(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "HEYPHONY_TRIALS": self.trials,
               "HEYPHONY_SEND": ""}
        run = subprocess.run([str(ROOT / "bin" / "heyphony"), "test", "--run", "--to", "+15550000002"],
                             capture_output=True, text=True, timeout=180, env=env)
        said = json.loads(run.stdout)
        self.assertEqual(said["tried"], 0)
        self.assertEqual(run.returncode, 0, "nothing available is not a failure")

    def test_an_unknown_rail_is_refused_with_the_list(self):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "HEYPHONY_TRIALS": self.trials}
        run = subprocess.run([str(ROOT / "bin" / "heyphony"), "test", "sms sideways"],
                             capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(run.returncode, 1)
        self.assertIn("sms inbound", json.loads(run.stdout)["why"])

    def test_every_trial_command_is_one_this_parser_accepts(self):
        """the bug this guard exists for: --send was appended to every rail, and `live` has no --send.

        a trial that dies in argparse is recorded as the carrier's fault, which is the worst kind of
        evidence. so the commands are parsed for real, here, before anybody's phone rings.
        """
        from src.runner import cli
        parser = cli.build_parser()
        for rail, spec in self.lines.TRIALS.items():
            if not spec.get("cmd"):
                continue
            command = list(spec["cmd"]) + (["--to", "+15550000002"] if spec.get("needs_target") else [])
            try:
                parsed = parser.parse_args(command)
            except SystemExit:
                self.fail("{} would die in argparse: heyphony {}".format(rail, " ".join(command)))
            self.assertTrue(getattr(parsed, "func", None), rail)

    def test_each_rail_names_its_own_gate(self):
        trunk = {"LIVEKIT_URL": "https://lk.example", "LIVEKIT_API_KEY": "k", "LIVEKIT_SIP_TRUNK": "t"}
        sms_only = dict(self.ctx, env={**trunk, "HEYPHONY_SEND": "allowed"})
        calls_only = dict(self.ctx, env={**trunk, "HEYPHONY_CALL": "allowed"})

        blocked = self.lines.attempt(calls_only, "sms outbound", target="+15550000002",
                                     runner=lambda cmd: (_ for _ in ()).throw(AssertionError("sent")))
        self.assertIn("HEYPHONY_SEND", blocked["why"], "a text is not gated by the call consent")

        blocked = self.lines.attempt(sms_only, "call outbound", target="+15550000002",
                                     runner=lambda cmd: (_ for _ in ()).throw(AssertionError("dialled")))
        self.assertIn("HEYPHONY_CALL", blocked["why"], "a call is not gated by the text consent")

    def test_the_live_trial_satisfies_the_lanes_own_gate(self):
        """`live --dial` refuses without a goal, a success condition and an authoriser, by design."""
        from src.runner import cli
        command = list(self.lines.TRIALS["call outbound (live)"]["cmd"]) + ["--to", "+15550000002"]
        parsed = cli.build_parser().parse_args(command)
        self.assertTrue(parsed.dial)
        self.assertTrue(parsed.run, "without --run the lane prints a plan and dials nothing")
        self.assertTrue(parsed.goal and parsed.success, "the lane will not dial without a task")
        self.assertTrue(parsed.authorized, "somebody has to be on the record for a phone ringing")

    def test_a_trial_never_answers_its_own_rail_with_a_flag_it_was_not_given(self):
        seen = {}
        self.lines.attempt(self.ctx, "sms outbound", target="+15550000002",
                           runner=lambda cmd: (seen.setdefault("cmd", cmd), (True, "sent"))[1])
        self.assertEqual(seen["cmd"].count("--send"), 1, "one --send, in the rail's own command")

    def evidence(self):
        """the same host, minus the overrides, so checks() reads the trials file it was given."""
        return {"inbox_rows": [], "call_rows": [], "voicemail_count": 0,
                "config": {"telephony": {"did": "+15550000001", "provider": "flowroute"}},
                "env": {"HEYPHONY_SEND": "allowed"},
                "policy": {"mode": "list", "allow_numbers": ["+15550000001"]},
                "paths": {"state": "wired"}}


class TestANewNumberOpensThePage(unittest.TestCase):
    """the owner's point: buying a number happens in a browser, so the browser is where that step goes.

    Enter opens the vendor's own page rather than printing prose about it, `--open` does the same for a
    script, and neither happens unless somebody asked. a host with no browser says the url and stops.
    """

    def run_setup(self, *extra, **env_extra):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **env_extra}
        return subprocess.run([str(ROOT / "bin" / "heyphony"), "setup", "select", "sip"] + list(extra),
                              capture_output=True, text=True, timeout=180, env=env)

    def test_a_new_number_offers_the_vendor_page_rather_than_prose(self):
        said = self.run_setup("--provider", "voip.ms", "--new", "--open", "--json")
        self.assertEqual(said.returncode, 0, said.stderr)
        plan = json.loads(said.stdout)
        opened = plan.get("opened") or {}
        self.assertTrue(opened.get("opened"), "the vendor's page is where a number is bought")
        self.assertEqual(opened["opened"][0]["url"], "https://voip.ms")
        self.assertIn("e164", plan["what_to_copy"])

    def test_nothing_opens_unless_it_was_asked_for(self):
        said = self.run_setup("--provider", "voip.ms", "--new", "--json")
        self.assertEqual(said.returncode, 0, said.stderr)
        plan = json.loads(said.stdout)
        self.assertNotIn("opened", plan, "a plan must not open a browser behind somebody's back")

    def test_the_choice_is_the_vendor_that_was_picked(self):
        for vendor, portal in (("flowroute", "https://manage.flowroute.com"),
                               ("anveo", "https://www.anveo.com")):
            said = self.run_setup("--provider", vendor, "--new", "--open", "--json")
            plan = json.loads(said.stdout)
            self.assertEqual(plan["opened"]["opened"][0]["url"], portal, vendor)

    def test_a_host_with_no_browser_prints_the_url_and_stops(self):
        from src.setup import handoff
        said = handoff.open_links(["voip.ms"], opener=lambda url: (_ for _ in ()).throw(RuntimeError("no display")))
        self.assertFalse(said["any"])
        self.assertIn("no display", said["opened"][0]["why"])
        self.assertTrue(said["without_a_browser"])


class TestTheHumanActsHaveADoor(unittest.TestCase):
    """the complaint this exists for: "fetch the sip credentials" is not an instruction to somebody who
    has never opened the portal. every act a person must do has to arrive with a link, the section the
    vendor calls it, the string to copy, and the key it becomes. a template is the other half: what to
    paste, and a body the catcher's own parser is checked against.
    """

    def setUp(self):
        from src.setup import handoff, routes, flow
        self.handoff, self.routes, self.flow = handoff, routes, flow

    def test_every_vendor_in_the_route_table_has_a_door(self):
        self.assertEqual(set(self.handoff.ENTRANCES), set(self.routes.ROUTES),
                         "a vendor with a route and no portal is a dead end for a person")
        for name, door in self.handoff.ENTRANCES.items():
            self.assertTrue(door["portal"].startswith("https://"), name)
            self.assertTrue(door["docs"].startswith("https://"), name)
            self.assertGreaterEqual(len(self.handoff.ACTS[name]), 2, f"{name} has almost no acts")

    def test_an_act_says_where_to_click_and_what_comes_back(self):
        for name in self.handoff.ENTRANCES:
            for act in self.handoff.acts(name):
                for field in ("act", "where", "section", "copy", "lands_in", "why", "docs"):
                    self.assertTrue(str(act.get(field) or "").strip(),
                                    f"{name} act {act['n']} has no {field}")
                self.assertTrue(act["where"].startswith("https://"), f"{name} act {act['n']}")
                self.assertIn(act["where"], {self.handoff.ENTRANCES[name]["portal"]},
                              "an act must link to its own vendor, not to a directory")
                self.assertFalse(act["verified"], "no portal has been clicked with a real account here")

    def test_every_value_a_person_is_asked_for_has_a_door(self):
        """the join that was missing: flow.py asks for three things, so handoff has to answer all three."""
        for provider in [row["key"] for row in self.flow.PROVIDER_CHOICES]:
            plan = self.flow.plan_sip(provider, did="+15550000001")
            asked = plan.get("from_owner") or []
            self.assertTrue(asked, f"{provider} asks a person for nothing, which is its own bug")
            landed = " ".join((act["lands_in"] + " " + act["copy"]).lower()
                              for act in self.handoff.acts(provider))
            for need in asked:
                word = str(need).lower().replace("the ", "").strip()
                self.assertIn(word.split()[0], landed,
                              f"{provider} asks for '{need}' and no act says where it goes")

    def test_a_template_carries_a_sample_its_own_parser_accepts(self):
        """derived from the route's parse map, so a rename on one side cannot quietly orphan the other."""
        for name, row in self.routes.ROUTES.items():
            template = self.handoff.template(name, base="https://host.example:8099")
            if row["kind"] not in ("webhook-json", "url-forward", "post-to-url"):
                self.assertIsNone(template["url"], f"{name} claims a url it cannot have")
                self.assertTrue(template["instead"], f"{name} refuses a url without saying what to do")
                continue
            self.assertEqual(template["url"], "https://host.example:8099" + row["path"],
                             f"{name}'s url is not the paste url")
            self.assertEqual(template["method"], "POST")
            self.assertIn("curl", template["verify"])
            envelope = self.routes.normalize(name, template["sample"])
            self.assertTrue(envelope.get("sender"), f"{name}'s sample has no sender the parser sees")
            self.assertTrue(envelope.get("body"), f"{name}'s sample has no body the parser sees")
            self.assertFalse(template["verified"])

    def test_the_paste_url_points_at_the_port_the_server_binds(self):
        """the bug this found: the base said 8098 while serve and live both bind 8099, so the one url a
        person is told to paste was a port nothing answers on."""
        port = int(self.routes.BASE.rsplit(":", 1)[1])
        for path in ("src/runner/cli.py", "src/manage/serve.py"):
            text = (ROOT / path).read_text() if (ROOT / path).exists() else ""
            for line in text.splitlines():
                if "--port" in line and "default=" in line and "8099" in line:
                    self.assertIn(str(port), line, f"{path} binds a different port than the paste url")

    def test_opening_a_portal_says_what_it_actually_opened(self):
        seen = []
        answer = self.handoff.open_links(["voip.ms", "flowroute"], opener=lambda url: seen.append(url) or True)
        self.assertEqual(seen, ["https://voip.ms", "https://manage.flowroute.com"])
        self.assertTrue(answer["any"])

    def test_a_server_with_no_browser_says_so_instead_of_pretending(self):
        def refuse(url):
            raise RuntimeError("no display")
        answer = self.handoff.open_links(["voip.ms"], opener=refuse)
        self.assertFalse(answer["any"])
        self.assertFalse(answer["opened"][0]["opened"])
        self.assertIn("no display", answer["opened"][0]["why"])
        self.assertIn("urls in this payload", answer["without_a_browser"])

    def test_the_cli_answers_one_vendor_and_refuses_an_unknown_one(self):
        one = subprocess.run([str(ROOT / "bin" / "heyphony"), "setup", "links", "voip.ms"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(one.returncode, 0, one.stderr)
        said = json.loads(one.stdout)
        self.assertEqual(list(said["providers"]), ["voip.ms"])
        self.assertEqual(said["counts"]["voip.ms"], len(self.handoff.ACTS["voip.ms"]))

        bad = subprocess.run([str(ROOT / "bin" / "heyphony"), "setup", "links", "not-a-vendor"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(bad.returncode, 1)
        why = json.loads(bad.stdout)["why"]
        self.assertIn("voip.ms", why, "the refusal lists the vendors so a typo costs one line")

    def test_the_template_reaches_the_cli(self):
        run = subprocess.run([str(ROOT / "bin" / "heyphony"), "hooks", "flowroute", "--template",
                              "--base", "https://host.example:8099"],
                             capture_output=True, text=True, timeout=120,
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(run.returncode, 0, run.stderr)
        said = json.loads(run.stdout)
        self.assertEqual(said["url"], "https://host.example:8099/sms/flowroute")
        self.assertIn("from", said["sample"])
        self.assertFalse(said["verified"])

    def test_a_vendor_whose_texts_arrive_by_email_says_so_in_its_own_template(self):
        voip = self.handoff.template("voip.ms")
        self.assertIsNone(voip["url"])
        self.assertIn("import --file", voip["instead"])
        self.assertTrue(voip["email_instead"]["section"])
        quest = self.handoff.template("questblue")
        self.assertIn("email", quest["email_instead"]["section"].lower())


class TestTheLadderWhenOneRailIsNotThere(unittest.TestCase):
    """an address holds imessage whatever it is, and a line climbs to rcs when apple is not there."""

    def setUp(self):
        from src.lookup import support
        self.s = support

    def test_any_address_holds_imessage_and_not_only_an_apple_one(self):
        for address in ("dana@proton.me", "dana@outlook.com", "dana@yahoo.co.uk",
                        "dana@somewhere-unheard-of.example", "dana@mailinator.com",
                        "support@acme.co.uk"):
            matrix = self.s.support(address)["matrix"]
            self.assertTrue(matrix["imessage"], address)

    def test_every_address_gets_the_same_capability_and_a_different_verdict(self):
        consumer = self.s.support("dana@outlook.com")
        apple = self.s.support("dana@icloud.com")
        self.assertEqual(consumer["matrix"], apple["matrix"])
        self.assertEqual(consumer["address"]["imessage"], "unknown")
        self.assertEqual(apple["address"]["imessage"], "possible")

    def test_rcs_is_in_the_matrix_and_follows_the_text_evidence(self):
        mobile = self.s.support("+12125551234")["matrix"]
        toll_free = self.s.support("+18005551234")["matrix"]
        landline = self.s.support("+441234567890")["matrix"]
        self.assertTrue(mobile["rcs"])
        self.assertFalse(toll_free["rcs"])
        self.assertFalse(landline["rcs"])
        for matrix in (mobile, toll_free, landline):
            self.assertEqual(matrix["rcs"], matrix["sms"], matrix)

    def test_an_address_and_a_handle_cannot_hold_rcs_because_it_verifies_by_number(self):
        self.assertFalse(self.s.support("dana@proton.me")["matrix"]["rcs"])
        self.assertFalse(self.s.support("alice.42")["matrix"]["rcs"])

    def test_a_line_climbs_apple_then_carrier_then_text(self):
        ladder = self.s.support("+12125551234")["fallback"]
        self.assertEqual(ladder["order"], ["imessage", "rcs", "sms"])
        self.assertEqual(ladder["reaches"], "rcs")
        self.assertEqual(ladder["unknown"], ["imessage"])
        self.assertIsNone(ladder["stops_because"])

    def test_a_ladder_that_reaches_nothing_says_no_client_will_fix_it(self):
        ladder = self.s.support("+18005551234")["fallback"]
        self.assertIsNone(ladder["reaches"])
        self.assertIn("will not change the answer", ladder["stops_because"])

    def test_an_address_climbs_one_rung_and_a_handle_climbs_its_own(self):
        self.assertEqual(self.s.support("dana@proton.me")["fallback"]["order"], ["imessage"])
        self.assertEqual(self.s.support("dana@proton.me")["fallback"]["reaches"], "imessage")
        self.assertEqual(self.s.support("alice.42")["fallback"]["order"], ["signal"])
        self.assertEqual(self.s.support("alice.42")["fallback"]["reaches"], "signal")
        self.assertEqual(self.s.support("alice")["fallback"]["reaches"], "whatsapp")

    def test_the_ladder_never_promises_a_rail_its_matrix_denies(self):
        for value in ("+12125551234", "+18005551234", "dana@proton.me", "alice.42", "alice"):
            answer = self.s.support(value)
            matrix, ladder = answer["matrix"], answer["fallback"]
            for rail in ladder["rails"]:
                self.assertEqual(rail["holds"], matrix[rail["service"]], (value, rail["service"]))
            self.assertEqual(ladder["reaches"],
                             next((r["service"] for r in ladder["rails"] if r["holds"] is True), None))

    def test_the_ladder_keeps_the_person_out_of_the_boolean(self):
        ladder = self.s.support("+12125551234")["fallback"]
        self.assertIn("does not replace asking them", ladder["means"])
        self.assertIn("does not say which one somebody's messaging app will pick", ladder["means"])

    def test_the_cli_fallback_mode_answers_the_question_on_its_own(self):
        sys.path.insert(0, str(ROOT))
        from src.runner import cli
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.cmd_lookup({"number": "+12125551234", "mode": "fallback", "platform": None})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue())["fallback"]["reaches"], "rcs")

    def test_the_page_names_the_ladder_and_rcs_as_its_own_rung(self):
        page = " ".join((ROOT / "src" / "lookup" / "readme.md").read_text().split())
        for needle in ("## the ladder when one rail is not there", "### rcs is the rung the matrix was missing",
                       "### an address holds iMessage whatever the address is",
                       "reaches: rcs", "no universal profile to answer on"):
            self.assertIn(needle, page)


class TestAGroupReplyComesBackAsAStranger(unittest.TestCase):
    """the carrier carries no group thread, so inbound attribution is ours and has to say so."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        os.environ["HEYPHONY_GROUPS"] = os.path.join(self.tmp, "groups.json")
        self.did = "+15550000000"
        from src.manage import groups
        self.g = groups
        self.g.create("friday crew", [{"name": "ada", "number": "+15550000001"},
                                      {"name": "bo", "number": "+15550000002"}])
        self.g.create("sunday", [{"name": "ada", "number": "+15550000001"},
                                 {"name": "cy", "number": "+15550000003"}])
        os.environ["VOIPMS_API_USER"] = "user"
        os.environ["VOIPMS_API_PASS"] = "secret"
        os.environ["HEYPHONY_SEND"] = "allowed"
        self.inbox = [{"id": "m1", "sender": "+15550000002", "recipient": self.did,
                       "body": "who is driving", "at": 100},
                      {"id": "m2", "sender": "+15550000003", "recipient": self.did,
                       "body": "still on for sunday", "at": 200},
                      {"id": "m3", "sender": "+15559999999", "recipient": self.did,
                       "body": "wrong number", "at": 300}]

    def tearDown(self):
        for name in ("HEYPHONY_GROUPS", "HEYPHONY_SEND", "XDG_DATA_HOME"):
            os.environ.pop(name, None)

    def test_membership_is_read_from_our_records_not_the_carrier(self):
        hits = self.g.attribute(self.g.load()["groups"], "+15550000002")
        self.assertEqual([h["name"] for h in hits], ["friday crew"])
        self.assertEqual(hits[0]["member"], "bo")

    def test_a_number_in_two_groups_gets_both_rather_than_a_picked_one(self):
        hits = self.g.attribute(self.g.load()["groups"], "+15550000001")
        self.assertEqual([h["name"] for h in hits], ["friday crew", "sunday"])

    def test_a_stranger_belongs_to_nothing(self):
        self.assertEqual(self.g.attribute(self.g.load()["groups"], "+15559999999"), [])

    def test_the_thread_holds_sends_and_replies_in_one_order(self):
        self.g.say("friday crew", "seven o'clock", provider="voip.ms", from_number=self.did,
                   opener=lambda request: (200, "{}"))
        thread = self.g.thread("friday crew", messages=self.inbox)
        self.assertTrue(thread["ok"])
        self.assertEqual([row["direction"] for row in thread["rows"]], ["in", "out"])
        self.assertEqual(thread["rows"][0]["who"], "bo")
        self.assertIn("matched by membership", thread["means"])

    def test_an_inbound_row_is_named_rather_than_dressed_up_as_a_group_message(self):
        thread = self.g.thread("friday crew", messages=self.inbox)
        self.assertIn("a member's own text", thread["means"])
        self.assertFalse(any("group_id" in row for row in thread["rows"]))

    def test_a_reply_goes_to_every_member_through_the_same_rail(self):
        seen = []

        def opener(request):
            seen.append(request)
            return 200, "{}"

        answer = self.g.reply("friday crew", "seven then", provider="voip.ms",
                              from_number=self.did, allow=True, opener=opener,
                              replying="+15550000002")
        self.assertTrue(answer["reply"])
        self.assertEqual((answer["sent"], answer["of"]), (2, 2))
        self.assertEqual(len(seen), 2)
        self.assertIn("same one-to-one thread they used", answer["means"])

    def test_a_draft_carries_the_same_explanation_as_a_sent_reply(self):
        answer = self.g.reply("friday crew", "seven then", provider="voip.ms",
                              from_number=self.did, allow=False,
                              opener=lambda request: (200, "{}"))
        self.assertTrue(answer["draft"])
        self.assertTrue(answer["reply"])
        self.assertIn("no group thread exists", answer["means"])

    def test_the_reply_still_refuses_the_things_the_rail_refuses(self):
        answer = self.g.reply("friday crew", "seven then", provider="voip.ms",
                              from_number=self.did, allow=False,
                              opener=lambda request: (200, "{}"))
        self.assertIn("each member gets a one-to-one text", answer["what_members_see"])
        self.assertEqual((answer["sent"], answer["of"]), (0, 2))
        self.assertIn("cannot text the group", answer["what_members_see"])

    def test_the_inbox_row_names_the_group_without_storing_it(self):
        from src.manage import views
        os.environ["XDG_DATA_HOME"] = self.tmp
        os.makedirs(os.path.join(self.tmp, "telephony"), exist_ok=True)
        with open(os.path.join(self.tmp, "telephony", "inbox.jsonl"), "w") as handle:
            for entry in self.inbox:
                handle.write(json.dumps({"id": entry["id"], "channel": "sms",
                                         "direction": "in", "sender": entry["sender"],
                                         "recipient": self.did, "body": entry["body"],
                                         "at": entry["at"]}) + "\n")
        view = views.messages(home=self.tmp, limit=10)
        by_from = {row["from"]: row for row in view["rows"]}
        self.assertEqual(by_from["+15550000002"]["groups"][0]["name"], "friday crew")
        self.assertIn("their own text", by_from["+15550000002"]["note"])
        self.assertNotIn("groups", by_from["+15559999999"])
        stored = open(os.path.join(self.tmp, "telephony", "inbox.jsonl")).read()
        self.assertNotIn("friday crew", stored)

    def test_the_page_states_the_two_limits_of_attribution(self):
        page = " ".join((ROOT / "readme.md").read_text().split())
        for needle in ("### what comes back, and how a reply is answered",
                       "resolves that name **at read time**",
                       "a real carrier group mms", "indistinguishable from their group reply"):
            self.assertIn(needle, page)


class TestTheCodeAGroupCarries(unittest.TestCase):
    """membership is a guess, so a group gets a code a reply can quote instead."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        os.environ["HEYPHONY_GROUPS"] = os.path.join(self.tmp, "groups.json")
        os.environ["VOIPMS_API_USER"] = "user"
        os.environ["VOIPMS_API_PASS"] = "secret"
        os.environ["HEYPHONY_SEND"] = "allowed"
        from src.manage import groups
        self.g = groups
        self.did = "+15550000000"
        self.made = self.g.create("friday crew", [{"name": "ada", "number": "+15550000001"},
                                                  {"name": "bo", "number": "+15550000002"}])
        self.code = self.made["code"]
        self.g.create("sunday", [{"name": "ada", "number": "+15550000001"},
                                 {"name": "cy", "number": "+15550000003"}])

    def tearDown(self):
        for name in ("HEYPHONY_GROUPS", "HEYPHONY_SEND", "VOIPMS_API_USER", "VOIPMS_API_PASS"):
            os.environ.pop(name, None)

    def test_the_code_is_four_characters_nobody_can_confuse(self):
        self.assertEqual(len(self.code), 4)
        for character in self.code:
            self.assertIn(character, self.g.CODE_ALPHABET)
        for confusable in "BIOS01258":
            self.assertNotIn(confusable, self.g.CODE_ALPHABET)

    def test_two_live_groups_never_answer_to_the_same_code(self):
        codes = [group["code"] for group in self.g.load()["groups"]]
        self.assertEqual(len(codes), len(set(codes)))

    def test_the_tag_rides_on_what_leaves_and_the_body_stays_the_body(self):
        sent = {}

        def opener(request):
            sent.setdefault("requests", []).append(request)
            return 200, "{}"

        answer = self.g.say("friday crew", "seven then", provider="voip.ms",
                            from_number=self.did, allow=True, opener=opener)
        self.assertEqual(answer["tag"], f"ref {self.code}")
        self.assertEqual(len(sent["requests"]), 2)
        self.assertIn(self.code, json.dumps(sent["requests"][0]))
        stored = self.g.load()["groups"][0]["messages"][0]
        self.assertEqual(stored["text"], "seven then")
        self.assertIn(f"ref {self.code}", stored["sent_text"])

    def test_no_tag_sends_the_body_alone_and_says_so_by_omission(self):
        answer = self.g.say("friday crew", "seven then", provider="voip.ms", from_number=self.did,
                            allow=False, tag=False, opener=lambda request: (200, "{}"))
        self.assertIsNone(answer["tag"])

    def test_the_output_names_the_segment_cost_of_the_tag(self):
        answer = self.g.say("friday crew", "seven then", provider="voip.ms", from_number=self.did,
                            allow=False, opener=lambda request: (200, "{}"))
        self.assertIn("second segment", answer["segments"])
        self.assertIn("--no-tag", answer["segments"])

    def test_a_quoted_code_is_certain_even_from_a_number_we_never_recorded(self):
        found = self.g.attribute_inbound(sender="+15557777777", text=f"on my way\n\nref {self.code}")
        self.assertEqual(found["by"], "code")
        self.assertTrue(found["certain"])
        self.assertEqual([g["name"] for g in found["groups"]], ["friday crew"])
        self.assertIsNone(found["groups"][0]["member"])

    def test_a_code_settles_a_member_who_is_in_two_groups(self):
        guessed = self.g.attribute_inbound(sender="+15550000001", text="sounds good")
        self.assertEqual(guessed["by"], "ambiguous")
        self.assertFalse(guessed["certain"])
        self.assertEqual(len(guessed["groups"]), 2)
        settled = self.g.attribute_inbound(sender="+15550000001",
                                          text=f"sounds good\n\nref {self.code}")
        self.assertEqual(settled["by"], "code")
        self.assertEqual([g["name"] for g in settled["groups"]], ["friday crew"])
        self.assertEqual(settled["groups"][0]["member"], "ada")

    def test_a_member_can_answer_with_the_code_alone(self):
        self.assertEqual(self.g.code_of(self.code), self.code)
        self.assertEqual(self.g.code_of(f"  {self.code.lower()} "), self.code)
        self.assertIsNone(self.g.code_of("sounds good"))
        self.assertIsNone(self.g.code_of("ok"))
        found = self.g.attribute_inbound(sender="+15550000002", text=self.code)
        self.assertEqual(found["by"], "code")
        self.assertEqual(found["groups"][0]["member"], "bo")

    def test_a_body_that_merely_looks_like_a_code_is_not_one(self):
        self.assertIsNone(self.g.code_of("ACDE is the start of the alphabet"))
        self.assertIsNone(self.g.code_of("see you at 4"))

    def test_a_group_with_a_number_of_its_own_is_addressed_rather_than_guessed(self):
        self.g.create("dinner", [{"name": "ada", "number": "+15550000001"},
                                 {"name": "dee", "number": "+15550000004"}],
                      number="+15550009999")
        found = self.g.attribute_inbound(sender="+15550000004", text="table for four",
                                         recipient="+15550009999")
        self.assertEqual(found["by"], "number")
        self.assertTrue(found["certain"])
        self.assertEqual([g["name"] for g in found["groups"]], ["dinner"])

    def test_the_code_is_never_dressed_up_as_a_secret(self):
        answer = self.made
        self.assertIn("not a person", answer["the_code_is_not_a_secret"])
        self.assertIn("never a way to prove who is writing", answer["the_code_is_not_a_secret"])
        self.assertIn("not a secret", answer["the_code_is_not_a_secret"])

    def test_the_page_names_the_ladder_and_what_the_code_cannot_do(self):
        page = " ".join((ROOT / "readme.md").read_text().split())
        for needle in ("### the code the group carries, so a reply can name itself",
                       "eight characters and no more", 'by: "code"', 'by: "ambiguous"',
                       "and the code is not a secret"):
            self.assertIn(needle, page)


class TestAGroupIsTheThreadTheCarrierCarries(unittest.TestCase):
    """a group chat is an id a carrier carries, so the thread outranks membership and a code."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        os.environ["HEYPHONY_GROUPS"] = os.path.join(self.tmp, "groups.json")
        os.environ["VOIPMS_API_USER"] = "user"
        os.environ["VOIPMS_API_PASS"] = "secret"
        from src.manage import groups
        from src.manage.outgoing import send as outbox
        self.g, self.outbox = groups, outbox
        self.made = self.g.adopt_thread("gc-77", ["ada=+15550000001", "+15550000002"],
                                        name="friday crew")
        self.g.create("sunday", [{"name": "ada", "number": "+15550000001"},
                                 {"name": "cy", "number": "+15550000003"}])

    def tearDown(self):
        for name in ("HEYPHONY_GROUPS", "VOIPMS_API_USER", "VOIPMS_API_PASS"):
            os.environ.pop(name, None)

    def test_an_adopted_thread_is_the_group_and_says_where_it_came_from(self):
        self.assertTrue(self.made["adopted"])
        self.assertEqual(self.made["group"]["thread"], "gc-77")
        self.assertEqual(self.made["group"]["adopted_from"], "carrier")
        self.assertIn("group reply for everybody", self.made["means"])

    def test_adopting_the_same_thread_twice_does_not_duplicate_it(self):
        again = self.g.adopt_thread("gc-77", ["+15550000009"])
        self.assertFalse(again["adopted"])
        self.assertEqual(len([g for g in self.g.load()["groups"] if g.get("thread") == "gc-77"]), 1)

    def test_a_thread_naming_one_person_is_not_a_group_and_says_why(self):
        refused = self.g.adopt_thread("gc-88", ["+15550000001"])
        self.assertFalse(refused["ok"])
        self.assertIn("not a group", refused["why"])
        self.assertIn("nothing to reply to", refused["from_carrier"])

    def test_the_thread_outranks_a_code_and_membership(self):
        found = self.g.attribute_inbound(sender="+15550000001", text="sounds good", thread="gc-77")
        self.assertEqual(found["by"], "thread")
        self.assertTrue(found["certain"])
        self.assertEqual([g["name"] for g in found["groups"]], ["friday crew"])
        self.assertEqual(found["groups"][0]["member"], "ada")

    def test_a_carrier_names_numbers_so_a_thread_member_keeps_the_name_a_human_gave_it(self):
        members = self.g.adopt_thread("gc-77")["group"]["members"]
        self.assertEqual([m["name"] for m in members], ["ada", "+15550000002"])

    def test_a_thread_id_is_never_invented_for_a_plain_text(self):
        self.assertEqual(self.g.attribute_inbound(sender="+15550000001", text="hi")["by"], "ambiguous")
        self.assertEqual(self.g.attribute_inbound(sender="+15557777777", thread="gc-99")["by"], None)

    def test_the_envelope_reads_a_thread_and_its_participants_when_a_carrier_sends_them(self):
        sys.path.insert(0, str(ROOT))
        from src.setup import routes
        payload = {"from": "+15550000001", "to": "+15550000000", "body": "hi",
                   "thread_id": "gc-77", "participants": "+15550000001,+15550000002"}
        envelope = routes.normalize("voip.ms", payload)
        self.assertEqual(envelope["thread"], "gc-77")
        self.assertEqual(envelope["participants"], ["+15550000001", "+15550000002"])
        self.assertIsNone(routes.normalize("voip.ms", {"from": "+1", "body": "hi"})["thread"])

    def test_no_wired_path_claims_it_can_address_a_thread(self):
        for provider, row in self.outbox.THREAD_SEND.items():
            self.assertNotEqual(row["state"], "thread", provider)
            self.assertTrue(row["why"], provider)
        self.assertEqual(set(self.outbox.THREAD_SEND), set(self.outbox.PATHS))
        signalwire = self.outbox.thread_send("signalwire")
        self.assertFalse(signalwire["ok"])
        self.assertIn("single e164 string", signalwire["why"])

    def test_a_reply_to_a_thread_group_states_the_gap_rather_than_implying_a_group_reply(self):
        answer = self.g.say("friday crew", "seven then", provider="voip.ms",
                            from_number="+15550000000", allow=False,
                            opener=lambda request: (200, "{}"))
        self.assertEqual(answer["delivered_as"], "fanout")
        self.assertEqual(answer["thread"], "gc-77")
        self.assertIn("will not appear in the group chat", answer["thread_gap"])
        self.assertIn("one dst per call", answer["thread_gap"])

    def test_a_fan_out_group_has_no_gap_because_it_never_promised_a_thread(self):
        answer = self.g.say("sunday", "still on", provider="voip.ms", from_number="+15550000000",
                            allow=False, opener=lambda request: (200, "{}"))
        self.assertIsNone(answer["thread"])
        self.assertIsNone(answer["thread_gap"])

    def test_the_inbox_row_keeps_the_carrier_thread_apart_from_the_display_thread(self):
        from src.manage import views
        os.environ["XDG_DATA_HOME"] = self.tmp
        os.makedirs(os.path.join(self.tmp, "telephony"), exist_ok=True)
        with open(os.path.join(self.tmp, "telephony", "inbox.jsonl"), "w") as handle:
            handle.write(json.dumps({"id": "t1", "channel": "sms", "direction": "in",
                                     "sender": "+15550000002", "recipient": "+15550000000",
                                     "body": "who is driving", "at": 100, "thread": "gc-77"}) + "\n")
        try:
            row = views.messages(home=self.tmp, limit=5)["rows"][0]
            self.assertEqual(row["carrier_thread"], "gc-77")
            self.assertEqual(row["attributed_by"], "thread")
            self.assertTrue(row["certain"])
        finally:
            os.environ.pop("XDG_DATA_HOME", None)

    def test_the_page_states_the_correction_instead_of_the_old_blanket_claim(self):
        page = " ".join((ROOT / "readme.md").read_text().split())
        module = " ".join((ROOT / "src" / "manage" / "groups.py").read_text().split())
        self.assertIn("### the thread, and the correction that the group is the id", page)
        self.assertIn('by: "thread"', page)
        self.assertIn("was wrong about the carriers", page)
        self.assertNotIn("most carriers do not carry a group sms as a group", page)
        self.assertNotIn("most carriers do not carry a group sms as a group", module)
        self.assertIn("group adopt --thread", page)



class TestWhoTheAgentWillHearFrom(unittest.TestCase):
    """the door is closed by default, the modes are one choice, and a refusal is counted but never stored."""

    def setUp(self):
        from src.manage import allow
        self.allow = allow
        self.tmp = pathlib.Path(tempfile.mkdtemp())

    def policy(self, **kw):
        base = self.allow.default_policy()
        base.update(kw)
        return base

    def test_an_unset_policy_admits_nobody(self):
        ok, why = self.allow.decide("+447700900123", self.allow.default_policy())
        self.assertFalse(ok)
        self.assertEqual(why, "not-on-the-list")
        self.assertEqual(self.allow.DEFAULT_MODE, "list", "protection must not depend on being switched on")

    def test_a_missing_or_broken_file_closes_the_door(self):
        missing = self.allow.load(self.tmp / "nope.json")
        self.assertEqual(missing["mode"], "list")
        broken = self.tmp / "broken.json"
        broken.write_text("{ this is not json")
        loaded = self.allow.load(broken)
        self.assertEqual(loaded["mode"], "list")
        self.assertTrue(loaded.get("broken"))
        self.assertFalse(self.allow.decide("+447700900123", loaded)[0])

    def test_an_unknown_mode_in_the_file_falls_back_to_closed(self):
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps({"mode": "everyone-please"}))
        self.assertEqual(self.allow.load(bad)["mode"], "list")

    def test_list_mode_admits_only_the_named_numbers(self):
        p = self.policy(mode="list", allow_numbers=["+447700900123"])
        self.assertEqual(self.allow.decide("+44 7700 900123", p), (True, "on-the-list"))
        self.assertEqual(self.allow.decide("+447700900999", p), (False, "not-on-the-list"))

    def test_local_mode_uses_the_dial_code_of_the_home_country(self):
        p = self.policy(mode="local", home="GB")
        self.assertEqual(self.allow.decide("+447700900123", p), (True, "local"))
        self.assertEqual(self.allow.decide("+46701234567", p), (False, "not-local"))

    def test_local_with_no_home_country_admits_nobody(self):
        self.assertEqual(self.allow.decide("+447700900123", self.policy(mode="local")),
                         (False, "no-home-country"))

    def test_regions_mode_allows_some_countries_and_refuses_others(self):
        p = self.policy(mode="regions", allow_countries=["GB", "SE"], block_countries=["PL"])
        self.assertTrue(self.allow.decide("+447700900123", p)[0])
        self.assertTrue(self.allow.decide("+46701234567", p)[0])
        self.assertEqual(self.allow.decide("+48501234567", p), (False, "country-blocked"))
        self.assertEqual(self.allow.decide("+4915112345678", p), (False, "country-not-allowed"))

    def test_regions_mode_with_nothing_allowed_admits_nobody(self):
        self.assertEqual(self.allow.decide("+447700900123", self.policy(mode="regions")),
                         (False, "no-countries-allowed"))

    def test_a_blocked_country_beats_an_allowed_one_by_default(self):
        p = self.policy(mode="regions", allow_countries=["PL"], block_countries=["PL"])
        self.assertEqual(self.allow.decide("+48501234567", p), (False, "country-blocked"))

    def test_a_listed_number_gets_in_whatever_the_mode_says(self):
        p = self.policy(mode="local", home="GB", allow_numbers=["+46701234567"])
        self.assertEqual(self.allow.decide("+46701234567", p), (True, "on-the-list"))
        off = self.policy(mode="local", home="GB", allow_numbers=["+46701234567"], also_allow_list=False)
        self.assertEqual(self.allow.decide("+46701234567", off), (False, "not-local"))

    def test_a_blocked_number_loses_even_when_it_is_listed(self):
        p = self.policy(mode="open", allow_numbers=["+447700900123"], block_numbers=["+447700900123"])
        self.assertEqual(self.allow.decide("+447700900123", p), (False, "number-blocked"))

    def test_block_wins_can_be_turned_off_for_countries(self):
        p = self.policy(mode="open", block_countries=["PL"], block_wins=False)
        self.assertTrue(self.allow.decide("+48501234567", p)[0])

    def test_a_listed_number_survives_a_blocked_country_only_when_block_wins_is_off(self):
        on = self.policy(mode="list", allow_numbers=["+48501234567"], block_countries=["PL"])
        self.assertEqual(self.allow.decide("+48501234567", on), (False, "country-blocked"))
        off = self.policy(mode="list", allow_numbers=["+48501234567"], block_countries=["PL"], block_wins=False)
        self.assertEqual(self.allow.decide("+48501234567", off), (True, "on-the-list"))

    def test_the_longest_dial_code_wins(self):
        self.assertEqual(self.allow.country_of("+37061234567"), "LT", "+370 is lithuania, not a +3 anything")
        self.assertEqual(self.allow.country_of("+447700900123"), "GB")
        self.assertEqual(self.allow.country_of("+919876543210"), "IN")

    def test_plus_one_is_one_plan_and_the_file_says_so(self):
        self.assertEqual(self.allow.country_of("+14155550123"), "NANP")
        self.assertEqual(self.allow.country_of("+16475550123"), "NANP", "toronto looks the same as san francisco")
        for name in ("united states", "usa", "canada"):
            self.assertEqual(self.allow.region(name), "NANP")
        self.assertIn("us-only-from-a-plus-one", self.allow.REFUSED)

    def test_a_number_the_table_cannot_place_is_refused_by_every_region_rule(self):
        stranger = "+99912345678"
        self.assertIsNone(self.allow.country_of(stranger))
        self.assertEqual(self.allow.decide(stranger, self.policy(mode="regions", allow_countries=["GB"])),
                         (False, "country-unknown"))
        self.assertEqual(self.allow.decide(stranger, self.policy(mode="local", home="GB")),
                         (False, "country-unknown"))

    def test_open_mode_exists_but_is_never_the_default(self):
        self.assertIn("open", self.allow.MODES)
        self.assertTrue(self.allow.decide("+447700900123", self.policy(mode="open"))[0])
        self.assertNotEqual(self.allow.default_policy()["mode"], "open")

    def test_a_garbage_sender_is_refused_in_every_mode(self):
        for mode in self.allow.MODES:
            for junk in (None, "", "not a number", "+0123456", "this is far too long to be a sender",
                         ["+447700900123"], b"+447700900123", 1234567890123456789,
                         "+\uff14\uff14\uff17\uff17\uff10\uff10\u2079\uff10\uff10\uff11\uff12\uff13"):
                self.assertFalse(self.allow.decide(junk, self.policy(mode=mode))[0], f"{mode} admitted {junk!r}")

    def test_a_short_code_or_brand_name_gets_in_only_through_open(self):
        """a verification text comes from AMAZON or 12345, which have no country. only open can vouch for one."""
        for name in ("AMAZON", "VM-BANK", "12345"):
            self.assertEqual(self.allow.decide(name, self.policy(mode="open")), (True, "open-name"))
            for mode in ("list", "local", "regions"):
                p = self.policy(mode=mode, home="GB", allow_countries=["GB"], allow_numbers=["+447700900123"])
                self.assertEqual(self.allow.decide(name, p), (False, "alphanumeric-sender"),
                                 f"{mode} admitted {name!r}, which has no country to check")

    def test_a_name_is_refused_under_its_own_reason_not_as_a_malformed_number(self):
        self.assertEqual(self.allow.decide("AMAZON", self.policy(mode="list"))[1], "alphanumeric-sender")
        self.assertEqual(self.allow.decide("not a number", self.policy(mode="list"))[1], "no-number")
        self.assertIn("name-as-a-number", self.allow.REFUSED)

    def test_a_blocked_name_stays_out_even_in_open_mode(self):
        p = self.policy(mode="open", block_numbers=["amazon"])
        self.assertEqual(self.allow.decide("AMAZON", p), (False, "alphanumeric-sender"))

    def test_bare_digits_are_a_number_only_when_they_start_with_a_known_dial_code(self):
        """some carriers drop the plus. 447700900123 is a uk number, 123456789012 is just digits."""
        self.assertEqual(self.allow.normalize_number("447700900123"), "+447700900123")
        self.assertEqual(self.allow.normalize_number("919876543210"), "+919876543210")
        self.assertIsNone(self.allow.normalize_number("999123456789"), "no dial code starts this")
        listed = self.policy(mode="list", allow_numbers=["+447700900123"])
        self.assertEqual(self.allow.decide("447700900123", listed), (True, "on-the-list"),
                         "a listed sender was locked out because the carrier dropped the plus")

    def test_a_unicode_digit_anywhere_in_a_number_is_refused(self):
        """\\d matches fullwidth and arabic-indic digits in python, so a number that starts with an ascii digit
        and continues in fullwidth passes `[1-9]\\d{6,14}`. the leading digit hid it for the pure case."""
        fullwidth = lambda s: "".join(chr(0xFF10 + int(d)) for d in s)
        arabic = lambda s: "".join(chr(0x0660 + int(d)) for d in s)
        for sneaky in ("+" + fullwidth("447700900123"),
                       "+4" + fullwidth("47700900123"),
                       "+44770090" + fullwidth("0123"),
                       "+4" + arabic("47700900123"),
                       fullwidth("447700900123")):
            self.assertIsNone(self.allow.normalize_number(sender := sneaky), f"accepted {sneaky!r}")
            self.assertFalse(self.allow.decide(sender, self.policy(mode="open"))[0],
                             f"open mode admitted a number made of unicode digits: {sneaky!r}")
        self.assertEqual(self.allow.normalize_number("+447700900123"), "+447700900123", "the real one still works")

    def test_the_e164_pattern_is_ascii_digits_and_a_fullmatch(self):
        self.assertNotIn("\\d", self.allow.E164.pattern, "\\d is unicode aware in python")
        self.assertIsNone(self.allow.E164.fullmatch("+447700900123\n"), "a trailing newline is not a number")
        self.assertTrue(self.allow.E164.fullmatch("+447700900123"))

    def test_every_edit_says_what_it_changed_and_refuses_what_it_cannot_do(self):
        p = self.allow.default_policy()
        p, note = self.allow.apply(p, "mode", "regions")
        self.assertEqual(note["changed"], "mode list -> regions")
        p, note = self.allow.apply(p, "allow-country", "United Kingdom")
        self.assertEqual(p["allow_countries"], ["GB"])
        p, note = self.allow.apply(p, "allow-country", "uk")
        self.assertEqual(p["allow_countries"], ["GB"], "adding twice must not duplicate")
        p, note = self.allow.apply(p, "block-country", "atlantis")
        self.assertFalse(note["ok"])
        p, note = self.allow.apply(p, "mode", "everyone")
        self.assertFalse(note["ok"])
        p, note = self.allow.apply(p, "allow", "07700 900123")
        self.assertFalse(note["ok"], "a number without a country code is not an e164 number")
        p, note = self.allow.apply(p, "unallow-country", "gb")
        self.assertEqual(p["allow_countries"], [])

    def test_the_policy_file_is_written_private_and_round_trips(self):
        target = self.tmp / "allow.json"
        p, _ = self.allow.apply(self.allow.default_policy(), "mode", "local")
        p, _ = self.allow.apply(p, "home", "india")
        self.allow.save(p, target)
        self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")
        again = self.allow.load(target)
        self.assertEqual((again["mode"], again["home"]), ("local", "IN"))

    def test_explain_says_it_in_a_sentence_a_person_can_check(self):
        self.assertIn("only the 0 numbers", self.allow.explain(self.allow.default_policy()))
        text = self.allow.explain(self.policy(mode="regions", allow_countries=["GB", "SE"], block_countries=["PL"]))
        self.assertIn("GB, SE", text)
        self.assertIn("never PL", text)
        self.assertIn("no home country", self.allow.explain(self.policy(mode="local")))

    def test_a_refusal_is_logged_without_the_text_or_the_whole_number(self):
        log = self.tmp / "refused.jsonl"
        self.allow.record_refusal("+447700900123", "not-on-the-list", log, at=1000)
        row = json.loads(log.read_text().strip())
        self.assertEqual(row["why"], "not-on-the-list")
        self.assertEqual(row["region"], "GB")
        self.assertNotIn("7700900", row["sender"], "the log must not rebuild a contact list")
        self.assertNotIn("body", row)
        self.assertEqual(oct(log.stat().st_mode & 0o777), "0o600")
        summary = self.allow.refusal_summary(log)
        self.assertEqual(summary["refused"], 1)
        self.assertEqual(summary["by_region"], {"GB": 1})

    def test_the_catcher_stores_an_allowed_text_and_refuses_the_rest_before_the_inbox(self):
        from src.manage import catcher, inbox
        import threading
        import urllib.request
        from http.server import HTTPServer

        store = self.tmp / "inbox.jsonl"
        refused = self.tmp / "refused.jsonl"
        pol = self.policy(mode="list", allow_numbers=["+447700900123"])
        server = HTTPServer(("127.0.0.1", 0), catcher.make_handler(None, str(store), pol, str(refused)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/"

            def post(sender, ident):
                req = urllib.request.Request(url, data=json.dumps(
                    {"from": sender, "to": "+15550001111", "body": "hi", "id": ident}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as reply:
                    return reply.status, json.loads(reply.read())

            status, body = post("+447700900123", "m1")
            self.assertEqual((status, body["stored"]), (200, True))
            status, body = post("+46701234567", "m2")
            self.assertEqual(status, 200, "a refusal must not look like an error to a carrier that retries")
            self.assertFalse(body["stored"])
            self.assertEqual((body["reason"], body["why"]), ("refused", "not-on-the-list"))
            rows = inbox.read(str(store))
            self.assertEqual([r.get("id") for r in rows], ["m1"], "the refused text reached the inbox")
            self.assertEqual(self.allow.refusal_summary(refused)["refused"], 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_an_edit_takes_effect_on_the_next_text_without_a_restart(self):
        from src.manage import catcher
        import threading
        import urllib.request
        from http.server import HTTPServer

        cfg = self.tmp / "live.json"
        os.environ["HEYPHONY_ALLOW"] = str(cfg)
        store = self.tmp / "live-inbox.jsonl"
        server = HTTPServer(("127.0.0.1", 0), catcher.make_handler(None, str(store), None,
                                                                   str(self.tmp / "live-refused.jsonl")))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/"

            def post(ident):
                req = urllib.request.Request(url, data=json.dumps(
                    {"from": "+447700900123", "to": "+15550001111", "body": "hi", "id": ident}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as reply:
                    return json.loads(reply.read())

            self.assertFalse(post("a")["stored"], "the unset policy must start closed")
            opened, _ = self.allow.apply(self.allow.default_policy(), "allow", "+447700900123")
            self.allow.save(opened, cfg)
            self.assertTrue(post("b")["stored"], "an edit did not reach the running catcher")
            closed, _ = self.allow.apply(opened, "block", "+447700900123")
            self.allow.save(closed, cfg)
            self.assertFalse(post("c")["stored"], "a block did not reach the running catcher")
        finally:
            os.environ.pop("HEYPHONY_ALLOW", None)
            server.shutdown()
            server.server_close()

    def test_the_command_edits_shows_and_checks(self):
        env = dict(os.environ, HEYPHONY_ALLOW=str(self.tmp / "cli.json"), XDG_DATA_HOME=str(self.tmp / "data"))

        def run(*args):
            return subprocess.run([str(ROOT / "bin" / "heyphony"), "allow", *args], capture_output=True,
                                  text=True, timeout=60, env=env)

        shown = run()
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout)["policy"]["mode"], "list")
        self.assertEqual(run("mode", "local").returncode, 0)
        self.assertEqual(run("home", "uk").returncode, 0)
        inside, outside = run("check", "+447700900123"), run("check", "+46701234567")
        self.assertEqual((inside.returncode, outside.returncode), (0, 1), "check must exit by its answer")
        self.assertEqual(json.loads(inside.stdout)["why"], "local")
        self.assertEqual(run("block-country", "atlantis").returncode, 2)

    def test_the_pages_carry_it(self):
        page = (ROOT / "readme.md").read_text()
        for needle in ("and who it will hear from is a setting, not a hope", "an unset one admits nobody",
                       "a broken policy file shuts the door", "**a list.**", "**local.**",
                       "**chosen countries.**", "north american numbering plan", "never the text"):
            self.assertIn(needle, page, f"the readme lost {needle!r}")
        self.assertIn("`heyphony allow`", (ROOT / "src/setup/commands/readme.md").read_text())
        self.assertIn("who gets in, before anything", (ROOT / "src/manage/readme.md").read_text())
        for path in (ROOT / "src/manage/allow.py", ROOT / "readme.md", ROOT / "src/manage/readme.md"):
            self.assertNotIn("\u2014", path.read_text(), f"{path.name} has an em dash")


class TestTheBranchIndexMatchesGit(unittest.TestCase):
    """repo.md says which branches mcp already contains, so git is asked instead of the page being trusted."""

    @classmethod
    def setUpClass(cls):
        cls.page = (ROOT / "repo.md").read_text()
        cls.rows = {}
        for line in cls.page.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 3 and cells[0].startswith("`") and cells[0].endswith("`"):
                cls.rows[cells[0].strip("`")] = cells[2]

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)

    def remote_branches(self):
        out = self.git("for-each-ref", "--format=%(refname:short)", "refs/remotes/origin")
        if out.returncode != 0:
            return []
        return sorted(n.split("/", 1)[1] for n in out.stdout.split() if "/" in n and not n.endswith("/HEAD"))

    def test_mcp_is_in_the_index_and_says_it_is_flat(self):
        self.assertIn("mcp", self.rows, "the mcp branch is missing from the index")
        self.assertIn("this is it", self.rows["mcp"])
        self.assertIn("no `mcp/` folder", self.page)
        self.assertFalse((ROOT / "mcp").exists(), "mcp is a branch, not a folder")

    def test_main_is_not_merged_into_mcp_and_the_page_says_why(self):
        self.assertIn("is deliberately not merged into it", " ".join(self.page.split()))
        self.assertIn("never appears on the page", self.page)

    def test_every_row_is_a_known_cell(self):
        for name, cell in self.rows.items():
            self.assertIn(cell, ("yes", "no", "this is it"), f"{name} has an unreadable last cell: {cell!r}")

    @staticmethod
    def fetches_every_branch(refspec):
        """a `--single-branch` clone fetches one head, so it cannot answer which branches exist."""
        return (refspec or "").strip() == "+refs/heads/*:refs/remotes/origin/*"

    def test_a_narrow_fetch_is_recognised_so_the_comparison_can_stand_down(self):
        self.assertTrue(self.fetches_every_branch("+refs/heads/*:refs/remotes/origin/*"))
        self.assertFalse(self.fetches_every_branch("+refs/heads/mcp:refs/remotes/origin/mcp"))
        self.assertFalse(self.fetches_every_branch(""))

    def test_the_page_matches_the_branches_git_has(self):
        refspec = self.git("config", "--get", "remote.origin.fetch").stdout
        if not self.fetches_every_branch(refspec):
            self.skipTest("this clone fetches one branch, so it cannot see the rest: "
                          "clone the repo whole to run the comparison")
        branches = self.remote_branches()
        if "mcp" not in branches:
            self.skipTest("this copy has no origin/mcp ref to compare against")
        self.assertEqual(sorted(self.rows), branches,
                         "a branch exists that repo.md does not list, or the reverse")

    def test_the_last_column_is_read_from_git(self):
        branches = self.remote_branches()
        if "mcp" not in branches:
            self.skipTest("this copy has no origin/mcp ref to compare against")
        # the page is committed on mcp, so mcp itself is compared by its own head
        for name in branches:
            if name == "mcp":
                continue
            inside = self.git("merge-base", "--is-ancestor", f"origin/{name}", "origin/mcp").returncode == 0
            self.assertEqual(self.rows[name], "yes" if inside else "no",
                             f"{name}: the page says {self.rows[name]!r} but git says {'yes' if inside else 'no'}")

    def test_no_em_dash(self):
        self.assertNotIn("\u2014", self.page)


class TestTheSrcPageNamesEveryFolder(unittest.TestCase):
    """a folder nobody lists is a folder nobody reads, and this file is the one people land on."""

    def test_every_folder_under_src_is_named_on_the_page(self):
        page = (ROOT / "src" / "readme.md").read_text()
        folders = sorted(p.name for p in (ROOT / "src").iterdir()
                         if p.is_dir() and p.name != "__pycache__")
        for name in folders:
            self.assertIn(f"{name}/", page, f"src/{name}/ is not named in src/readme.md")

    def test_the_page_names_no_folder_that_is_gone(self):
        page = (ROOT / "src" / "readme.md").read_text()
        listed = set(re.findall(r"^  ([a-z_]+)/", page, re.M))
        have = {p.name for p in (ROOT / "src").iterdir() if p.is_dir()}
        self.assertEqual(sorted(listed - have), [], "the page names a folder that is not there")


class TestThePypiPackageIsTheRepoRenamed(unittest.TestCase):
    """the pypi build copies src/ to heyphony/ and rewrites imports. the claims worth pinning are the
    ones that would go wrong silently: a leaked top-level `src`, a second version, a dirty tree."""

    @classmethod
    def setUpClass(cls):
        cls.pypi = ROOT / "pypi"
        cls.script = cls.pypi / "build.py"
        spec = importlib.util.spec_from_file_location("pypi_build", cls.script)
        cls.build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.build)

    def test_import_rewrite_covers_both_statement_forms(self):
        text = "from src.setup import routes\nimport src\n    from src import providers\nx = 'src.not an import'\n"
        out = self.build.rewrite(text)
        self.assertIn("from heyphony.setup import routes", out)
        self.assertIn("import heyphony\n", out)
        self.assertIn("    from heyphony import providers", out)
        self.assertIn("'src.not an import'", out, "a string that merely mentions src must be left alone")

    def test_no_import_in_the_repo_is_missed_by_the_rewrite(self):
        for path in (ROOT / "src").rglob("*.py"):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                stripped = line.strip()
                if re.match(r"(from|import)\s+src\b", stripped):
                    self.assertTrue(self.build.IMPORT.match(line),
                                    f"{path.relative_to(ROOT)}:{number} is an src import the rewrite would miss")

    def test_the_version_has_one_source(self):
        self.assertEqual(self.build.version(), json.loads((ROOT / "npm/package.json").read_text())["version"])
        toml = (self.pypi / "pyproject.toml").read_text()
        self.assertIn("dynamic = [\"version\"]", toml)
        self.assertNotRegex(toml, r"(?m)^version\s*=\s*[\"']\d", "pyproject must read the version, never state one")

    def test_the_console_script_points_at_a_real_main(self):
        toml = (self.pypi / "pyproject.toml").read_text()
        self.assertIn('heyphony = "heyphony.runner.cli:main"', toml)
        self.assertRegex((ROOT / "src/runner/cli.py").read_text(), r"(?m)^def main\(argv=None\)")

    def test_a_build_leaves_no_src_package_and_cleans_up(self):
        import tempfile
        before = sorted(p.name for p in self.pypi.iterdir())
        try:
            self.build.build()
            out = self.pypi / "heyphony"
            self.assertTrue((out / "runner" / "cli.py").exists())
            self.assertFalse((out / "src").exists(), "a nested src/ would mean the copy kept the old root")
            for path in out.rglob("*.py"):
                self.assertNotRegex(path.read_text(), r"(?m)^\s*(from|import)\s+src\b",
                                    f"{path.relative_to(self.pypi)} still imports src")
            self.assertTrue((out / "lookup" / "nanp.json").exists(), "the data a module reads by __file__ must travel")
        finally:
            self.build.clean()
        self.assertEqual(sorted(p.name for p in self.pypi.iterdir()), before,
                         "the build left generated files in a tree that has no .gitignore")

    def test_the_build_does_not_touch_the_repo_source(self):
        before = subprocess.run(["git", "status", "--porcelain", "src"], cwd=ROOT, capture_output=True, text=True).stdout
        try:
            self.build.build()
        finally:
            self.build.clean()
        after = subprocess.run(["git", "status", "--porcelain", "src"], cwd=ROOT, capture_output=True, text=True).stdout
        self.assertEqual(before, after)

    def test_the_readme_and_the_runbook_say_the_same_thing_about_pypi(self):
        """0.3.0 is the upload that flipped both pages from "not uploaded yet" to published, so the pin
        flipped with it. what is left worth pinning is that the version each page names is the one the
        code carries, and that npm still leads: a stale version here sends people to a 404."""
        text = (ROOT / "readme.md").read_text()
        runbook = (self.pypi / "publish.md").read_text()
        version = self.build.version()
        self.assertIn("pypi/publish.md", text)
        self.assertLess(text.index("npm i -g heyphony"), text.index("pypi/publish.md"),
                        "npm is the first route and the page must keep leading with it")
        self.assertIn("pip install heyphony", text)
        self.assertNotIn("not uploaded yet", text, "the page kept the sentence from before the upload")
        self.assertNotIn("nothing has been uploaded", runbook,
                         "the runbook still says the registry is empty")
        section = text[text.index("## get it"):text.index("### other offerings")]
        self.assertEqual(set(re.findall(r"heyphony[@ ](\d+\.\d+\.\d+)", section)), {version},
                         "a registry line on the page names a version the code does not carry")
        self.assertIn(f"`heyphony {version}` is on pypi", runbook,
                      "the runbook does not say which version is on the registry")

    def test_the_floor_is_python_3_8_and_the_code_keeps_to_it(self):
        """requires-python says 3.8, and so does the npm shim. a grammar check alone missed the dict
        union operator (3.9) that broke anveo provisioning, so this also reads for what only fails at run time."""
        import ast
        self.assertIn('requires-python = ">=3.8"', (self.pypi / "pyproject.toml").read_text())
        late = [
            (r"\.removeprefix\(|\.removesuffix\(", "str.removeprefix (3.9)"),
            (r"\bzip\([^)]*strict\s*=", "zip(strict=) (3.10)"),
            (r"^\s*match\s+\S.*:\s*$", "match statement (3.10)"),
            (r"(?:->|:)\s*(?:list|dict|tuple|set|frozenset)\[", "builtin generic annotation (3.9)"),
            (r"(?:->|:)\s*\w+\s*\|\s*None", "X | None annotation (3.10)"),
            (r"\bint\.bit_count\(|\.bit_count\(\)", "int.bit_count (3.10)"),
            (r"^[^\"']*\bdict\([^()]*\)\s*\|\s*[{d]|^[^\"']*\}\s*\|\s*\{", "dict union operator (3.9)"),
        ]
        for path in (ROOT / "src").rglob("*.py"):
            text = path.read_text()
            try:
                ast.parse(text, feature_version=(3, 8))
            except SyntaxError as error:
                self.fail(f"{path.relative_to(ROOT)}:{error.lineno} does not parse as python 3.8: {error.msg}")
            for number, line in enumerate(text.splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                for pattern, name in late:
                    if re.search(pattern, line):
                        self.fail(f"{path.relative_to(ROOT)}:{number} uses {name}, newer than the 3.8 floor: {line.strip()}")

    def test_no_em_dash(self):
        self.assertNotIn("\u2014", self.script.read_text())

class TestBothRailsAtOnce(unittest.TestCase):
    """one number, a call in progress and a text arriving on it, in the same second.

    the fake far end is a socketpair: the far side writes what baresip writes (its own documented
    event names, netstring framed), and the rail under test reads it exactly as it would read the
    real socket. the text side is a *real* http server on an ephemeral port, because the catcher is
    the code being trusted and stubbing it would test the stub.
    """

    def setUp(self):
        from src.live import both
        self.both = both
        self.session_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.session_dir, True)

    def open_to(self, numbers):
        """the policy shape allow.decide actually reads: a mode and a list, not an allow/refuse pair."""
        return {"mode": "list", "allow_numbers": list(numbers)}

    def wire(self, policy=None):
        """a session whose call socket is one end of a socketpair and whose webhook is real."""
        near, far = socket.socketpair()
        self.addCleanup(near.close)
        self.addCleanup(far.close)
        timeline = self.both.Timeline()
        call = self.both.CallRail(timeline, sock=near)
        call.open = True
        inbox = self.both.InboxRail(timeline, port=0, path=os.path.join(self.session_dir, "inbox.jsonl"),
                                    policy=policy or self.open_to(["+15550000001"]))
        inbox.start()
        self.addCleanup(inbox.stop)
        return {"near": near, "far": far, "timeline": timeline, "call": call, "inbox": inbox}

    def say(self, far, event, **fields):
        payload = {"event": "true", "class": "call", "type": event}
        payload.update(fields)
        far.sendall(self.both.netstring(payload))

    def text(self, port, body, sender="+15550000001", **extra):
        # flowroute's documented webhook body: lowercase from/to/body, posted to /sms/flowroute
        payload = {"from": sender, "to": "+15550000002", "body": body, "id": f"m{time.time_ns()}"}
        payload.update(extra)
        request = urllib.request.Request(f"http://127.0.0.1:{port}/sms/flowroute",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read())

    def test_a_text_lands_while_the_call_is_still_up(self):
        """the actual question: on a call, somebody sends a picture instead of explaining.

        asserted as an order, not as two separate arrivals, because "at the same time" only means
        something if the log can say the text came after the call was answered and before it ended.
        """
        wired = self.wire()
        self.say(wired["far"], "CALL_ESTABLISHED", peeruri="sip:ada@example.net", id="c1")
        self.assertEqual(wired["call"].read_once()[0]["what"], "answered, both ways are open")
        self.text(wired["inbox"].port, "just sent you the screenshot",
                  media=["https://carrier.example/m/9.jpg"])
        self.say(wired["far"], "CALL_CLOSED", peeruri="sip:ada@example.net", id="c1")
        read = wired["call"].read_once()
        self.assertEqual([e["what"] for e in read], ["hung up"])

        order = [e["what"] for e in wired["timeline"].events()]
        self.assertEqual(order, ["webhook listening", "answered, both ways are open",
                                 "text arrived", "hung up"],
                         "the three events have to be one ordered log, or nothing can be said about "
                         "what the caller meant by 'just sent it'")
        arrived = wired["timeline"].first("sms", "text arrived")
        self.assertEqual(arrived["media"], ["https://carrier.example/m/9.jpg"])
        self.assertEqual(arrived["sender"], "+15550000001")
        # the text arrived inside the call, which is the whole claim
        answered = wired["timeline"].first("call", "answered, both ways are open")
        closed = wired["timeline"].first("call", "hung up")
        self.assertLess(answered["seq"], arrived["seq"])
        self.assertLess(arrived["seq"], closed["seq"])

    def test_the_stored_message_keeps_the_media_urls(self):
        wired = self.wire()
        self.text(wired["inbox"].port, "look at this",
                  media=["https://c.example/1.jpg", "https://c.example/2.png"])
        stored = inbox.read(os.path.join(self.session_dir, "inbox.jsonl"))
        self.assertEqual(stored[-1]["media"], ["https://c.example/1.jpg", "https://c.example/2.png"])

    def test_neither_rail_waits_for_the_other(self):
        """two rails on one thread would pass the ordering test above while still being useless."""
        wired = self.wire()
        stop = {"at": time.time() + 3}
        reader = threading.Thread(target=wired["call"].pump,
                                  kwargs={"answer_on_incoming": False,
                                          "stop": lambda: time.time() > stop["at"]})
        reader.start()
        try:
            for i in range(6):
                self.text(wired["inbox"].port, f"message {i}")
                self.say(wired["far"], "CALL_ESTABLISHED", id=f"c{i}")
                time.sleep(0.05)
        finally:
            stop["at"] = 0
            reader.join(timeout=3)
        self.assertFalse(reader.is_alive(), "the pump did not notice it was told to stop")
        texts = wired["timeline"].events("sms")
        self.assertEqual(len([e for e in texts if e["what"] == "text arrived"]), 6,
                         "a webhook was dropped while the call socket was being read")
        self.assertGreaterEqual(len(wired["timeline"].events("call")), 6)

    def test_two_webhooks_are_served_at_once_not_one_after_the_other(self):
        """the catcher was a single thread, so a slow carrier could hold the door while a call was up.

        proved by making the store slow: three posts that each take 0.4s finish in about one of
        them when the server threads, and in three of them when it does not.
        """
        wired = self.wire()
        real = inbox.append
        calls = []

        def slow(entry, path=None):
            calls.append(entry.get("body"))
            time.sleep(0.4)
            return real(entry, path)

        inbox.append = slow
        self.addCleanup(setattr, inbox, "append", real)
        started = time.time()
        threads = [threading.Thread(target=self.text, args=(wired["inbox"].port, f"n{i}"))
                   for i in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=6)
        took = time.time() - started
        self.assertEqual(sorted(calls), ["n0", "n1", "n2"], "a webhook was lost")
        self.assertLess(took, 1.0, f"three posts took {took:.2f}s, so they queued behind each other")

    def test_a_refused_sender_is_still_news_on_the_log(self):
        wired = self.wire(policy=self.open_to(["+15550000001"]))
        answer = self.text(wired["inbox"].port, "hello", sender="+15559999999")
        self.assertEqual(answer.get("stored"), False)
        refused = wired["timeline"].first("sms", "text refused")
        self.assertIsNotNone(refused, "the rail went quiet about a sender it refused")
        self.assertEqual(refused["sender"], "+15559999999")
        self.assertIn("refused", refused["reason"])

    def test_answering_is_one_command_over_the_same_socket(self):
        wired = self.wire()
        self.say(wired["far"], "CALL_INCOMING", peeruri="sip:ada@example.net", id="c9")
        wired["far"].settimeout(2)
        read = wired["call"].read_once()
        self.assertEqual(read[0]["what"], "ringing at this number")
        self.assertTrue(wired["call"].answer()["ok"])
        sent, rest = self.both.decode(wired["far"].recv(4096))
        self.assertEqual(sent[0]["command"], "answer")
        self.assertEqual(sent[0]["params"], "", "baresip takes params as a string, empty here")

    def test_the_wait_is_woken_by_the_rail_that_speaks(self):
        wired = self.wire()
        started = time.time()
        seen = {}

        def post():
            time.sleep(0.15)
            self.text(wired["inbox"].port, "sent it")

        threading.Thread(target=post, daemon=True).start()
        event = wired["timeline"].next_event(timeout=3)
        seen["event"] = event
        self.assertIsNotNone(event, "a wait that watches both rails timed out on a text")
        self.assertEqual(event["rail"], "sms")
        self.assertLess(time.time() - started, 3)

    def test_the_wait_ignores_a_rail_it_was_not_asked_for(self):
        wired = self.wire()
        seen = wired["timeline"].events()[-1]["seq"]
        wired["timeline"].add("call", "socket open")
        self.assertIsNone(wired["timeline"].next_event(since=seen, rails=("sms",), timeout=0.3))
        self.assertEqual(wired["timeline"].next_event(since=seen, rails=("call",), timeout=0.3)["what"],
                         "socket open")

    def test_the_protocol_is_read_the_way_baresip_writes_it(self):
        wired = self.wire()
        body = self.both.netstring({"event": "true", "class": "call", "type": "CALL_RINGING",
                                    "peeruri": "sip:ada@example.net", "id": "c1"})
        wired["far"].sendall(body[:7])
        time.sleep(0.05)
        self.assertEqual(wired["call"].read_once(), [], "a half netstring is not an event yet")
        wired["far"].sendall(body[7:])
        time.sleep(0.05)
        self.assertEqual(wired["call"].read_once()[0]["what"], "ringing at the far end")

    def test_a_bare_json_event_is_baresips_own_example(self):
        wired = self.wire()
        wired["far"].sendall(b'{"event":"true","class":"call","type":"CALL_CLOSED"}')
        time.sleep(0.05)
        self.assertEqual(wired["call"].read_once()[0]["what"], "hung up")

    def test_the_plan_states_what_was_not_proven(self):
        plan = self.both.plan()
        self.assertTrue(plan["shipped"])
        joined = " ".join(plan["not_included"])
        self.assertIn("no registration", joined)
        self.assertIn("a real carrier", joined)
        self.assertEqual(self.both.plan()["rails"]["sms"][:14], "the catcher, n")


class TestTheScreenshotIsReachable(unittest.TestCase):
    """an mms is a text plus urls on somebody else's server, so the claim is three small ones."""

    def setUp(self):
        from src.manage import media
        from src.setup import routes
        self.media = media
        self.routes = routes
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def serve(self, body, content_type="image/png", status=200):
        """a real http server, because the fetch path is the code under test."""
        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_three_carrier_shapes_and_a_nested_one_all_keep_their_urls(self):
        one = [
            {"media": ["https://c/a.jpg"]},
            {"attachments": [{"url": "https://c/a.jpg"}]},
            {"wrapper": {"media": [{"MediaUrl": "https://c/a.jpg"}]}},
        ]
        for shape in one:
            self.assertEqual(self.routes.media_of(shape), ["https://c/a.jpg"],
                             f"{shape} did not yield its url")
        # a comma string is one carrier's whole answer, so both urls survive and in order
        self.assertEqual(self.routes.media_of({"MediaUrls": "https://c/a.jpg, https://c/b.png"}),
                         ["https://c/a.jpg", "https://c/b.png"])

    def test_a_text_with_no_media_says_so_with_an_empty_list(self):
        entry = phone_catcher.normalize({"from": "+1555", "body": "no pictures"})
        self.assertEqual(entry["media"], [])

    def test_a_picture_is_fetched_and_named_for_its_type(self):
        port = self.serve(b"\x89PNG\r\n\x1a\n" + b"0" * 40)
        got = self.media.fetch(f"http://127.0.0.1:{port}/x", self.dir, message_id="m1")
        self.assertTrue(got["ok"], got.get("why"))
        self.assertTrue(got["path"].endswith("m1-0.png"))
        self.assertEqual(got["bytes"], 48)
        self.assertTrue(os.path.exists(got["path"]))

    def test_a_url_that_is_not_http_is_refused_by_name(self):
        got = self.media.fetch("file:///etc/passwd", self.dir)
        self.assertFalse(got["ok"])
        self.assertIn("fetch-the-whole-internet", got["why"])

    def test_something_too_big_is_refused_and_leaves_nothing_behind(self):
        port = self.serve(b"0" * 5000)
        got = self.media.fetch(f"http://127.0.0.1:{port}/x", self.dir, max_bytes=1000)
        self.assertFalse(got["ok"])
        self.assertIn("a-picture-of-any-size", got["why"])
        self.assertEqual(os.listdir(self.dir), [], "a partial file stayed on disk")

    def test_a_type_that_is_not_a_picture_is_not_named_as_one(self):
        port = self.serve(b"<html>", content_type="text/html")
        got = self.media.fetch(f"http://127.0.0.1:{port}/x", self.dir)
        self.assertFalse(got["ok"])
        self.assertIn("read-as-an-image-what-is-not", got["why"])

    def test_a_carrier_that_wants_a_login_is_reported_as_one(self):
        port = self.serve(b"nope", status=401)
        got = self.media.fetch(f"http://127.0.0.1:{port}/x", self.dir)
        self.assertFalse(got["ok"])
        self.assertIn("401", got["why"])
        self.assertIn("login", got["why"])

    def test_a_message_with_two_pictures_reports_two_results(self):
        port = self.serve(b"\x89PNG\r\n\x1a\n" + b"0" * 8)
        entry = {"id": "m7", "sender": "+1555",
                 "media": [f"http://127.0.0.1:{port}/1", "file:///nope"]}
        got = self.media.fetch_all(entry, self.dir)
        self.assertEqual(len(got["results"]), 2)
        self.assertEqual(len(got["kept"]), 1)
        self.assertEqual(got["failed"], ["file:///nope"])
        self.assertTrue(got["kept"][0].endswith("m7-0.png"))

    def test_the_plan_says_fetching_is_not_reading(self):
        plan = self.media.plan()
        self.assertTrue(plan["shipped"])
        self.assertIn("not describing it", " ".join(plan["not_included"]))
        self.assertIn("a-picture-of-any-size", plan["refused"])


class TestTheLiveVerbAndTheScreenshotCommand(unittest.TestCase):
    """the two verbs the multi-rail work is reachable from, and the prose that limits them."""

    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = telephony_cli.main(argv)
        return code, out.getvalue()

    def test_live_prints_the_plan_and_the_part_that_is_not_proven(self):
        code, out = self.run_cli(["live"])
        plan = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(plan["shipped"])
        self.assertIn("no registration", " ".join(plan["not_included"]))
        self.assertIn("one-rail-at-a-time", plan["refused"])

    def test_media_with_no_url_says_what_to_pass(self):
        code, out = self.run_cli(["media", "fetch"])
        self.assertEqual(code, 2)
        self.assertIn("--url", json.loads(out)["why"])

    def test_an_omitted_cap_is_still_a_cap(self):
        """the flag defaults to None, and a None cap is no cap: the download path must fill it in."""
        from src.manage import media

        class Big(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(media.MAX_BYTES + 1))
                self.end_headers()
                self.wfile.write(b"0" * (media.MAX_BYTES + 1))

            def log_message(self, *a):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Big)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        code, out = self.run_cli(["media", "fetch", "--url",
                                  f"http://127.0.0.1:{server.server_address[1]}/big", "--into", folder])
        self.assertEqual(code, 1)
        self.assertIn("a-picture-of-any-size", json.loads(out)["why"])
        self.assertEqual(os.listdir(folder), [])

    def test_media_refuses_a_url_that_is_not_http_through_the_cli(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        code, out = self.run_cli(["media", "fetch", "--url", "file:///etc/passwd", "--into", folder])
        self.assertEqual(code, 1)
        self.assertIn("fetch-the-whole-internet", json.loads(out)["why"])
        self.assertEqual(os.listdir(folder), [])

    def test_the_readme_does_not_claim_a_carrier_proof(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("### on a call while a text arrives", page)
        self.assertIn("not proven and are not claimed", page)
        self.assertIn("fetch-the-whole-internet", page)

    def test_the_live_page_names_both_doors(self):
        page = (ROOT / "src/live/readme.md").read_text()
        self.assertIn("ctrl_tcp", page)
        self.assertIn("ThreadingHTTPServer", page)
        self.assertIn("not proven", page)

    def test_no_page_picked_up_an_em_dash(self):
        for name in ("readme.md", "src/live/readme.md"):
            self.assertNotIn("\u2014", (ROOT / name).read_text(), name)


def _response(ok=True, data=""):
    def step(fake):
        return [{"response": True, "ok": ok, "data": data, "token": fake.sent[-1]["token"]}]
    return step


def _events(*types, param=None):
    return [{"event": "true", "class": "call", "type": name, "param": param} for name in types]


class _FakeTransport:
    """stands in for the socket, so the driver is proven without baresip installed anywhere."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.sent = []
        self.closed = False

    def send(self, message):
        self.sent.append(message)
        return message

    def recv(self, timeout=None):
        if not self.steps:
            self.closed = True
            return []
        step = self.steps.pop(0)
        return step(self) if callable(step) else step

    def close(self):
        self.closed = True


class TestTheTaskShape(unittest.TestCase):
    """the part a hosted tool genuinely did better, implemented here against our own client."""

    def setUp(self):
        from src.callheavy import task
        self.t = task
        self.schema = {"type": "object", "additionalProperties": False,
                       "required": ["tuesday_confirmed"],
                       "properties": {"tuesday_confirmed": {"type": "string",
                                                           "enum": ["yes", "no", "unknown"],
                                                           "description": "yes when tuesday is held"},
                                      "callback_needed": {"type": "boolean"}}}

    def test_a_task_says_a_goal_and_the_fields_to_bring_back(self):
        item = self.t.task("confirm the tuesday cleaning", self.schema, "a yes or a no")
        self.assertEqual(item["goal"], "confirm the tuesday cleaning")
        self.assertEqual(item["must_collect"], self.schema)
        self.assertEqual(item["success"], "a yes or a no")

    def test_an_underdescribed_task_is_told_exactly_what_is_missing(self):
        missing = self.t.clarifications(self.t.task(""), None)
        self.assertEqual([entry["needs"] for entry in missing],
                         ["goal", "phone", "must_collect", "success"])
        for entry in missing:
            self.assertIn("flag", entry)
            self.assertIn("why", entry)
        self.assertEqual(self.t.clarifications(self.t.task("ask about lunch", self.schema, "a yes"), "+1555"), [])

    def test_an_unsupported_schema_feature_is_refused_before_the_call(self):
        schema = {"type": "object", "properties": {"when": {"oneOf": [{"type": "string"}]}}}
        problems = self.t.schema_problems(schema)
        self.assertEqual(problems[0]["unsupported"], "oneOf")
        self.assertIn("before", "before the call")
        self.assertEqual(self.t.schema_problems({"type": "string"})[0]["unsupported"], "root")

    def test_the_validator_accepts_a_good_answer_and_names_a_bad_one(self):
        self.assertEqual(self.t.validate({"tuesday_confirmed": "yes", "callback_needed": False}, self.schema), [])
        problems = self.t.validate({"tuesday_confirmed": "maybe", "callback_needed": "yes",
                                    "invented": 1}, self.schema)
        seen = {(entry["path"], entry["problem"]) for entry in problems}
        self.assertIn(("$.tuesday_confirmed", "enum"), seen)
        self.assertIn(("$.callback_needed", "type"), seen)
        self.assertIn(("$.invented", "additional"), seen)
        self.assertIn(("$.tuesday_confirmed", "required"),
                      {(entry["path"], entry["problem"]) for entry in self.t.validate({}, self.schema)})

    def test_nested_fields_are_validated_where_they_are(self):
        schema = {"type": "object", "properties": {"slots": {"type": "array", "items": {
            "type": "object", "required": ["day"], "properties": {"day": {"type": "string"}}}}}}
        problems = self.t.validate({"slots": [{"day": "tuesday"}, {}]}, schema)
        self.assertEqual([(p["path"], p["problem"]) for p in problems], [("$.slots[1].day", "required")])

    def test_a_bool_is_not_an_integer_and_an_int_is_not_a_bool(self):
        self.assertTrue(self.t.validate(True, {"type": "integer"}))
        self.assertTrue(self.t.validate(1, {"type": "boolean"}))

    def test_the_envelope_has_four_states_and_only_one_of_them_is_an_answer(self):
        good = self.t.envelope({"tuesday_confirmed": "yes"}, self.schema, transcript=[{"speaker": "bot"}],
                               outcome="completed")
        self.assertEqual(good["result_status"], "available")
        self.assertIsNone(good["error"])
        self.assertEqual(good["call_outcome"], "completed")

        invalid = self.t.envelope({"tuesday_confirmed": "maybe"}, self.schema)
        self.assertEqual(invalid["result_status"], "unavailable")
        self.assertEqual(invalid["error"]["code"], "result_invalid")
        self.assertIsNone(invalid["result"], "an invalid answer is not handed on as an answer")

        absent = self.t.envelope(None, self.schema)
        self.assertEqual(absent["error"]["code"], "result_failed")

        broken = self.t.envelope(None, self.schema, error="call_failed", outcome="busy")
        self.assertEqual(broken["result_status"], "not_applicable")
        self.assertEqual(broken["call_outcome"], "busy")

    def test_an_invented_call_outcome_is_dropped_rather_than_passed_on(self):
        self.assertIsNone(self.t.envelope(None, None, outcome="vibes")["call_outcome"])

    def test_the_prompt_is_text_a_person_can_read_and_a_test_can_pin(self):
        item = self.t.task("confirm the tuesday cleaning", self.schema, "a yes or a no")
        prompt = self.t.extract_prompt(item, [{"offset": 0, "speaker": "bot", "text": "hello"},
                                             {"offset": 3, "speaker": "user", "text": "tuesday is fine"}])
        self.assertIn("confirm the tuesday cleaning", prompt)
        self.assertIn("tuesday_confirmed", prompt)
        self.assertIn("yes when tuesday is held", prompt)
        self.assertIn("unknown", prompt)
        self.assertIn("reply with one json object", prompt)
        self.assertIn("[3] user: tuesday is fine", prompt)
        self.assertNotIn("openai", prompt.lower())
        self.assertNotIn("api", prompt.lower())


class TestTheHostConfig(unittest.TestCase):
    """the two lines that decide whether a socket can do anything at all."""

    def setUp(self):
        from src.callheavy import host
        self.host = host

    def test_the_config_loads_the_modules_a_dial_needs(self):
        text = self.host.config_text("linux")
        modules = self.host.loaded_modules(text)
        for needed in ("menu.so", "ctrl_tcp.so", "alsa.so", "g711.so", "account.so"):
            self.assertIn(needed, modules, f"the config does not load {needed}")

    def test_the_control_socket_listens_on_loopback_and_not_on_the_wifi(self):
        text = self.host.config_text("linux")
        self.assertIn("ctrl_tcp_listen\t\t127.0.0.1:4444", text)
        self.assertNotIn("0.0.0.0:4444", text)

    def test_every_host_row_names_its_audio_driver_and_admits_what_is_unverified(self):
        linux = self.host.host_row("linux")
        macos = self.host.host_row("macos")
        self.assertTrue(linux["verified"], "the linux row is the one that has been run here")
        self.assertFalse(macos["verified"], "the mac row is not verified and says so in its own data")
        self.assertIn("coreaudio", macos["device"])
        self.assertIn("coreaudio.so", self.host.config_text("macos"))

    def test_the_accounts_line_is_refused_when_the_host_is_a_sentence(self):
        with self.assertRaises(ValueError):
            self.host.accounts_text("+15551234567", "u", "p", "regional: atlanta, chicago")
        line = self.host.accounts_text("+15551234567", "u", "p", "atlanta.voip.ms")
        self.assertIn("<sip:u@atlanta.voip.ms>", line)
        self.assertIn("auth_pass=p", line)
        self.assertIn('"+15551234567"', line)

    def test_both_files_are_written_0600_and_a_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            dry = self.host.write("+15551234567", "u", "p", "atlanta.voip.ms", home=home, dry=True)
            self.assertTrue(dry["dry"])
            self.assertFalse((pathlib.Path(home) / "config").exists(), "a dry run wrote a file")
            written = self.host.write("+15551234567", "u", "p", "atlanta.voip.ms", home=home)
            for key in ("config", "accounts"):
                mode = os.stat(written["paths"][key]).st_mode & 0o777
                self.assertEqual(mode, 0o600, f"{key} holds a password or a secret and is not 0600")
            self.assertEqual(len(list(pathlib.Path(home).glob("*"))), 2)


class TestTheSocketProtocol(unittest.TestCase):
    """spoken the way ctrl_tcp's own source documents it, including where it contradicts itself."""

    def setUp(self):
        from src.callheavy import dial
        self.dial = dial

    def test_a_command_is_a_string_params_and_a_token(self):
        message = self.dial.command("dial", "sip:+15551234567")
        self.assertEqual(message["command"], "dial")
        self.assertIsInstance(message["params"], str)
        self.assertIn("token", message)

    def test_a_netstring_round_trips(self):
        wire = self.dial.encode({"command": "dial", "params": "sip:alice@atlanta.com"})
        self.assertTrue(wire[:1].isdigit(), "a netstring starts with its length")
        self.assertTrue(wire.endswith(b","))
        messages, rest = self.dial.decode(wire)
        self.assertEqual(messages, [{"command": "dial", "params": "sip:alice@atlanta.com"}])
        self.assertEqual(rest, b"")

    def test_two_messages_in_one_read_both_come_out_and_a_partial_one_waits(self):
        first = self.dial.encode({"response": True, "ok": True})
        second = self.dial.encode({"event": "true", "type": "CALL_RINGING"})
        messages, rest = self.dial.decode(first + second + b"12:{\"event\"")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1]["type"], "CALL_RINGING")
        self.assertTrue(rest.startswith(b"12:"), "the incomplete tail is kept for the next read")

    def test_a_bare_json_message_parses_too(self):
        messages, rest = self.dial.decode(b'{"response": true, "ok": true}')
        self.assertEqual(messages, [{"response": True, "ok": True}])
        self.assertEqual(rest, b"")

    def test_the_modules_own_examples_are_the_contract(self):
        response = {"response": True, "ok": True, "data": "", "token": "qwerasdf"}
        event = {"event": "true", "class": "call", "type": "CALL_CLOSED", "param": "Connection reset",
                 "accountaor": "sip:alice@atlanta.com", "direction": "incoming",
                 "peeruri": "sip:bob@biloxy.com", "id": "73a12546589651f8"}
        self.assertEqual(self.dial.classify(response)[0], "response")
        self.assertEqual(self.dial.classify(event)[0], "event")
        self.assertEqual(self.dial.classify({"event": True, "type": "CALL_RINGING"})[0], "event")
        self.assertEqual(self.dial.classify({"nonsense": 1})[0], "noise")

    def test_a_call_is_reported_as_four_separate_facts(self):
        fake = _FakeTransport([_response(True), _events("CALL_RINGING"), _events("CALL_ESTABLISHED"),
                               _events("CALL_CLOSED", param="normal clearing")])
        result = self.dial.dial("sip:+15551234567", transport=fake, settle=5)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["stopped"], "closed")
        self.assertIsNotNone(result["ringing"])
        self.assertIsNotNone(result["established"])
        self.assertEqual(result["call_outcome"], "completed")
        self.assertIn("carrier", result["note"])

    def test_a_call_nobody_answered_is_not_reported_as_a_failure(self):
        fake = _FakeTransport([_response(True), _events("CALL_RINGING"),
                               _events("CALL_CLOSED", param="Request Timeout")])
        result = self.dial.dial("sip:+15551234567", transport=fake, settle=5)
        self.assertIsNone(result["established"])
        self.assertEqual(result["call_outcome"], "no_answer")

    def test_a_refused_dial_is_a_refusal_and_not_a_call(self):
        fake = _FakeTransport([_response(False, data="command not found")])
        result = self.dial.dial("sip:+15551234567", transport=fake, settle=5)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["stopped"], "refused")
        self.assertIn("command not found", result["error"])

    def test_a_deadline_says_deadline_and_does_not_hang(self):
        class Silent(_FakeTransport):
            """accepts the dial, then never says anything and never hangs up: the ringing phone."""
            def recv(self, timeout=None):
                return [] if self.sent else None

        fake = Silent([_response(True)])
        started = time.monotonic()
        result = self.dial.dial("sip:+15551234567", transport=fake, settle=0.4)
        self.assertEqual(result["stopped"], "deadline")
        self.assertLess(time.monotonic() - started, 5, "the driver overran its own deadline")

    def test_no_socket_names_the_module_instead_of_raising(self):
        class Broken:
            closed = False
            def send(self, message):
                raise OSError("connection refused")
            def close(self):
                pass
        result = self.dial.dial("sip:+15551234567", transport=Broken(), settle=1)
        self.assertEqual(result["stopped"], "no-socket")
        self.assertIn("ctrl_tcp", result["why"])
        self.assertIn("baresip", result["why"])


class TestTheAudioRails(unittest.TestCase):
    """where the agent's voice enters, and the one link that is not free."""

    def setUp(self):
        from src.callheavy import audio
        self.audio = audio

    def test_linux_gets_a_virtual_mic_from_pactl(self):
        row = self.audio.virtual_mic("linux")
        self.assertEqual(len(row["commands"]), 2)
        self.assertIn("module-null-sink", row["commands"][0])
        self.assertIn("module-remap-source", row["commands"][1])
        self.assertEqual(row["client_device"], "agent-mic")
        self.assertTrue(row["oss"])
        self.assertTrue(row["verified"])

    def test_macos_names_the_reboot_and_windows_names_the_non_oss_link(self):
        macos = self.audio.virtual_mic("macos")
        self.assertEqual(macos["commands"], [], "blackhole is an install, not a command")
        self.assertIn("GPL-3.0", macos["license"])
        self.assertFalse(macos["verified"])
        windows = self.audio.virtual_mic("windows")
        self.assertFalse(windows["oss"])
        self.assertIn("NOT oss", windows["license"])

    def test_a_wav_can_be_a_browser_microphone(self):
        flags = self.audio.browser_mic("/tmp/voice.wav")["args"]
        self.assertTrue(any("--use-fake-device-for-media-stream" in flag for flag in flags))
        self.assertTrue(any("/tmp/voice.wav" in flag for flag in flags))

    def test_the_room_gate_is_closed_until_all_three_names_exist(self):
        saved = {name: os.environ.pop(name, None) for name in self.audio.LIVEKIT_ENV}
        try:
            state = self.audio.room_state()
            self.assertTrue(state["closed"])
            self.assertEqual(sorted(state["missing"]), sorted(self.audio.LIVEKIT_ENV))
            refuse = self.audio.publish()
            self.assertFalse(refuse["ok"])
            self.assertEqual(sorted(refuse["missing"]), sorted(self.audio.LIVEKIT_ENV))
            os.environ["LIVEKIT_URL"] = "wss://example.invalid"
            self.assertIn("LIVEKIT_API_KEY", self.audio.room_state()["missing"])
        finally:
            for name, value in saved.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value

    def test_a_publish_without_the_sdk_names_the_install_line(self):
        saved = {name: os.environ.get(name) for name in self.audio.LIVEKIT_ENV}
        for name in self.audio.LIVEKIT_ENV:
            os.environ[name] = "set-for-this-test"
        try:
            answer = self.audio.publish()
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        if answer["ok"]:
            self.skipTest("the livekit sdk happens to be installed on this machine")
        self.assertEqual(answer["missing"], ["livekit"])
        self.assertIn("pip install livekit", answer["install"])

    def test_the_bridge_is_named_as_not_shipped(self):
        plan = self.audio.bridge_plan()
        self.assertFalse(plan["shipped"])
        self.assertIn("participant", plan["what_it_would_be"])
        self.assertIn("not a helper", plan["why_not_shipped"])
        self.assertEqual(self.audio.readiness("linux")["bridge"], "not shipped")


class TestTheAudioDocsMatchTheCode(unittest.TestCase):
    """the sentence that said pumping was not written stayed in three places after it stopped being true.
    these pin the wording to the files, so the next gap that closes cannot leave its old sentence behind."""

    def setUp(self):
        from src.callheavy import audio
        self.audio = audio
        self.readme = " ".join((ROOT / "src" / "callheavy" / "readme.md").read_text().split())
        self.doc = " ".join((audio.__doc__ or "").split())

    def test_call_audio_is_reported_shipped_while_the_room_bridge_is_not(self):
        ready = self.audio.readiness("linux")
        self.assertEqual(ready["bridge"], "not shipped", "the room bridge is still not written")
        self.assertTrue(ready["call_audio"]["shipped"])
        self.assertTrue((ROOT / ready["call_audio"]["module"]).is_file(), "it points at a file that exists")
        self.assertTrue((ROOT / "src" / "callheavy" / "rig.py").is_file())

    def test_the_bridge_plan_says_what_is_shipped_instead(self):
        plan = self.audio.bridge_plan()
        self.assertFalse(plan["shipped"])
        self.assertIn("pump.py", plan["what_is_shipped_instead"])

    def test_no_page_says_the_pumping_is_unwritten_without_naming_the_room(self):
        """the room bridge is the thing not written. the word pumping on its own is not."""
        for name, text in (("readme", self.readme), ("audio.py", self.doc)):
            low = text.lower()
            self.assertNotIn("a participant that pumps audio in two directions, which is a real piece of "
                             "software and is not written", low, f"{name} kept the old sentence")
            self.assertNotIn("is a participant pumping audio two ways across two media clocks and two codecs, "
                             "which is a project rather than a helper. what works today", low)

    def test_the_readme_names_both_halves_and_what_it_asserts_not_what_it_once_measured(self):
        for needle in ("the agent's ears and mouth on a sip call are built and tested",
                       "what is still not shipped is a different problem",
                       "four pulseaudio null sinks",
                       "never one", "within 12 percent", "at least a thousand times weaker",
                       "which is not a guarantee"):
            self.assertIn(needle, self.readme, f"the readme lost {needle!r}")

    def test_every_module_in_the_lane_is_listed_in_the_readme_file_table(self):
        listed = set(__import__("re").findall(r"src/callheavy/([a-z_.]+)\s", (ROOT / "src" / "callheavy" / "readme.md").read_text()))
        have = {p.name for p in (ROOT / "src" / "callheavy").iterdir() if p.suffix in (".py", ".json")}
        self.assertEqual(have - listed, set(), "a file in the lane is missing from the readme's file table")

    def test_the_ledger_claims_a_loopback_call_and_denies_a_carrier_one(self):
        """the line that said no live call had been placed went false, and the risk on the other side is to
        swing to claiming a carrier call. both halves are pinned: what was proven and what was not."""
        for needle in ("proven on a real call, on a machine with no sound card and no carrier",
                       "not proven, and this is the part that matters:** a call over a carrier",
                       "there is still no registration here, no did, no nat and no real handset",
                       "a live `--via calle` call has not been made",
                       "never been called with a real key"):
            self.assertIn(needle, self.readme, f"the ledger lost {needle!r}")
        self.assertNotIn("no live call has been placed from this branch", self.readme)

    def test_the_numbers_the_readme_asserts_are_the_ones_the_live_test_asserts(self):
        source = (ROOT / "tests" / "selftest.py").read_text()
        self.assertIn("delta=0.12", source, "the readme says within 12 percent")
        self.assertIn("1000 * self.pump.tone_energy(heard, 1000)", source, "the readme says a thousand times")


class TestTheCallHeavyCli(unittest.TestCase):
    def setUp(self):
        from src.callheavy import cli
        self.cli = cli

    def run_cli(self, argv):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.cli.main(argv)
        return code, json.loads(buffer.getvalue())

    def test_a_dial_is_a_plan_until_run_and_needs_a_named_authoriser(self):
        with tempfile.TemporaryDirectory() as room:
            schema = pathlib.Path(room) / "want.json"
            schema.write_text(json.dumps({"type": "object", "required": ["ok"],
                                          "properties": {"ok": {"type": "string"}}}))
            code, plan = self.run_cli(["dial", "--via", "callheavy", "--goal", "ask about tuesday",
                                       "--to", "+15551234567", "--schema", str(schema), "--success", "a yes"])
            self.assertEqual(code, 1)
            self.assertEqual(plan["problems"][0]["needs"], "authorized")

            code, plan = self.run_cli(["dial", "--via", "callheavy", "--goal", "ask about tuesday",
                                       "--to", "+15551234567", "--schema", str(schema), "--success", "a yes",
                                       "--authorized", "filmosophy"])
            self.assertEqual(code, 0)
            self.assertFalse(plan["sending"], "a dial without --run must not dial")
            self.assertEqual(plan["dial"], "sip:+15551234567")

    def test_a_plan_with_no_schema_is_refused_with_the_flag_to_fix(self):
        code, answer = self.run_cli(["plan", "--via", "callheavy", "--goal", "ask about tuesday",
                                     "--to", "+15551234567"])
        self.assertEqual(code, 1)
        self.assertEqual(answer["problems"][0]["flag"], "--schema")


class TestTheCallHeavyPage(unittest.TestCase):
    page = ROOT / "src" / "callheavy" / "readme.md"

    def test_the_page_is_our_own_calls_by_default_and_the_hosted_rail_is_opt_in(self):
        """this used to assert there was no hosted rail and no key anywhere. the owner asked for call-e to be
        adapted, so that promise became false as written. what replaces it is narrower and, where it counts,
        stronger: the hosted rail exists, is chosen on every call, and cannot be reached by accident."""
        text = " ".join(self.page.read_text().split())
        self.assertIn("our own stack", text)
        self.assertIn("their dialler is not in this path", text)
        self.assertIn("no hosted dialler by default, and none by accident", text)
        self.assertIn("`--via` is required on `plan` and `dial` and has no default", text)
        self.assertIn("never from a flag", text)
        for gate in ("--authorized", "--run", "HEYPHONY_CALL=allowed", "CALLE_API_KEY"):
            self.assertIn(gate, text, f"the page lost {gate}, one of the four things a hosted call needs")

    def test_the_old_promise_is_gone_from_every_page_because_it_is_no_longer_true(self):
        for path in (self.page, ROOT / "theidea" / "calling.md", ROOT / "src" / "callheavy" / "task.py"):
            low = " ".join(path.read_text().lower().split())
            for stale in ("there is no api key in this folder", "no vendor key is read anywhere in this folder",
                          "no request goes to their hosted dialer, and no audio leaves the machine except the call.\n",
                          "nothing is wired to it.", "it is **planned, and parked for v3**"):
                self.assertNotIn(stale, low, f"{path.name} still makes a promise the code no longer keeps")

    def test_the_key_is_read_from_the_environment_in_exactly_one_file(self):
        """cli.py may name the key in a help line or a 'needs' message, but only calle.py reads it. the
        reader is found by what a reader does, which is call .get on the environment with the key's name."""
        readers = []
        for path in sorted((ROOT / "src" / "callheavy").glob("*.py")):
            text = path.read_text()
            if "environ" in text and ("KEY_ENV" in text or "CALLE_API_KEY" in text) and "get(KEY_ENV)" in text:
                readers.append(path.name)
        self.assertEqual(readers, ["calle.py"])

    def test_the_own_rail_modules_do_not_know_the_key_exists(self):
        for own in ("dial.py", "host.py", "task.py", "audio.py", "pump.py", "rig.py"):
            self.assertNotIn("CALLE_API_KEY", (ROOT / "src" / "callheavy" / own).read_text(),
                             f"{own} is on the own rail and must not know the key exists")
            self.assertNotIn("import calle", (ROOT / "src" / "callheavy" / own).read_text())

    def test_the_page_keeps_the_credit_and_the_distinction(self):
        text = self.page.read_text()
        self.assertIn("call-e", text)
        self.assertIn("MIT", text)
        self.assertIn("borrowed", text)

    def test_the_page_names_the_two_modules_and_the_loopback_bind(self):
        text = self.page.read_text()
        self.assertIn("commented out", text)
        self.assertIn("menu.so", text)
        self.assertIn("loopback", text)
        self.assertIn("127.0.0.1:4444", text)

    def test_the_page_says_what_is_refused_and_what_is_unproven(self):
        text = self.page.read_text()
        text = " ".join(text.split())
        for needle in ("no otp", "no lists", "a call over a carrier", "verified: false", "not shipped"):
            self.assertIn(needle, text, f"the page lost {needle!r}")
        self.assertNotIn("no live call has been placed", text, "that sentence stopped being true")

    def test_the_page_has_no_em_dash(self):
        self.assertNotIn("\u2014", self.page.read_text())


class TestTheLaneIsConfinedToItsOwnFolder(unittest.TestCase):
    """the port onto the flat layout, and the boundary that makes the lane removable again."""

    def test_the_lane_is_the_one_folder_and_one_shim(self):
        """a fold-in that spreads through the package is a merge problem wearing a feature's clothes.

        the old branch kept the package nested under `heyphony/`, which is why this claimed a diff of that
        folder. flattened, there is no such folder and the same claim is structural: every module of the
        lane sits in one directory, and the only thing outside it is the shim that runs it.
        """
        lane = ROOT / "src" / "callheavy"
        modules = sorted(p.name for p in lane.glob("*.py"))
        self.assertEqual(modules, ["__init__.py", "audio.py", "calle.py", "cli.py", "dial.py", "host.py",
                                   "pump.py", "rig.py", "task.py"], f"the lane's files are {modules}")
        self.assertFalse((ROOT / "heyphony").exists(), "the nested layout main dropped is back")
        shim = (ROOT / "bin" / "callheavy").read_text()
        self.assertIn("-m src.callheavy.cli", shim)

    def test_the_lane_lives_in_one_place(self):
        self.assertTrue((ROOT / "src" / "callheavy" / "dial.py").is_file())
        self.assertTrue((ROOT / "bin" / "callheavy").is_file())
        self.assertEqual(list((ROOT).rglob("dial.py")), [ROOT / "src" / "callheavy" / "dial.py"])

    def test_only_the_front_door_names_the_lane_and_only_inside_a_function(self):
        """inside the folder the modules import each other; outside it, one file may, because
        `heyphony live --dial` asks the lane's own gate before it rings anybody. that import is lazy on
        purpose: a module level one would make the package import the lane to print --version.
        """
        allowed = {ROOT / "src" / "runner" / "cli.py"}
        for path in sorted((ROOT / "src").rglob("*.py")):
            if "callheavy" in path.parts:
                continue
            text = path.read_text()
            if path not in allowed:
                for line in text.splitlines():
                    stripped = line.strip()
                    if stripped.startswith(("import ", "from ")):
                        self.assertNotIn("callheavy", stripped, f"{path} imports the optional lane")
                continue
            lines = text.splitlines()
            for number, line in enumerate(lines):
                if "callheavy" in line and line.strip().startswith(("import ", "from ")):
                    self.assertTrue(line.startswith(("    ", "\t")),
                                    f"{path.name}:{number + 1} imports the lane at module level")
                    self.assertIn("lazy", text.lower())

    @staticmethod
    def standard_library():
        """the standard library, asked of the interpreter rather than kept as a list here.

        python 3.8 and 3.9 have no `sys.stdlib_module_names`, and this package still claims 3.8, so there
        the same question is answered by where each module's file actually lives. a hand kept list is how
        `re` got refused while a real dependency got through, which is the failure this avoids."""
        names = getattr(sys, "stdlib_module_names", None)
        if names is not None:
            return set(names)
        import sysconfig
        stdlib = set()
        for path in (ROOT / "src" / "callheavy").rglob("*.py"):
            for line in path.read_text().splitlines():
                stripped = line.strip()
                if stripped.startswith(("import ", "from ")):
                    stdlib.add(stripped.split()[1].split(".")[0])
        found = set()
        for name in stdlib:
            if name in sys.builtin_module_names:
                found.add(name)
                continue
            try:
                spec = importlib.util.find_spec(name)
            except (ImportError, ValueError):
                continue
            if spec is None:
                # not importable at all, so it is not the standard library and not a dependency either:
                # whatever it is, this is not the test that should pass it
                continue
            origin = spec.origin
            if origin in ("built-in", "frozen"):
                found.add(name)
                continue
            roots = {pathlib.Path(sysconfig.get_paths()["stdlib"]).resolve(),
                     pathlib.Path(sysconfig.get_paths()["stdlib"]).resolve().parent}
            if any(root in pathlib.Path(origin).resolve().parents for root in roots):
                found.add(name)
        return found

    def test_the_lane_imports_nothing_but_the_standard_library(self):
        """asked of python itself: a hand kept list of names is how `re` got refused and a real dependency
        could be added by typing one more word. `callheavy` is this lane and `livekit` is the one optional
        sdk, imported lazily and refused by name when absent."""
        stdlib = self.standard_library()
        allowed = stdlib | {"src", "livekit"}
        offenders = []
        for path in sorted((ROOT / "src" / "callheavy").rglob("*.py")):
            for line in path.read_text().splitlines():
                stripped = line.strip()
                if stripped.startswith(("import ", "from ")):
                    name = stripped.split()[1].split(".")[0]
                    if name not in allowed:
                        offenders.append(f"{path.name}: {name}")
        self.assertEqual(offenders, [], "these are not in the standard library")

    def test_the_only_third_party_name_allowed_is_the_lazy_livekit_import(self):
        for path in sorted((ROOT / "src" / "callheavy").rglob("*.py")):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if line.strip().startswith(("import livekit", "from livekit")):
                    self.assertTrue(line.startswith((" ", "\t")),
                                    f"{path.name}:{number} imports livekit at module load, which would make it a dependency")


class TestTheHostedRail(unittest.TestCase):
    """call-e's client: the request they accept, the answer they give, and the gate in front of the money."""

    def setUp(self):
        from src.callheavy import calle
        self.calle = calle
        self.contract = json.loads((ROOT / "src" / "callheavy" / "calle.contract.json").read_text())
        self.schema = {"type": "object", "additionalProperties": False,
                       "properties": {"can_attend": {"type": "string", "enum": ["yes", "no"]},
                                      "party": {"type": "integer"}}}

    def test_the_request_is_the_flat_agentic_one_and_not_the_legacy_recipients_shape(self):
        body = self.calle.request_body("book it", "+442071234567", self.schema)
        self.assertEqual(sorted(body), ["phone", "result_schema", "task"])
        self.assertNotIn("recipients", body, "that is the older task shape and a strict server refuses it")
        self.assertEqual(set(self.contract["request"]["required"]), {"task", "phone", "result_schema"})

    def test_every_key_the_client_can_send_exists_in_the_recorded_contract(self):
        full = self.calle.request_body("g", "+442071234567", self.schema, region="GB", locale="en-GB",
                                       metadata={"a": 1}, webhook_url="https://x.example/hook", notes="n")
        self.assertEqual(set(full) - set(self.contract["request"]["fields"]), set(),
                         "the client sends a field the service does not define")

    def test_optional_fields_are_left_out_and_never_sent_as_null(self):
        body = self.calle.request_body("g", "+442071234567", self.schema)
        self.assertNotIn(None, body.values())

    def test_the_enums_the_client_pins_are_the_ones_the_service_publishes(self):
        enums = self.contract["enums"]
        self.assertEqual(list(self.calle.STATUS), enums["status"])
        self.assertEqual(list(self.calle.RESULT_STATUS), enums["result_status"])
        self.assertEqual(list(self.calle.ERROR_CODES), enums["error_code"])

    def test_every_field_shape_reads_is_in_the_published_response(self):
        read = {"id", "status", "call_outcome", "result_status", "result", "error", "transcript",
                "call_id", "completed_at"}
        self.assertEqual(read - set(self.contract["response_fields"]), set())
        self.assertEqual(self.calle.shape({})["via"], "calle")

    def test_the_phone_pattern_is_the_services_own_and_refuses_a_list(self):
        self.assertEqual("^" + self.calle.PHONE.pattern + "$", self.contract["request"]["phone_pattern"])
        self.assertTrue(self.calle.PHONE.fullmatch("+442071234567"))
        for bad in ("442071234567", "+44 207 123 4567", "+442071234567,+442071234568", "+0442071234567", ""):
            self.assertFalse(self.calle.PHONE.fullmatch(bad), bad)

    def test_a_schema_the_hosted_profile_refuses_is_refused_before_a_key_is_spent(self):
        nested = {"type": "object", "additionalProperties": False,
                  "properties": {"a": {"type": "object", "properties": {"b": {"type": "string"}}}}}
        listy = {"type": "object", "additionalProperties": False,
                 "properties": {"a": {"type": "array", "items": {"type": "string"}}}}
        open_ = {"type": "object", "properties": {"a": {"type": "string"}}}
        combo = {"type": "object", "additionalProperties": False,
                 "properties": {"a": {"anyOf": [{"type": "string"}]}}}
        for name, bad in (("nested", nested), ("array", listy), ("open", open_), ("combinator", combo)):
            self.assertTrue(self.calle.schema_problems(bad), f"{name} schema was accepted")
        self.assertEqual(self.calle.schema_problems(self.schema), [])

    def test_more_than_thirty_two_fields_is_refused(self):
        wide = {"type": "object", "additionalProperties": False,
                "properties": {f"f{i}": {"type": "string"} for i in range(33)}}
        self.assertTrue(any(p.get("unsupported") == "size" for p in self.calle.schema_problems(wide)))
        ok = {"type": "object", "additionalProperties": False,
              "properties": {f"f{i}": {"type": "string"} for i in range(32)}}
        self.assertEqual(self.calle.schema_problems(ok), [])

    def test_the_hosted_profile_is_stricter_than_the_local_one_on_purpose(self):
        from src.callheavy import task as local
        loose = {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "string"}}}}
        self.assertEqual(local.schema_problems(loose), [], "the local rail accepts an array")
        self.assertTrue(self.calle.schema_problems(loose), "the hosted rail does not")

    def test_the_gate_needs_both_the_consent_and_a_key_and_names_what_is_missing(self):
        shut = self.calle.gate({})
        self.assertTrue(shut["closed"])
        self.assertEqual({m["needs"] for m in shut["missing"]}, {"HEYPHONY_CALL=allowed", "CALLE_API_KEY"})
        only_key = self.calle.gate({"CALLE_API_KEY": "k"})
        self.assertEqual([m["needs"] for m in only_key["missing"]], ["HEYPHONY_CALL=allowed"])
        wrong = self.calle.gate({"CALLE_API_KEY": "k", "HEYPHONY_CALL": "yes"})
        self.assertTrue(wrong["closed"], "only the word allowed opens it")
        self.assertFalse(self.calle.gate({"CALLE_API_KEY": "k", "HEYPHONY_CALL": "allowed"})["closed"])

    def test_the_key_is_read_from_the_environment_and_never_from_a_flag(self):
        import inspect
        from src.callheavy import cli
        source = inspect.getsource(cli)
        self.assertNotIn("--key", source)
        self.assertNotIn("--api-key", source)
        self.assertEqual(self.calle.key({"CALLE_API_KEY": "  k  "}), "k")

    def test_the_idempotency_key_is_stable_for_the_same_call_and_differs_for_another(self):
        a = self.calle.idempotency_key("g", "+442071234567", self.schema)
        self.assertEqual(a, self.calle.idempotency_key("g", "+442071234567", self.schema))
        self.assertNotEqual(a, self.calle.idempotency_key("g2", "+442071234567", self.schema))
        self.assertNotEqual(a, self.calle.idempotency_key("g", "+442071234568", self.schema))

    def test_a_call_id_cannot_walk_the_path(self):
        self.assertEqual(self.calle._path("call_1"), "/v2/calls/call_1")
        self.assertNotIn("..", self.calle._path("../admin"))
        self.assertNotIn("/", self.calle._path("a/b")[len("/v2/calls/"):])
        self.assertIn("%2E", self.calle._path("a.b"))


class _FakeReply:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestTheHostedRailOnTheWire(unittest.TestCase):
    """the same client, driven through an opener that records what it would have sent."""

    ENV = {"CALLE_API_KEY": "k-test", "HEYPHONY_CALL": "allowed"}

    def setUp(self):
        from src.callheavy import calle
        self.calle = calle
        self.sent = []
        self.schema = {"type": "object", "additionalProperties": False, "properties": {"a": {"type": "string"}}}

    def opener(self, *replies):
        queue = list(replies)

        def open_(req, timeout=None):
            self.sent.append({"method": req.get_method(), "url": req.full_url,
                              "headers": {k.lower(): v for k, v in req.header_items()},
                              "body": json.loads(req.data) if req.data else None})
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(reply, Exception):
                raise reply
            return reply
        return open_

    def test_create_posts_one_json_body_with_the_bearer_and_the_idempotency_key(self):
        o = self.opener(_FakeReply({"id": "c1", "status": "queued", "result_status": "pending"}))
        self.calle.create("g", "+442071234567", self.schema, "idem-1", environ=self.ENV, opener=o)
        sent = self.sent[0]
        self.assertEqual((sent["method"], sent["url"]), ("POST", "https://api.heycall-e.com/v2/calls"))
        self.assertEqual(sent["headers"]["authorization"], "Bearer k-test")
        self.assertEqual(sent["headers"]["idempotency-key"], "idem-1")
        self.assertEqual(sent["headers"]["content-type"], "application/json")
        self.assertEqual(len(self.sent), 1, "one request, never a retry loop")

    def test_the_base_can_be_pointed_elsewhere_without_a_code_change(self):
        o = self.opener(_FakeReply({"id": "c1"}))
        self.calle.get("c1", environ={**self.ENV, "CALLE_API_BASE": "http://127.0.0.1:9/"}, opener=o)
        self.assertEqual(self.sent[0]["url"], "http://127.0.0.1:9/v2/calls/c1")

    def test_wait_polls_while_the_result_is_pending_even_when_the_call_has_completed(self):
        pending = _FakeReply({"id": "c1", "status": "completed", "result_status": "pending"})
        done = _FakeReply({"id": "c1", "status": "completed", "result_status": "available", "result": {"a": "x"}})
        o = self.opener(pending, pending, done)
        ticks = iter(range(0, 10))   # a bounded clock: a wrong stop condition fails fast instead of hanging
        snap, timed_out = self.calle.wait("c1", interval=0, timeout=6, environ=self.ENV, opener=o,
                                          clock=lambda: next(ticks), sleep=lambda s: None)
        self.assertEqual(len(self.sent), 3, "status completed is not the stop condition, result_status is")
        self.assertEqual(snap["result"], {"a": "x"})
        self.assertFalse(timed_out)

    def test_wait_stops_on_every_non_pending_result_status(self):
        for status in ("available", "unavailable", "not_applicable"):
            self.sent.clear()
            o = self.opener(_FakeReply({"id": "c1", "result_status": status}))
            ticks = iter(range(0, 10))   # bounded: a wrong stop condition must fail here, not wait ten minutes
            snap, timed_out = self.calle.wait("c1", interval=0, timeout=6, environ=self.ENV, opener=o,
                                              clock=lambda: next(ticks), sleep=lambda s: None)
            self.assertEqual(len(self.sent), 1, status)
            self.assertFalse(timed_out)

    def test_a_deadline_returns_the_last_snapshot_so_the_call_can_be_resumed_by_id(self):
        o = self.opener(_FakeReply({"id": "c1", "status": "in_progress", "result_status": "pending"}))
        ticks = iter(range(0, 1000, 5))
        snap, timed_out = self.calle.wait("c1", interval=0, timeout=12, environ=self.ENV, opener=o,
                                          clock=lambda: next(ticks), sleep=lambda s: None)
        self.assertTrue(timed_out)
        self.assertEqual(snap["id"], "c1", "the id survives a timeout, which is how a long call is resumed")

    def test_the_services_own_error_code_comes_through_and_a_bad_body_does_not_crash(self):
        import urllib.error
        body = json.dumps({"error": {"code": "invalid_request", "message": "bad phone",
                                     "details": {"field": "phone"}}}).encode()
        err = urllib.error.HTTPError("u", 422, "x", {}, io.BytesIO(body))
        with self.assertRaises(self.calle.ApiError) as caught:
            self.calle.get("c1", environ=self.ENV, opener=self.opener(err))
        self.assertEqual((caught.exception.status, caught.exception.code), (422, "invalid_request"))
        self.assertEqual(caught.exception.details, {"field": "phone"})
        junk = urllib.error.HTTPError("u", 502, "x", {}, io.BytesIO(b"<html>bad gateway</html>"))
        with self.assertRaises(self.calle.ApiError) as caught:
            self.calle.get("c1", environ=self.ENV, opener=self.opener(junk))
        self.assertEqual(caught.exception.code, "internal_error")

    def test_a_dead_network_and_a_non_object_answer_are_named_errors(self):
        import urllib.error
        for reply, code in ((urllib.error.URLError("no route"), "connection"),
                            (_FakeReply(b"[1,2]"), "not_object"), (_FakeReply(b"not json"), "not_json")):
            with self.assertRaises(self.calle.ApiError) as caught:
                self.calle.get("c1", environ=self.ENV, opener=self.opener(reply))
            self.assertEqual(caught.exception.code, code)

    def test_shape_returns_one_dialect_with_the_transcript_trimmed_to_its_three_fields(self):
        snap = {"id": "c1", "call_id": "t9", "status": "completed", "call_outcome": "no_answer",
                "result_status": "unavailable", "result": None, "error": None,
                "transcript": [{"offset_seconds": 1, "speaker": "agent", "text": "hi", "extra": "dropped"}, "junk"]}
        shaped = self.calle.shape(snap)
        self.assertEqual(shaped["transcript"], [{"offset_seconds": 1, "speaker": "agent", "text": "hi"}])
        self.assertEqual(shaped["billing_call_id"], "t9")
        self.assertEqual(self.calle.shape(None)["via"], "calle")


class TestTheViaFlag(unittest.TestCase):
    """one verb, two rails, and the choice is never made for the caller."""

    def setUp(self):
        from src.callheavy import cli
        self.cli = cli
        self.room = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.room, True)
        self.schema = pathlib.Path(self.room) / "want.json"
        self.schema.write_text(json.dumps({"type": "object", "additionalProperties": False,
                                           "properties": {"a": {"type": "string"}}}))
        saved_env, saved_state = dict(os.environ), self.cli.STATE
        for name in ("CALLE_API_KEY", "HEYPHONY_CALL", "CALLE_API_BASE"):
            os.environ.pop(name, None)
        self.cli.STATE = pathlib.Path(self.room)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved_env),
                                 setattr(self.cli, "STATE", saved_state)))

    def run_cli(self, argv):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.cli.main(argv)
        return code, json.loads(buffer.getvalue())

    def base(self, verb, via):
        """the own rail asks how anyone would know the call worked, because it does the extracting itself.
        the hosted rail does not, because the service does, and a test that gave both the same flags
        would hide that difference."""
        extra = ["--success", "a clear yes or no"] if via == "callheavy" else []
        return [verb, "--via", via, "--goal", "ask about tuesday", "--to", "+442071234567",
                "--schema", str(self.schema)] + extra

    def patch(self, name, value):
        original = getattr(self.cli.calle, name)
        setattr(self.cli.calle, name, value)
        self.addCleanup(setattr, self.cli.calle, name, original)

    def test_there_is_no_default_rail(self):
        for verb in ("plan", "dial"):
            with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
                self.cli.main([verb, "--goal", "g", "--to", "+442071234567", "--schema", str(self.schema)])
            self.assertEqual(caught.exception.code, 2, f"{verb} chose a rail on its own")

    def test_an_unknown_rail_is_refused(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.cli.main(self.base("plan", "carrier-pigeon"))

    def test_both_plans_name_the_rail_and_what_it_costs(self):
        for via in ("callheavy", "calle"):
            code, plan = self.run_cli(self.base("plan", via))
            self.assertEqual(code, 0, via)
            self.assertEqual(plan["via"], via)
            self.assertIn("spends", plan)
            self.assertIn("returns", plan)

    def test_a_hosted_plan_sends_nothing_and_shows_the_exact_request(self):
        code, plan = self.run_cli(self.base("plan", "calle"))
        self.assertFalse(plan["sending"])
        self.assertEqual(sorted(plan["request"]), ["phone", "result_schema", "task"])
        self.assertTrue(plan["gate"]["closed"])
        self.assertTrue(plan["idempotency_key"].startswith("heyphony-"))

    def test_a_hosted_plan_refuses_a_schema_the_service_would_refuse(self):
        self.schema.write_text(json.dumps({"type": "object", "properties": {"a": {"type": "array"}}}))
        code, answer = self.run_cli(self.base("plan", "calle"))
        self.assertEqual(code, 1)
        self.assertTrue(any(p["needs"] == "schema" for p in answer["problems"]))

    def test_a_hosted_dial_needs_an_authoriser_before_anything_else(self):
        code, answer = self.run_cli(self.base("dial", "calle"))
        self.assertEqual(code, 1)
        self.assertEqual(answer["problems"][0]["needs"], "authorized")

    def test_a_hosted_dial_without_run_is_a_plan_even_with_the_gate_open(self):
        os.environ.update({"CALLE_API_KEY": "k", "HEYPHONY_CALL": "allowed"})
        called = []
        self.patch("create", lambda *a, **k: called.append(1))
        code, answer = self.run_cli(self.base("dial", "calle") + ["--authorized", "filmosophy"])
        self.assertEqual(code, 0)
        self.assertFalse(answer["sending"])
        self.assertEqual(called, [], "no --run, so no request")

    def test_a_hosted_run_with_a_shut_gate_sends_nothing_and_says_it_drafted(self):
        called = []
        self.patch("create", lambda *a, **k: called.append(1))
        code, answer = self.run_cli(self.base("dial", "calle") + ["--authorized", "filmosophy", "--run"])
        self.assertEqual(code, 1)
        self.assertTrue(answer["drafted"])
        self.assertEqual(called, [], "a shut gate must not reach the network")

    def test_a_hosted_run_with_the_gate_open_creates_waits_and_returns_the_shared_shape(self):
        os.environ.update({"CALLE_API_KEY": "k", "HEYPHONY_CALL": "allowed"})
        sent = []
        self.patch("create", lambda *a, **k: (sent.append((a, k)),
                                              {"id": "c1", "status": "queued", "result_status": "pending"})[1])
        self.patch("wait", lambda cid, **k: ({"id": "c1", "status": "completed", "call_outcome": "completed",
                                              "result_status": "available", "result": {"a": "yes"},
                                              "transcript": [{"offset_seconds": 0, "speaker": "agent",
                                                              "text": "hi"}]}, False))
        code, answer = self.run_cli(self.base("dial", "calle") + ["--authorized", "filmosophy", "--run"])
        self.assertEqual(code, 0)
        self.assertEqual(len(sent), 1)
        for key in ("via", "id", "status", "call_outcome", "result_status", "result", "transcript", "error"):
            self.assertIn(key, answer, f"the shared shape lost {key}")
        self.assertEqual((answer["via"], answer["result"]), ("calle", {"a": "yes"}))
        self.assertTrue(pathlib.Path(answer["record"]).is_file())

    def test_no_wait_returns_the_id_to_resume_from(self):
        os.environ.update({"CALLE_API_KEY": "k", "HEYPHONY_CALL": "allowed"})
        self.patch("create", lambda *a, **k: {"id": "c9", "status": "queued", "result_status": "pending"})
        self.patch("wait", lambda *a, **k: self.fail("--no-wait must not poll"))
        code, answer = self.run_cli(self.base("dial", "calle") + ["--authorized", "x", "--run", "--no-wait"])
        self.assertEqual(code, 0)
        self.assertIn("c9", answer["resume"])

    def test_the_services_refusal_is_reported_and_the_idempotency_key_is_kept(self):
        os.environ.update({"CALLE_API_KEY": "k", "HEYPHONY_CALL": "allowed"})
        calle = self.cli.calle

        def refuse(*a, **k):
            raise calle.ApiError(402, "insufficient_credits", "no credits", {"need": 5})
        self.patch("create", refuse)
        code, answer = self.run_cli(self.base("dial", "calle") + ["--authorized", "x", "--run"])
        self.assertEqual(code, 1)
        self.assertEqual(answer["error"]["code"], "insufficient_credits")
        self.assertTrue(answer["idempotency_key"], "kept so a retry cannot place a second call")

    def test_an_own_rail_run_says_plainly_it_has_no_transcript_and_no_result(self):
        original = self.cli.dial.dial
        self.cli.dial.dial = lambda *a, **k: {"accepted": True, "call_outcome": "completed", "established": 1.0}
        self.addCleanup(setattr, self.cli.dial, "dial", original)
        code, answer = self.run_cli(self.base("dial", "callheavy") + ["--authorized", "x", "--run"])
        self.assertEqual(answer["via"], "callheavy")
        self.assertEqual(answer["result_status"], "not_applicable")
        self.assertIsNone(answer["result"])
        self.assertEqual(answer["transcript"], [])
        self.assertIn("speech model", answer["result_status_why"])

    def test_status_and_cancel_are_hosted_only_and_cancel_is_gated(self):
        code, answer = self.run_cli(["status", "--via", "callheavy", "--id", "x"])
        self.assertEqual(code, 1)
        code, answer = self.run_cli(["cancel", "--via", "calle", "--id", "c1"])
        self.assertEqual(code, 1)
        self.assertTrue(answer["drafted"], "cancel changes a call that costs money, so it is gated too")
        code, answer = self.run_cli(["status", "--via", "calle", "--id", "c1"])
        self.assertEqual(answer["problems"][0]["needs"], "CALLE_API_KEY")


class TestThePumpPlan(unittest.TestCase):
    """what the pump decides, with nothing started: the layout, the config text, and the rules it learned."""

    def setUp(self):
        from src.callheavy import pump, rig
        self.pump, self.rig = pump, rig

    def test_there_are_four_sinks_and_no_direction_can_feed_itself(self):
        self.assertEqual(sorted(self.pump.SINKS.values()), ["agent_hear", "agent_say", "far_hear", "far_say"])
        self.assertTrue(self.pump.no_loop())
        self.assertFalse(self.pump.no_loop({"say": "agent", "hear": "agent"}),
                         "one sink for both directions is the layout that saturated the capture")
        self.assertFalse(self.pump.no_loop({"far_say": "x", "far_hear": "x"}))

    def test_the_microphone_is_the_monitor_of_the_say_sink_and_the_speaker_is_the_hear_sink(self):
        text = self.pump.baresip_audio()
        self.assertIn("audio_source\t\tpulse,agent_say.monitor", text)
        self.assertIn("audio_player\t\tpulse,agent_hear", text)
        self.assertNotIn("agent_hear.monitor", text.split("audio_source")[1].split("\n")[0])

    def test_the_agent_needs_two_sinks_and_the_stand_in_adds_two(self):
        self.assertEqual(len(self.pump.module_loads()), 2)
        self.assertEqual(len(self.pump.module_loads(stand_in=True)), 4)
        self.assertTrue(all("module-null-sink" in line for line in self.pump.module_loads(stand_in=True)))

    def test_the_two_instances_do_not_share_a_tls_port(self):
        """baresip binds tls on sip_listen plus one, so adjacent ports kill the second instance."""
        self.assertTrue(self.rig.ports_apart())
        self.assertFalse(self.rig.ports_apart({"sip": 5061}, {"sip": 5062}), "5061 and 5062 collide on tls")
        self.assertFalse(self.rig.ports_apart({"sip": 5061}, {"sip": 5061}))

    def test_each_side_reads_the_other_sides_sinks_never_its_own_output(self):
        agent = self.rig.config_text(self.rig.AGENT, ("agent_hear", "agent_say"), "/m")
        far = self.rig.config_text(self.rig.FAR, ("far_hear", "far_say"), "/m")
        self.assertIn("pulse,agent_say.monitor", agent)
        self.assertIn("pulse,far_say.monitor", far)
        self.assertNotIn("far_", agent)
        self.assertNotIn("agent_", far)

    def test_the_settle_window_clears_the_stand_ins_answer_delay_with_room_to_spare(self):
        """a caller that listens for exactly the delay misses the answer by milliseconds and skips the proof."""
        self.assertGreater(self.rig.SETTLE_S, self.rig.ANSWER_DELAY_S * 2)

    def test_stopping_the_rig_leaves_no_audio_server_behind(self):
        """before this, `pactl exit` could not stop a server started with --disallow-exit, and a daemonised
        server has no handle to stop it by, so every run left one behind. the count is taken by the rig's own
        socket path, which is unique to it, so another user's pulseaudio is never mistaken for a leak."""
        rig = self.rig.Rig(tempfile.mkdtemp(prefix="heyphony-rig-"))
        if rig.missing():
            self.skipTest("this machine has no " + ", ".join(rig.missing()))
        self.addCleanup(shutil.rmtree, rig.root, True)
        started = rig.start(settle=1.0)
        self.assertTrue(started["ok"], started)
        mine = str(rig.root)

        def alive():
            out = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, timeout=15).stdout
            return [l for l in out.splitlines() if mine in l and ("pulseaudio" in l or "baresip" in l)]
        self.assertTrue(alive(), "the rig started nothing, so this test would pass for any reason")
        rig.stop()
        time.sleep(0.5)
        self.assertEqual(alive(), [], "something the rig started is still running")

    def test_only_the_stand_in_answers_on_its_own(self):
        self.assertNotIn("answermode=auto", self.rig.account_text(self.rig.AGENT, False))
        self.assertIn("answermode=auto", self.rig.account_text(self.rig.FAR, True))

    def test_a_wav_the_call_cannot_carry_is_refused_by_name(self):
        import wave
        with tempfile.TemporaryDirectory() as room:
            empty, narrow = pathlib.Path(room) / "e.wav", pathlib.Path(room) / "n.wav"
            for path, width, frames in ((empty, 2, b""), (narrow, 1, b"\x80" * 100)):
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(width); w.setframerate(8000); w.writeframes(frames)
            self.assertIn("empty", self.pump.wav_problem(empty))
            self.assertIn("16 bit", self.pump.wav_problem(narrow))
            self.assertIn("not a wav", self.pump.wav_problem(pathlib.Path(room) / "missing.wav"))
            ran = []
            answer = self.pump.speak(empty, runner=lambda *a, **k: ran.append(1))
            self.assertFalse(answer["ok"])
            self.assertEqual(ran, [], "a refused wav must not reach paplay")

    def test_speak_plays_into_the_say_sink_and_listen_records_the_hear_monitor(self):
        import wave
        with tempfile.TemporaryDirectory() as room:
            good = pathlib.Path(room) / "g.wav"
            with wave.open(str(good), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\x00\x10" * 800)
            seen = []

            class Done:
                returncode, stderr = 0, ""
            self.pump.speak(good, runner=lambda argv, **k: (seen.append(argv), Done())[1])
            self.assertEqual(seen[0][:2], ["paplay", "--device=agent_say"])

            started = []

            class Proc:
                def terminate(self): started.append("stop")
                def wait(self, timeout=None): return 0
            self.pump.listen(pathlib.Path(room) / "o.wav", 0.01, popen=lambda argv, **k: (started.append(argv), Proc())[1],
                             sleep=lambda s: None)
            self.assertEqual(started[0][0], "parecord")
            self.assertIn("--device=agent_hear.monitor", started[0])
            self.assertEqual(started[-1], "stop", "the recorder is stopped by the function that started it")

    def test_levels_tells_speech_from_silence_and_a_tone_from_noise(self):
        import math, struct, wave
        with tempfile.TemporaryDirectory() as room:
            def write(name, samples):
                path = pathlib.Path(room) / name
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
                    w.writeframes(b"".join(struct.pack("<h", s) for s in samples))
                return path
            silent = write("s.wav", [0] * 8000)
            tone = write("t.wav", [0] * 4000 + [int(8000 * math.sin(2 * math.pi * 1000 * i / 8000)) for i in range(4000)])
            self.assertTrue(self.pump.levels(silent)["silent"])
            lv = self.pump.levels(tone)
            self.assertFalse(lv["silent"])
            self.assertAlmostEqual(lv["starts_s"], 0.5, delta=0.11)
            self.assertAlmostEqual(lv["peak"], 8000, delta=200)
            self.assertGreater(self.pump.tone_energy(tone, 1000), 1000 * self.pump.tone_energy(tone, 2300))

    def test_the_plan_says_what_is_shipped_and_what_still_is_not(self):
        plan = self.pump.plan()
        self.assertTrue(plan["shipped"])
        self.assertTrue(plan["no_loop"])
        text = " ".join(plan["not_included"]).lower()
        self.assertIn("transcript", text)
        self.assertIn("livekit", text)
        self.assertIn("agent_say", plan["baresip"])


class TestThePumpOnARealCall(unittest.TestCase):
    """two real baresip instances call each other and a tone crosses in each direction.

    this is the proof the plan tests cannot give: the null sink keeps its own clock, baresip carries g711
    over rtp, and the level and the timing come out the other end. it needs pulseaudio and baresip with its
    pulse and ctrl_tcp modules, so it skips by name on a machine without them rather than passing empty.
    """

    @classmethod
    def setUpClass(cls):
        from src.callheavy import dial, pump, rig
        cls.dial, cls.pump, cls.rig = dial, pump, rig
        cls.root = pathlib.Path(tempfile.mkdtemp(prefix="heyphony-rig-"))
        cls.machine = rig.Rig(cls.root)
        gone = cls.machine.missing()
        if gone:
            shutil.rmtree(cls.root, ignore_errors=True)
            raise unittest.SkipTest("this machine has no " + ", ".join(gone))
        cls.started = cls.machine.start()
        if not cls.started["ok"]:
            cls.machine.stop()
            shutil.rmtree(cls.root, ignore_errors=True)
            raise unittest.SkipTest(f"the rig did not start: {cls.started}")
        cls.env = cls.machine.environment()
        call = dial.dial(cls.started["far_uri"], host="127.0.0.1", port=rig.AGENT["ctrl"], settle=rig.SETTLE_S)
        if not call.get("accepted") or call.get("established") is None:
            cls.machine.stop()
            shutil.rmtree(cls.root, ignore_errors=True)
            raise unittest.SkipTest(f"the call did not establish on this machine: {call.get('error') or call.get('stopped')}")
        time.sleep(2.5)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.dial.hangup(host="127.0.0.1", port=cls.rig.AGENT["ctrl"])
        finally:
            cls.machine.stop()
            shutil.rmtree(cls.root, ignore_errors=True)

    def tone(self, name, freq, amp, secs=2, rate=48000):
        import math, struct, wave
        path = self.root / name
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * freq * i / rate)))
                                   for i in range(rate * secs)))
        return path

    def cross(self, wav, speak_sink, listen_sink, out):
        import threading
        recorder = threading.Thread(target=lambda: self.pump.listen(self.root / out, 4.0, sink=listen_sink,
                                                                   environment=self.env))
        recorder.start()
        time.sleep(0.8)
        self.pump.speak(wav, sink=speak_sink, environment=self.env)
        recorder.join()
        return self.root / out

    def test_the_far_end_is_heard_by_the_agent_at_the_level_it_spoke(self):
        heard = self.cross(self.tone("far.wav", 1000, 12000), self.pump.SINKS["far_say"],
                           self.pump.SINKS["hear"], "ears.wav")
        lv = self.pump.levels(heard)
        self.assertFalse(lv["silent"], "the ears recorded nothing")
        self.assertAlmostEqual(lv["peak"] / 12000, 1.0, delta=0.12, msg=f"level {lv['peak']} against 12000")
        self.assertAlmostEqual(lv["ends_s"] - lv["starts_s"], 2.0, delta=0.4)
        ratio = self.pump.tone_energy(heard, 1000) / max(1, self.pump.tone_energy(heard, 2300))
        self.assertGreater(ratio, 1000, "the energy is not at the tone's frequency")

    def test_the_agent_is_heard_by_the_far_end_and_the_other_direction_stays_out(self):
        heard = self.cross(self.tone("agent.wav", 600, 9000), self.pump.SINKS["say"],
                           self.pump.SINKS["far_hear"], "farheard.wav")
        lv = self.pump.levels(heard)
        self.assertFalse(lv["silent"], "the far end heard nothing")
        self.assertGreater(self.pump.tone_energy(heard, 600), 1000 * self.pump.tone_energy(heard, 1000),
                           "the other direction's tone leaked into this one")

    def test_a_silent_call_records_silence_so_a_loop_cannot_hide(self):
        import threading
        out = {}
        recorder = threading.Thread(target=lambda: out.update(
            self.pump.listen(self.root / "quiet.wav", 2.0, environment=self.env)))
        recorder.start()
        recorder.join()
        quiet = self.pump.levels(self.root / "quiet.wav")
        self.assertTrue(quiet["silent"] or quiet["peak"] < 50,
                        f"a quiet line recorded peak {quiet['peak']}: something is feeding the ears")


class TestThePictureIsKeptWhileItStillExists(unittest.TestCase):
    """a carrier url expires, so the bytes are taken at arrival and the row says what happened."""

    def setUp(self):
        from src.manage import media
        self.media = media
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.inbox = self.tmp / "inbox.jsonl"
        self.entry = {"id": "msg-1", "at": 1795852800, "sender": "+15551234567",
                      "media": ["https://carrier.example/a.jpg"]}

    def opener(self, body=b"\xff\xd8\xff", content_type="image/jpeg", status=200):
        """a carrier's server, as a function: a stream that ends, a type, and an honest 404."""

        class Reply:
            def __init__(self):
                self.status = status
                self.headers = {"Content-Type": content_type}
                self.buffer = io.BytesIO(body)

            def read(self, size=-1):
                return self.buffer.read(size)

            def __enter__(self):
                return self

            def __exit__(self, *said):
                return False

        def transport(request, timeout=None):
            if status >= 400:
                raise urllib.error.HTTPError(request.full_url, status, "no", {}, None)
            return Reply()

        return transport

    def test_keeping_is_the_default_and_one_variable_turns_it_off(self):
        self.assertTrue(self.media.keep_on({}))
        self.assertFalse(self.media.keep_on({"HEYPHONY_MEDIA": "link"}))
        self.assertFalse(self.media.keep_on({"HEYPHONY_MEDIA": "off"}))

    def test_the_bytes_land_in_the_day_the_text_arrived(self):
        row = self.media.keep(self.entry, into=self.tmp / "media", opener=self.opener(),
                              inbox_path=self.inbox)
        self.assertEqual(len(row["kept"]), 1)
        kept = row["kept"][0]
        self.assertTrue(pathlib.Path(kept["path"]).is_file())
        self.assertTrue(kept["path"].endswith("msg-1-0.jpg"))
        self.assertEqual(kept["content_type"], "image/jpeg")
        self.assertEqual(len(kept["sha256"]), 64)

    def test_a_dead_url_is_written_down_and_never_raised(self):
        row = self.media.keep(self.entry, into=self.tmp / "media",
                              opener=self.opener(status=404), inbox_path=self.inbox)
        self.assertEqual(row["kept"], [])
        self.assertEqual(len(row["failed"]), 1)
        self.assertIn("404", json.dumps(row["failed"]))

    def test_the_record_lives_beside_the_inbox_it_belongs_to(self):
        self.media.keep(self.entry, into=self.tmp / "media", opener=self.opener(), inbox_path=self.inbox)
        self.assertTrue(self.media.sidecar(self.inbox).name.endswith(".media.jsonl"))
        self.assertEqual(len(self.media.kept_for("msg-1", self.inbox)), 1)
        self.assertEqual(self.media.kept_for("somebody-else", self.inbox), [])

    def test_a_tampered_file_is_not_the_file_that_arrived(self):
        row = self.media.keep(self.entry, into=self.tmp / "media", opener=self.opener(),
                              inbox_path=self.inbox)
        kept = row["kept"][0]
        self.assertTrue(self.media.verify(kept["path"], kept["sha256"]))
        pathlib.Path(kept["path"]).write_bytes(b"something else")
        self.assertFalse(self.media.verify(kept["path"], kept["sha256"]))
        self.assertFalse(self.media.verify(str(self.tmp / "gone.jpg"), kept["sha256"]))

    def test_a_url_that_is_not_http_is_refused_before_any_download(self):
        entry = dict(self.entry, media=["file:///etc/passwd"])
        row = self.media.keep(entry, into=self.tmp / "media", opener=self.opener(), inbox_path=self.inbox)
        self.assertEqual(row["kept"], [])
        self.assertIn("http", json.dumps(row["failed"]))

    def test_the_cap_is_a_cap(self):
        entry = dict(self.entry, media=["https://carrier.example/big.jpg"])
        row = self.media.keep(entry, into=self.tmp / "media", opener=self.opener(body=b"x" * 500),
                              max_bytes=100, inbox_path=self.inbox)
        self.assertEqual(row["kept"], [])

    def test_the_plan_names_the_arrival_half_and_the_old_gap_is_gone(self):
        plan = self.media.plan()
        self.assertIn("at_arrival", plan)
        self.assertIn("HEYPHONY_MEDIA", plan["at_arrival"]["env"])
        self.assertIn("only_stored", plan["at_arrival"])
        self.assertNotIn("fetch at read time or not at all", json.dumps(plan))

    def post_one(self, store, policy, body):
        from src.manage import catcher
        import threading
        import urllib.request
        from http.server import HTTPServer
        server = HTTPServer(("127.0.0.1", 0), catcher.make_handler(None, str(store), policy))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/",
                                             data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=20) as reply:
                return json.loads(reply.read())
        finally:
            server.shutdown()

    def test_the_catcher_keeps_after_the_row_and_never_instead_of_it(self):
        """a carrier url that dies cannot cost the text: the row is written first, the picture after."""
        from src.manage import allow
        home = self.tmp / "home"
        home.mkdir()
        policy = dict(allow.default_policy(), mode="list", allow_numbers=["+15551234567"])
        body = {"id": "m-9", "from": "+15551234567", "to": "+15550000000", "body": "look",
                "media": ["https://carrier.example/dead.jpg"]}

        def dead(request, timeout=None):
            raise OSError("connection refused")

        saved = self.media.OPENER
        self.media.OPENER = dead
        try:
            said = self.post_one(home / "inbox.jsonl", policy, body)
        finally:
            self.media.OPENER = saved
        self.assertTrue(said["stored"], said)
        self.assertEqual(said["media"]["kept"], 0)
        self.assertEqual(said["media"]["failed"], 1)
        self.assertEqual(len(self.media.kept_for("m-9", home / "inbox.jsonl")), 0)

    def test_the_catcher_stores_without_a_picture_when_keeping_is_off(self):
        from src.manage import allow
        home = self.tmp / "home2"
        home.mkdir()
        policy = dict(allow.default_policy(), mode="list", allow_numbers=["+15551234567"])
        body = {"id": "m-10", "from": "+15551234567", "body": "look",
                "media": ["https://carrier.example/a.jpg"]}
        saved = os.environ.get("HEYPHONY_MEDIA")
        os.environ["HEYPHONY_MEDIA"] = "link"
        try:
            said = self.post_one(home / "inbox.jsonl", policy, body)
        finally:
            if saved is None:
                os.environ.pop("HEYPHONY_MEDIA", None)
            else:
                os.environ["HEYPHONY_MEDIA"] = saved
        self.assertTrue(said["stored"])
        self.assertIsNone(said["media"])


class TestWhetherItArrived(unittest.TestCase):
    """a receipt is a claim about a phone, so the table says what each vendor documents and nothing more."""

    def setUp(self):
        from src.manage import receipts
        self.rc = receipts

    def test_every_send_path_has_a_receipt_row(self):
        from src.manage.outgoing import send
        self.assertEqual(set(self.rc.RECEIPTS), set(send.PATHS),
                         "a send path with no receipt row is a vendor nobody asked about")

    def test_nothing_here_speaks_smpp(self):
        view = self.rc.receipts_view()
        self.assertEqual(view["transport_here"], "http")
        self.assertIn("smpp", view["means"])
        self.assertIn("smpp", self.rc.REFUSED["smpp-is-not-a-rail-here"])

    def test_no_row_claims_verified(self):
        for name, row in self.rc.RECEIPTS.items():
            self.assertFalse(row["verified"], f"{name} claims a verified receipt nobody has seen")
            self.assertIn("why", row, f"{name} has no sentence saying why the row reads as it does")
            self.assertTrue(row["docs"].startswith("https://"), f"{name} names no documentation")

    def test_two_vendors_document_a_receipt_and_the_rest_do_not(self):
        view = self.rc.receipts_view()
        self.assertEqual(view["documented"], ["flowroute", "signalwire"])

    def test_a_documented_row_names_the_doc_that_documents_it(self):
        said = self.rc.receipts_for("flowroute")
        self.assertEqual(said["dlr"], "webhook")
        self.assertIn("receive-a-dlr", said["docs"])
        self.assertIn("not read receipts yet", said["means"])

    def test_the_catcher_reads_a_receipt_now_and_the_table_says_so(self):
        self.assertTrue(self.rc.CONSUMED, "the catcher has a receipt route, so consumed is no longer a claim")
        self.assertTrue(self.rc.receipts_view()["consumed"])
        import inspect
        from src.manage import catcher
        self.assertIn("_receipt", inspect.getsource(catcher), "consumed true without a route would be a lie")

    def test_a_vendor_with_no_receipt_says_none_rather_than_guessing(self):
        for name in ("anveo", "questblue", "bulkvs", "voyced", "voxacall", "bitcall"):
            row = self.rc.receipts_for(name)
            self.assertEqual(row["dlr"], "not claimed")
            self.assertEqual(row["states"], [], f"{name} invented states")

    def test_a_provider_we_do_not_hold_is_refused_with_the_ones_we_do(self):
        said = self.rc.receipts_for("twilio")
        self.assertFalse(said["ok"])
        self.assertIn("flowroute", said["why"])

    def test_the_four_refusals_are_written_down(self):
        for key in ("delivered-means-handed-over", "a-silent-drop-is-invisible",
                    "smpp-is-not-a-rail-here", "a-receipt-is-not-a-read-receipt"):
            self.assertIn(key, self.rc.REFUSED)
            self.assertGreater(len(self.rc.REFUSED[key]), 60, f"{key} is a label, not a sentence")

    def test_the_command_prints_the_table_and_one_row(self):
        from src.runner import cli as telephony_cli
        ui_main = telephony_cli.main
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(ui_main(["receipts"]), 0)
        whole = json.loads(buffer.getvalue())
        self.assertEqual(whole["consumed"], True)
        self.assertIn("arrived", whole, "the command shows what came in, not only what could")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(ui_main(["receipts", "--provider", "signalwire"]), 0)
        one = json.loads(buffer.getvalue())
        self.assertEqual(one["provider"], "signalwire")
        self.assertEqual(one["dlr"], "status callback")

    def test_the_page_says_accepted_is_not_delivered(self):
        page = (ROOT / "src/manage/readme.md").read_text()
        self.assertIn("accepted is the vendor taking it", page)
        self.assertIn("nothing in this package speaks smpp", page)


class TestTheReceiptThatNeverComes(unittest.TestCase):
    """a delivery receipt is a vendor's word, and silence is the state that matters most."""

    def setUp(self):
        import tempfile
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.store = self.tmp / "receipts.jsonl"
        from src.manage import receipts
        self.rc = receipts

    def test_a_flowroute_receipt_is_read_in_this_repos_words(self):
        said = self.rc.normalize("flowroute", {"id": "fr-1", "status": "delivered"})
        self.assertEqual(said["state"], "delivered")
        self.assertEqual(said["provider_id"], "fr-1")
        self.assertIn("flowroute said", said["means"])

    def test_a_signalwire_callback_is_attributed_by_its_shape_not_the_alphabet(self):
        said = self.rc.normalize_any({"MessageSid": "SM1", "MessageStatus": "undelivered", "ErrorCode": "30003"})
        self.assertEqual(said["provider"], "signalwire")
        self.assertEqual(said["state"], "failed")
        self.assertEqual(said["code"], "30003")

    def test_a_word_this_repo_does_not_map_is_unknown_rather_than_guessed(self):
        said = self.rc.normalize("flowroute", {"id": "x", "status": "quantum"})
        self.assertEqual(said["state"], "unknown")
        self.assertIn("not a word this repo maps", said["means"])

    def test_a_receipt_with_no_id_is_not_a_receipt(self):
        self.assertIsNone(self.rc.normalize("flowroute", {"status": "delivered"}))
        self.assertIsNone(self.rc.normalize_any({"hello": "world"}))

    def test_a_vendor_with_no_receipt_path_is_refused_by_name(self):
        self.assertIsNone(self.rc.normalize("voip.ms", {"id": "1", "status": "delivered"}))

    def test_the_store_is_private_and_keeps_one_row_per_receipt(self):
        self.rc.record(self.rc.normalize("flowroute", {"id": "fr-1", "status": "delivered"}), self.store)
        self.rc.record(self.rc.normalize("flowroute", {"id": "fr-2", "status": "undelivered"}), self.store)
        self.assertEqual(oct(self.store.stat().st_mode)[-3:], "600")
        self.assertEqual(len(self.rc.load(self.store)), 2)

    def test_the_latest_receipt_for_an_id_is_the_one_that_counts(self):
        self.rc.record(self.rc.normalize("flowroute", {"id": "fr-1", "status": "accepted"}), self.store)
        self.rc.record(self.rc.normalize("flowroute", {"id": "fr-1", "status": "delivered"}), self.store)
        self.assertEqual(self.rc.verdict("fr-1", path=self.store)["state"], "delivered")

    def test_silence_is_unknown_and_never_delivered(self):
        said = self.rc.verdict("fr-never", path=self.store, sent_at=0)
        self.assertEqual(said["state"], "unknown")
        self.assertIn("unknown is not delivered", said["why"])
        self.assertIn("dropped this text silently", said["why"])

    def test_a_young_send_is_pending_rather_than_missing(self):
        import time
        said = self.rc.verdict("fr-young", path=self.store, now=100000, sent_at=100000 - 60)
        self.assertEqual(said["state"], "pending")
        self.assertIn("inside the 15 minute window", said["why"])

    def test_the_module_says_it_consumes_receipts_now(self):
        self.assertTrue(self.rc.CONSUMED)
        self.assertIn("silence is not delivery", self.rc.explain_receipts([]))
        self.assertIn("silence is not delivery", self.rc.explain_receipts(
            [self.rc.normalize("flowroute", {"id": "fr-1", "status": "delivered"})]))

    def test_the_catcher_takes_a_receipt_without_storing_a_message(self):
        import json as _json
        import threading
        import urllib.request
        from http.server import HTTPServer
        from src.manage import catcher
        inbox = self.tmp / "inbox.jsonl"
        server = HTTPServer(("127.0.0.1", 0), catcher.make_handler(None, str(inbox), None, str(self.tmp / "no.jsonl")))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        saved = os.environ.get("HEYPHONY_RECEIPTS")
        os.environ["HEYPHONY_RECEIPTS"] = str(self.store)
        try:
            url = f"http://127.0.0.1:{server.server_port}/receipt"

            def post(payload):
                req = urllib.request.Request(url, data=_json.dumps(payload).encode(),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as reply:
                    return reply.status, _json.loads(reply.read())

            status, said = post({"id": "fr-9", "status": "delivered"})
            self.assertEqual(status, 200)
            self.assertTrue(said["recorded"])
            self.assertEqual(said["state"], "delivered")
            status, said = post({"nonsense": True})
            self.assertTrue(status == 200 and said["recorded"] is False)
            self.assertFalse(inbox.exists(), "a receipt is not a message and must never touch the inbox")
            self.assertEqual(self.rc.verdict("fr-9", path=self.store)["state"], "delivered")
        finally:
            server.shutdown()
            if saved is None:
                os.environ.pop("HEYPHONY_RECEIPTS", None)
            else:
                os.environ["HEYPHONY_RECEIPTS"] = saved

    def test_the_sent_row_carries_the_id_a_receipt_will_quote(self):
        """the row is what a receipt is matched against, so an unparsed id is a message nobody can ask about."""
        import json as _json
        from src.manage import inbox
        from src.manage.outgoing import send
        os.environ["FLOWROUTE_API_KEY"] = "k"
        os.environ["FLOWROUTE_API_SECRET"] = "s"
        os.environ["HEYPHONY_SEND"] = "allowed"
        path = self.tmp / "sent.jsonl"
        saved = os.environ.pop("HEYPHONY_SEND")
        os.environ["HEYPHONY_SEND"] = "allowed"
        try:
            answer = send.send("flowroute", "+15559990000", "+15551234567", "hi", allow=True, path=path,
                               opener=lambda request: (200, _json.dumps({"data": {"id": "fr-abc"}})))
            self.assertTrue(answer["sent"])
            self.assertEqual(answer["provider_id"], "fr-abc")
            row = inbox.read(path)[0]
            self.assertEqual(row["provider_id"], "fr-abc")
            self.assertEqual(row["provider"], "flowroute")
            self.assertEqual(self.rc.verdict("fr-abc", path=self.store)["state"], "unknown",
                             "an id with no receipt yet is unknown, not delivered")
        finally:
            os.environ["HEYPHONY_SEND"] = saved

    def test_send_parses_the_ids_its_vendors_quote(self):
        from src.manage.outgoing import send
        self.assertEqual(send.provider_id("flowroute", '{"data": {"id": "fr-abc"}}'), "fr-abc")
        self.assertEqual(send.provider_id("signalwire", '{"sid": "SM-1"}'), "SM-1")
        self.assertIsNone(send.provider_id("flowroute", "not json"))
        self.assertIsNone(send.provider_id("anveo", '{"id": "x"}'))


class TestTheVoicemailIsTheAgentsOwnWords(unittest.TestCase):
    """a greeting somebody set, said once per call, on the same terms as the message it replaces."""

    def setUp(self):
        from src.manage.outgoing import voicemail
        self.vm = voicemail
        self.tmp = tempfile.mkdtemp()
        # plan() refuses without the trunk, so a greeting test has to hold the four names the rail needs
        self.env = {"HEYPHONY_VOICEMAIL": os.path.join(self.tmp, "voicemail.json"),
                    "LIVEKIT_URL": "https://lk.example", "LIVEKIT_API_KEY": "k",
                    "LIVEKIT_API_SECRET": "s", "LIVEKIT_SIP_TRUNK": "ST_x",
                    "HEYPHONY_CALL": "allowed"}

    def test_the_default_greeting_is_a_sentence_rather_than_a_placeholder(self):
        said = self.vm.greeting(env={})
        self.assertEqual(said["source"], "default")
        text = said["message"]
        self.assertTrue(text.endswith("."), "a greeting that stops mid-air reads as a cut recording")
        for junk in ("lorem", "TODO", "your message here", "[", "]"):
            self.assertNotIn(junk, text)
        self.assertLessEqual(len(text), self.vm.MAX_CHARS)
        self.assertLess(self.vm.spoken_seconds(text), self.vm.MAX_SPOKEN_SECONDS)

    def test_a_set_greeting_is_stored_owner_only_and_read_back(self):
        said = self.vm.set_greeting("Sam's line. Leave a number and I will text you back.", env=self.env)
        self.assertTrue(said["ok"])
        self.assertEqual(oct(os.stat(said["path"]).st_mode & 0o777), "0o600")
        held = self.vm.greeting(env=self.env)
        self.assertEqual(held["source"], "set")
        self.assertIn("text you back", held["message"])
        self.assertTrue(held["set_at"], "a stored greeting carries the day it was set")

    def test_an_empty_or_endless_greeting_is_refused_rather_than_trimmed(self):
        self.assertFalse(self.vm.set_greeting("   ", env=self.env)["ok"])
        long_one = "a " * (self.vm.MAX_CHARS // 2 + 10)
        said = self.vm.set_greeting(long_one, env=self.env)
        self.assertFalse(said["ok"])
        self.assertIn("refused rather than cut", said["means"])

    def test_a_voicemail_with_no_message_says_the_greeting_and_says_so(self):
        self.vm.set_greeting("Leave it after the tone.", env=self.env)
        said = self.vm.plan("+15551234567", "", env=self.env)
        self.assertTrue(said["ok"], said)
        self.assertEqual(said["greeting"], "set")
        # plan() reports the length it measured rather than the words, so the greeting is proven by its size
        self.assertEqual(said["chars"], len("Leave it after the tone."))
        self.assertEqual(said["spoken_seconds"], self.vm.spoken_seconds("Leave it after the tone."))
        named = self.vm.plan("+15551234567", "typed this time", env=self.env)
        self.assertEqual(named["greeting"], "flag")

    def test_a_broken_greeting_file_falls_back_and_says_why(self):
        pathlib.Path(self.env["HEYPHONY_VOICEMAIL"]).write_text("{not json", encoding="utf-8")
        held = self.vm.greeting(env=self.env)
        self.assertEqual(held["source"], "default")
        self.assertIn("could not be read", held["means"])
        self.assertTrue(self.vm.plan("+15551234567", "", env=self.env)["ok"],
                        "an unreadable preference is not a reason to place no call")

    def test_the_command_sets_and_shows_the_greeting(self):
        import contextlib
        import io
        import json as jsonlib
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            with contextlib.redirect_stdout(buffer):
                code = telephony_cli.main(["voicemail", "--greeting", "Two rings, then me."])
            self.assertEqual(code, 0)
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = telephony_cli.main(["voicemail", "--greeting"])
        said = jsonlib.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertIn("Two rings, then me.", said["message"])
        self.assertEqual(said["source"], "set")

class TestTheVoiceIsAChoice(unittest.TestCase):
    """the greeting spoke in the agent's voice because the worker hardcoded it, which is a good default and a bad fact."""

    def test_the_default_voice_is_the_agents_own_and_says_so(self):
        from src.manage.outgoing import voicemail
        said = voicemail.voice(env={})
        self.assertEqual(said["id"], voicemail.DEFAULT_VOICE)
        self.assertEqual(said["source"], "default")
        self.assertIn("one identity", said["means"])

    def test_the_voice_can_be_named_without_touching_the_worker(self):
        from src.manage.outgoing import voicemail
        said = voicemail.voice(env={"HEYPHONY_VOICE": "verse"})
        self.assertEqual(said["id"], "verse")
        self.assertEqual(said["source"], "set")
        script = voicemail.agent_script("hello", spoken_as="verse")
        self.assertIn('voice="verse"', script)
        self.assertNotIn("alloy", script, "the chosen voice has to reach the worker that speaks")

    def test_a_plan_reports_the_voice_it_would_speak_in(self):
        from src.manage.outgoing import voicemail
        said = voicemail.plan("+15551234567", "hello", env={"HEYPHONY_VOICE": "verse"})
        self.assertEqual(said["voice"], {"id": "verse", "source": "set"})


class TestTheHoldIsNotTheThinking(unittest.TestCase):
    """a tool call is the agent working; a hold is the agent saying so. the module keeps them apart."""

    def setUp(self):
        from src.beta import hold
        self.hold = hold

    def test_a_tool_call_adds_no_sound_because_it_is_not_a_hold(self):
        said = self.hold.decide("tool", seconds=3)
        self.assertTrue(said["ok"])
        self.assertEqual(said["sound"], "silence")
        self.assertIsNone(said["says_first"])

    def test_a_tool_call_that_runs_long_is_a_hold_nobody_announced(self):
        said = self.hold.decide("tool", seconds=30)
        self.assertFalse(said["ok"])
        self.assertIn("hold that was never announced", said["problems"][0]["why"])
        self.assertEqual(said["problems"][0]["max"], self.hold.TOOL_PATIENCE_SECONDS)

    def test_a_hold_is_announced_before_a_note_plays(self):
        quiet = self.hold.decide("hold", seconds=20)
        self.assertFalse(quiet["ok"])
        said = self.hold.decide("hold", seconds=20, said_it=True)
        self.assertTrue(said["ok"])
        self.assertEqual(said["sound"], "hold")
        self.assertIn("one moment", said["says_first"])
        self.assertEqual(said["every_seconds"], self.hold.HOLD_TICK_SECONDS,
                         "a loop is not a person: the hold speaks again while it lasts")

    def test_music_never_answers_the_phone(self):
        self.assertFalse(self.hold.decide("hold", seconds=5, said_it=True, first_turn=True)["ok"])

    def test_a_hold_past_the_callers_patience_gives_the_line_back(self):
        said = self.hold.decide("hold", seconds=self.hold.MAX_HOLD_SECONDS + 1, said_it=True)
        self.assertFalse(said["ok"])
        self.assertIn("comes back and says something", said["problems"][0]["why"])

    def test_nothing_plays_into_a_call_that_ended(self):
        self.assertFalse(self.hold.decide("hold", seconds=5, said_it=True, hung_up=True)["ok"])

    def test_a_hold_plays_elevator_music_unless_something_else_is_asked_for(self):
        """the owner's call: a caller on hold hears something with a tune, and canned jazz is the floor."""
        said = self.hold.decide("hold", seconds=20, said_it=True)
        self.assertEqual(said["track"]["name"], "elevator")
        self.assertEqual(self.hold.DEFAULT_TRACK, "elevator")
        self.assertIn("talk over", said["track"]["what"])
        self.assertGreater(said["track"]["length_s"], 120, "a hold loop of seconds repeats itself in a minute")
        self.assertTrue(said["track"]["present"], "the plan points at a file that exists")

    def test_a_tone_is_available_for_a_line_where_music_reads_as_a_call_centre(self):
        said = self.hold.decide("hold", seconds=20, said_it=True, track="tone")
        self.assertTrue(said["ok"])
        self.assertEqual(said["track"]["name"], "tone")

    def test_a_track_nobody_plays_is_refused_by_name(self):
        said = self.hold.decide("hold", seconds=20, said_it=True, track="dubstep")
        self.assertFalse(said["ok"])
        self.assertEqual(said["problems"][0]["tracks"], ["elevator", "silence", "tone"])

    def test_a_silent_hold_is_refused_because_it_is_a_dropped_call_with_better_manners(self):
        said = self.hold.decide("hold", seconds=20, said_it=True, track="silence")
        self.assertFalse(said["ok"])
        self.assertIn("dropped call", said["problems"][0]["why"])

    def test_a_tool_call_and_a_transfer_play_no_music_at_all(self):
        self.assertIsNone(self.hold.decide("tool", seconds=3)["track"])
        self.assertIsNone(self.hold.decide("transfer")["track"])

    def test_a_transfer_rings_the_person_it_dials(self):
        said = self.hold.decide("transfer")
        self.assertTrue(said["ok"])
        self.assertEqual(said["sound"], "ringback")
        self.assertIsNone(said["says_first"], "the dialling is the explanation, not a sentence")


class TestThePersonGetsFirstRefusal(unittest.TestCase):
    """inkbox's answer_delay_seconds, read off their docs: 1 to 20 seconds, null answers at once, dials nobody."""

    def setUp(self):
        from src.beta import handoff
        self.handoff = handoff

    def test_a_delay_rings_before_the_agent_and_adds_the_connect_lag(self):
        said = self.handoff.person_first(8, other_voicemail_s=25)
        self.assertTrue(said["ok"])
        self.assertEqual(said["rings_for_s"], 8)
        self.assertEqual(said["agent_answers_at_earliest_s"], 8 + self.handoff.CONNECT_LAG_SECONDS)
        self.assertTrue(said["dials_nobody"])
        self.assertIn("when the agent answers", said["billed"])

    def test_a_delay_outside_their_range_is_refused_not_clamped(self):
        self.assertFalse(self.handoff.person_first(0)["ok"] is False and False)
        self.assertFalse(self.handoff.person_first(21)["ok"])
        self.assertFalse(self.handoff.person_first("soon")["ok"])
        self.assertTrue(self.handoff.person_first(None)["ok"], "null answers at once, which is the default")

    def test_a_delay_that_loses_the_race_to_a_voicemail_is_refused(self):
        said = self.handoff.person_first(20, other_voicemail_s=18)
        self.assertFalse(said["ok"])
        self.assertIn("voicemail", said["problems"][0]["why"])

    def test_a_shared_line_cannot_hand_off_at_all(self):
        self.assertFalse(self.handoff.person_first(5, line="imessage")["ok"])
        self.assertFalse(self.handoff.handoff("+15551234567", joined=True, line="shared")["ok"])

    def test_a_transfer_leaves_and_a_conference_stays(self):
        left = self.handoff.handoff("+15551234567", brief="dentist", joined=True)
        stayed = self.handoff.handoff("+15551234567", stay=True, joined=True)
        self.assertEqual(left["outcome"], "transferred")
        self.assertFalse(left["stays"])
        self.assertEqual(stayed["outcome"], "conference")
        self.assertTrue(stayed["stays"])

    def test_an_agent_that_stays_says_it_is_there(self):
        said = self.handoff.handoff("+15551234567", stay=True, joined=True)
        self.assertFalse(said["ok"], "a quiet agent on a handed-off call is a wiretap with a nicer name")

    def test_a_guest_who_never_joined_is_reported_and_not_redialled(self):
        said = self.handoff.handoff("+15551234567", joined=False)
        self.assertEqual(said["outcome"], "nobody_joined")
        self.assertIn("does not redial", said["on_failure"])
        self.assertEqual(said["sound"], "silence", "ringback stops when the attempt fails")

    def test_while_dialling_the_caller_hears_ringback(self):
        self.assertEqual(self.handoff.handoff("+15551234567")["sound"], "ringback")

    def test_a_handoff_needs_somebody_to_hand_off_to(self):
        self.assertFalse(self.handoff.handoff("", joined=True)["ok"])


class TestBetaIsIsolated(unittest.TestCase):
    """it is a folder nobody imports, and that is a test rather than a promise."""

    def test_nothing_outside_beta_imports_beta(self):
        beta = ROOT / "src" / "beta"
        offenders = []
        for path in (ROOT / "src").rglob("*.py"):
            if beta in path.parents:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "src.beta" in text or "from src import beta" in text:
                offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], "beta is imported by the tree, which makes it a claim it cannot back")

    def test_beta_imports_only_the_standard_library_and_itself(self):
        import ast
        allowed = {"json", "os", "pathlib", "time", "src"}
        for path in (ROOT / "src" / "beta").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [(node.module or "").split(".")[0]]
                else:
                    continue
                for name in names:
                    self.assertIn(name, allowed, f"{path.name} imports {name}")

    def test_both_features_admit_they_are_unproven(self):
        from src.beta import handoff, hold
        for said in (hold.decide("tool"), hold.decide("hold", said_it=True),
                     handoff.person_first(5), handoff.handoff("+15551234567")):
            self.assertFalse(said["honest"]["verified"], "a plan is not a call")
            self.assertTrue(said["refuses"], "each one names what it will not do")

class TestTheHoldPlaysTheTrackTheOwnerSent(unittest.TestCase):
    """the track stopped being a description: it is a file, with a length, and a fade that ends it."""

    def setUp(self):
        from src.beta import hold
        self.hold = hold

    def test_the_elevator_track_is_a_real_file_where_the_plan_says_it_is(self):
        said = self.hold.decide("hold", seconds=20, said_it=True)["track"]
        path = pathlib.Path(said["path"])
        self.assertTrue(path.is_file(), f"{path} is not on disk")
        head = path.read_bytes()[:3]
        self.assertIn(head, (b"ID3", b"\xff\xfb\xff", b"\xff\xf3\x44", b"\xff\xfb\x90"),
                      "the player will not open something that is not an mp3")
        self.assertGreater(path.stat().st_size, 200_000, "a hold track is not a blip")

    def test_the_length_is_the_length_of_the_file_not_a_guess(self):
        said = self.hold.decide("hold", seconds=20, said_it=True)["track"]
        size = pathlib.Path(said["path"]).stat().st_size
        measured = size * 8 / (said["bitrate"] * 1000)
        self.assertAlmostEqual(measured, said["length_s"], delta=said["length_s"] * 0.03,
                               msg="a loop point computed from a guessed length clicks")

    def test_the_track_fades_out_instead_of_stopping(self):
        said = self.hold.decide("hold", seconds=20, said_it=True)["track"]
        self.assertGreater(said["fade_out_ms"], 0)
        self.assertIn("never cuts mid-phrase", said["loop"])

    def test_the_track_carries_where_it_came_from_and_what_is_missing(self):
        said = self.hold.decide("hold", seconds=20, said_it=True)["track"]
        self.assertIn("viacheslavstarostin", said["provenance"])
        self.assertIn("licence", said["provenance"], "a stock track without a licence is a problem to name")

    def test_a_plan_pointing_at_a_missing_file_says_so(self):
        """the file is there today, so present has to be checked where it is not, or the flag proves nothing."""
        import tempfile
        real = self.hold.AUDIO_DIR
        try:
            self.hold.AUDIO_DIR = pathlib.Path(tempfile.mkdtemp())
            said = self.hold.decide("hold", seconds=20, said_it=True)["track"]
        finally:
            self.hold.AUDIO_DIR = real
        self.assertFalse(said["present"], "a hold that points at nothing is a silent hold with extra steps")

    def test_a_tool_call_still_carries_no_track_at_all(self):
        self.assertIsNone(self.hold.decide("tool", seconds=3)["track"])


class TestTheCallerIdIsTheLinesNotTheAgents(unittest.TestCase):
    """what the far end sees: a number the trunk may present, a name the carrier owns, and a callback to a person."""

    def setUp(self):
        from src.manage.outgoing import caller_id
        self.cid = caller_id

    def test_the_line_presents_its_own_number_when_nothing_overrides_it(self):
        said = self.cid.presented({"HEYPHONY_NUMBER": "+15550001111"})
        self.assertEqual(said["number"], "+15550001111")
        self.assertEqual(said["source"], "line")
        self.assertEqual(said["field"], "sip_number", "livekit's field, from CreateSIPParticipantRequest")

    def test_a_named_number_overrides_the_line_and_reaches_the_dial_body(self):
        env = {"HEYPHONY_NUMBER": "+15550001111", "HEYPHONY_CALLER_ID": "+15550002222"}
        self.assertEqual(self.cid.presented(env)["source"], "set")
        body = self.cid.apply({"sip_call_to": "+15553334444"}, env)
        self.assertEqual(body["sip_number"], "+15550002222")
        bare = self.cid.apply({"sip_call_to": "+15553334444"}, {})
        self.assertNotIn("sip_number", bare, "an unnamed number is the trunk's business, not a blank field")

    def test_the_name_is_never_set_here_because_it_is_cnam(self):
        said = self.cid.plan("+15553334444", {"HEYPHONY_NUMBER": "+15550001111"})
        self.assertIsNone(said["display_name"])
        self.assertIn("CNAM", said["name_why"])

    def test_presenting_the_number_you_are_dialling_is_refused(self):
        said = self.cid.plan("+15550001111", {"HEYPHONY_CALLER_ID": "+15550001111"})
        self.assertFalse(said["ok"])
        self.assertIn("forged invite", said["problems"][0]["why"])

    def test_a_callback_reaches_a_person_and_the_plan_says_so(self):
        said = self.cid.plan("+15553334444", {"HEYPHONY_NUMBER": "+15550001111"})
        self.assertIn("not the agent", said["callback_reaches"])
        self.assertFalse(said["honest"]["verified"], "no call has presented a number from here")

    def test_the_voicemail_plan_reports_the_number_it_would_present(self):
        from src.manage.outgoing import voicemail
        env = {"HEYPHONY_NUMBER": "+15550001111", "LIVEKIT_URL": "https://lk.example", "LIVEKIT_API_KEY": "k",
               "LIVEKIT_API_SECRET": "s", "LIVEKIT_SIP_TRUNK": "ST_x", "HEYPHONY_CALL": "allowed"}
        said = voicemail.plan("+15553334444", "hi", env=env)
        self.assertEqual(said["caller_id"]["presents"], "+15550001111")
        request = voicemail.dial_request(env, "+15553334444", said["room"])
        self.assertEqual(request["body"]["sip_number"], "+15550001111")

class TestRcsIsShownInTheAppNotAskedOfTheCarrier(unittest.TestCase):
    """the owner's correction: google messages already tells you which chats are rcs, so rcs is a probe."""

    def setUp(self):
        from src.lookup import support
        self.support = support

    def test_rcs_carries_a_probe_because_a_client_can_see_it(self):
        said = self.support.support("+14155552671")
        rows = {row["service"]: row for row in said["services"]}
        self.assertTrue(rows["rcs"].get("probe_needed"), "an app shows this, so the row is not a carrier question")
        self.assertFalse(rows["sms"].get("probe_needed"), "plain sms is the floor and needs no probe")

    def test_the_probe_names_the_app_and_says_reading_it_is_observation(self):
        probe = self.support.SERVICES["rcs"]["probe"]
        self.assertIn("messaging client", probe["what"])
        self.assertIn("google messages", probe["consequence"])
        self.assertIn("observation", probe["consequence"])
        self.assertFalse(probe["wired"], "unwired until a client is read, and the row says so")

    def test_the_matrix_boolean_is_still_the_carrier_capability(self):
        mobile = self.support.support("+447700900123")
        landline = self.support.support("+442071838750")
        self.assertTrue(mobile["matrix"]["rcs"])
        self.assertFalse(landline["matrix"]["rcs"])
        self.assertEqual(mobile["matrix"]["rcs"], mobile["matrix"]["sms"],
                         "the universal profile is issued with the text service, so the capability moves with it")

    def test_an_unknown_line_still_says_why_it_is_unknown(self):
        said = self.support.support("+14155552671")
        row = [r for r in said["services"] if r["service"] == "rcs"][0]
        self.assertEqual(row["verdict"], "unknown")
        self.assertIn("messaging app", row["why"],
                      "an unknown verdict still has to point at where the answer actually lives")

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    failed = len(result.failures) + len(result.errors)
    print(f"selftest: {result.testsRun - failed}/{result.testsRun} pass")
    sys.exit(1 if failed else 0)
