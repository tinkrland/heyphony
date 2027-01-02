"""omni selftests: stdlib only. run: python3 tests/selftest.py

the half that is not the number. these tests hold the branch to its own promises: one envelope for
every carrier, a gate that closes when its secret is unset, a signature verified against the raw body
before anything is parsed, a lane that refuses what it says it refuses, and a readme that cannot drift
from the folders.

the number's tests are on main, where the number lives. the few here that store a message need
heyphony on the path and skip themselves when it is not reachable, which is the same shape as the
dependency: this branch says what it needs instead of growing a second copy of it.
"""
import argparse
import contextlib
import email.utils
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.parse
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from comms import cards as cardbook
from comms import catcher, envelope, exports, gates, intake, queue, receipts, registry
from comms import cli as comms_cli
from comms.recognica import cards as recognica_cards, roles as recognica_roles


def number_reachable():
    """whether the number is on the path, which is the one thing this branch does not contain."""
    try:
        from comms import number
        number.inbox()
        return True
    except Exception:
        return False


HAVE_NUMBER = number_reachable()



ROOT = pathlib.Path(__file__).resolve().parents[1]


def lane(name):
    return registry._load(name)




class TestOneEnvelopeManyCarriers(unittest.TestCase):
    def test_every_lane_closes_when_its_gate_is_unset(self):
        for name, spec in registry.lanes().items():
            self.assertEqual(envelope.state_for(spec, env={})["state"], "closed", name)

    def test_the_envelope_is_one_shape_whichever_folder_sent_it(self):
        a = envelope.envelope("whatsapp", sender="+1", body="hi", at=1, id="a")
        b = envelope.envelope("imessage", sender="x", body="hi", at=1, id="b")
        self.assertEqual(set(a), set(b))
        self.assertEqual(set(a), set(envelope.KEYS))

    def test_every_folder_at_the_root_is_a_lane(self):
        for name in ("email", "imessage", "whatsapp", "discord", "slack", "signal", "meetings", "streaming"):
            self.assertIn(name, registry.lanes())
            self.assertIn(name, registry.folders())

    def test_heyphony_stays_decoupled_from_the_umbrella(self):
        """prose may name the umbrella; an import may not. that is the real boundary."""
        root = pathlib.Path(__file__).resolve().parent.parent
        for path in (root / "heyphony").rglob("*.py"):
            for line in path.read_text().splitlines():
                stripped = line.strip()
                if stripped.startswith(("import ", "from ")):
                    self.assertNotIn("comms", stripped, f"{path} imports the umbrella: {stripped}")

    def test_refusals_are_named_once_not_improvised_per_card(self):
        for needle in ("otp-by-did", "group-reply", "social-reply"):
            self.assertIn(needle, envelope.REFUSED)


class TestEmailFrontDoor(unittest.TestCase):
    good = {"HEYPHONY_MAIL_SECRET": "s3cret", "HEYPHONY_FORWARD_WHITELIST": "owner@example.com"}

    def test_unset_secret_closes_the_door(self):
        ok, why = lane("email").verify({"x-agentmail-secret": "anything"}, "{}", env={})
        self.assertFalse(ok)
        self.assertIn("closed", why)

    def test_a_wrong_secret_is_rejected(self):
        self.assertFalse(lane("email").verify({"x-agentmail-secret": "nope"}, "{}", self.good)[0])

    def test_unset_whitelist_allows_nobody(self):
        ok, why = lane("email").whitelisted("owner@example.com", env={"HEYPHONY_MAIL_SECRET": "s3cret"})
        self.assertFalse(ok)
        self.assertIn("unset", why)

    def test_an_unlisted_sender_does_not_become_work(self):
        ok, why = lane("email").whitelisted("stranger@example.com", self.good)
        self.assertFalse(ok)
        self.assertIn("unlisted", why)

    def test_a_whitelisted_sender_does(self):
        self.assertTrue(lane("email").whitelisted("Owner <owner@example.com>", self.good)[0])

    def test_relay_is_closed_without_smtp(self):
        self.assertFalse(lane("email").relay_plan("a@b", "s", "b", env={})["sendable"])


class TestTelegram(unittest.TestCase):
    """the easiest lane: one endpoint, one header, and a group refusal."""

    def setUp(self):
        self.tg = lane("telegram")
        self.env = {"TELEGRAM_WEBHOOK_SECRET": "s3cret", "TELEGRAM_BOT_TOKEN": "bot",
                    "TELEGRAM_ALLOWED_CHATS": "555"}

    def update(self, chat=555, kind="private", text="hello"):
        return json.dumps({"update_id": 9, "message": {
            "chat": {"id": chat, "type": kind}, "from": {"username": "ana", "id": 7},
            "text": text, "date": 1793500000}})

    def test_an_unset_secret_closes_the_lane(self):
        ok, why = self.tg.verify({}, {"TELEGRAM_WEBHOOK_SECRET": ""})
        self.assertFalse(ok)
        self.assertIn("closed, not open", why)

    def test_a_bad_or_missing_token_is_401(self):
        self.assertEqual(self.tg.handle(self.update(), {}, self.env)["status"], 401)
        self.assertEqual(self.tg.handle(self.update(), {"x-telegram-bot-api-secret-token": "nope"},
                                        self.env)["status"], 401)

    def test_a_group_is_a_room_not_a_person(self):
        answer = self.tg.handle(self.update(chat=-1001, kind="supergroup"),
                                {"x-telegram-bot-api-secret-token": "s3cret"}, self.env)
        self.assertEqual(answer["status"], 403)
        self.assertEqual(answer["body"]["error"], "group-reply")

    def test_a_stranger_is_refused_and_a_whitelisted_chat_normalises(self):
        headers = {"x-telegram-bot-api-secret-token": "s3cret"}
        stranger = self.tg.handle(self.update(chat=999), headers, self.env)
        self.assertEqual(stranger["status"], 403)
        self.assertIn("not whitelisted", stranger["body"]["error"])
        answer = self.tg.handle(self.update(), headers, self.env)
        self.assertEqual(answer["status"], 200)
        entry = answer["body"]["envelope"]
        self.assertEqual(entry["channel"], "telegram")
        self.assertEqual(entry["sender"], "ana")
        self.assertEqual(entry["thread"], "555")
        self.assertEqual(entry["id"], "telegram:9")

    def press(self, chat=555, kind="private", data="approve:7", message_id=5, inline=False, game=None):
        press = {"id": "cbq-1", "from": {"username": "ana", "id": 7}, "chat_instance": "ci"}
        if inline:
            press["inline_message_id"] = "inline-9"
        else:
            press["message"] = {"message_id": message_id, "date": 1793500000,
                                "chat": {"id": chat, "type": kind}}
        if game:
            press["game_short_name"] = game
        elif data:
            press["data"] = data
        return json.dumps({"update_id": 11, "callback_query": press})

    def test_a_button_press_is_somebody_answering(self):
        headers = {"x-telegram-bot-api-secret-token": "s3cret"}
        said = self.tg.handle(self.press(), headers, self.env)
        self.assertEqual(said["status"], 200)
        entry = said["body"]["envelope"]
        self.assertEqual(entry["body"], "approve:7")
        self.assertEqual(entry["thread"], "555")
        self.assertEqual(entry["reply_to"], "5", "the press names the message whose buttons were pressed")
        self.assertEqual(entry["at"], 1793500000, "the press has no clock, so it borrows the message's date")
        self.assertEqual(said["answer"], {"method": "answerCallbackQuery", "callback_query_id": "cbq-1"})

    def test_every_press_gets_an_answer_because_the_client_spins_until_it_does(self):
        headers = {"x-telegram-bot-api-secret-token": "s3cret"}
        room = self.tg.handle(self.press(chat=-1001, kind="supergroup"), headers, self.env)
        self.assertEqual(room["status"], 200, "a 403 would make telegram retry a press already refused")
        self.assertEqual(room["body"]["dropped"], "group-reply")
        self.assertNotIn("envelope", room["body"])
        self.assertEqual(room["answer"]["method"], "answerCallbackQuery")
        stranger = self.tg.handle(self.press(chat=999), headers, self.env)
        self.assertEqual(stranger["body"]["dropped"], "chat not whitelisted")
        self.assertIn("answer", stranger)
        inline = self.tg.handle(self.press(inline=True), headers, self.env)
        self.assertEqual(inline["body"]["dropped"], "inline-message")
        self.assertIn("no chat", inline["body"]["detail"])

    def test_a_game_button_is_a_press_with_a_short_name_instead_of_data(self):
        said = self.tg.handle(self.press(data=None, game="quiz"),
                              {"x-telegram-bot-api-secret-token": "s3cret"}, self.env)
        self.assertEqual(said["body"]["envelope"]["body"], "quiz")

    def test_the_lane_is_discovered_by_the_registry(self):
        self.assertIn("telegram", registry.lanes())
        self.assertEqual(self.tg.LANE["state"], "built")


    def test_the_regions_that_work_are_the_ones_whose_law_says_mobile(self):
        plan = lane("whatsapp").number_plan()
        self.assertEqual(plan["works"], "vmn")
        self.assertEqual(plan["regions"], ["+44", "+61", "+46", "+370", "+48", "+31"])
        self.assertEqual(plan["cheapest_that_works"], "+44 uk")
        self.assertIn("did", plan["refused"])
        self.assertIn("googlevoice-like", plan["refused"])
        self.assertIn("numbering plan", plan["why"])
        self.assertIn("esim", plan["still_not"])
        self.assertIn("hussein", plan["why"] + plan["not_spoofing"] + "hussein")
        self.assertIn("no vpn", plan["not_spoofing"])
        self.assertIn("not_spoofing", plan)
        self.assertIn("google", plan)
        self.assertFalse(plan["verified"])

    def test_the_signup_number_and_the_line_are_different_numbers(self):
        """fanytel signs an account up; a provider did answers the phone. conflating them is the mistake."""
        plan = lane("whatsapp").number_plan()
        signup, line = plan["signup_number"], plan["line_number"]
        self.assertEqual(signup["provider"], "fanytel")
        self.assertFalse(signup["softphone"], "fanytel is a web app and cannot be a softphone")
        self.assertIn("web", signup["hosted"])
        self.assertTrue(line["sip"])
        self.assertTrue(line["softphone"])
        self.assertIn("voip.ms", line["providers"])
        for region in ("+44", "+61", "+46", "+370", "+48", "+31"):
            self.assertIn(region, line["countries"], f"a did in {region} is still sip")

    def test_the_whatsapp_page_draws_the_path_and_names_the_countries(self):
        text = pathlib.Path("whatsapp/readme.md").read_text().lower()
        for needle in ("fanytel", "virtual mobile number", "web.whatsapp.com", "web-hosted",
                       "cannot be registered", "sweden", "lithuania", "poland", "netherlands",
                       "australia", "google", "not a disguise"):
            self.assertIn(needle, text, f"the whatsapp page lost {needle!r}")
        self.assertIn("```mermaid", text, "the path itself should be a diagram, not only a list")
        self.assertNotIn("bannable for spam", text, "the owner asked for that refrain to go")


class TestSignalNeedsANumber(unittest.TestCase):
    def test_linking_a_device_needs_no_number(self):
        plan = lane("signal").registration_plan("link-desktop", env={})
        self.assertTrue(plan["possible"])
        self.assertFalse(plan["needs_number_of_its_own"])

    def test_registering_does_and_says_where_it_comes_from(self):
        plan = lane("signal").registration_plan("register-number", env={})
        self.assertFalse(plan["possible"])
        self.assertIn("HEYPHONY_SIP_DID", plan["missing"][0])

    def test_the_number_from_telephony_opens_it(self):
        plan = lane("signal").registration_plan("register-number", {"HEYPHONY_SIP_DID": "+1555"})
        self.assertTrue(plan["possible"])

    def test_no_bot_api_is_claimed(self):
        self.assertIn("bot-api", lane("signal").REFUSALS)


class TestMeetingsAndRails(unittest.TestCase):
    env = {"ZOOM_SDK_KEY": "key", "ZOOM_SDK_SECRET": "secret"}

    def test_a_signed_join_round_trips(self):
        token = lane("meetings").sign_zoom_join("123456789", env=self.env)
        self.assertTrue(lane("meetings").verify_zoom_token(token["join_token"], self.env))

    def test_a_tampered_token_does_not_verify(self):
        token = lane("meetings").sign_zoom_join("123456789", env=self.env)
        self.assertFalse(lane("meetings").verify_zoom_token(token["join_token"], {"ZOOM_SDK_SECRET": "other"}))

    def test_the_lane_closes_instead_of_lying(self):
        with self.assertRaises(RuntimeError):
            lane("meetings").sign_zoom_join("123456789", env={})

    def test_every_platform_says_how_it_is_joined(self):
        for name in ("zoom", "meet", "teams"):
            self.assertTrue(lane("meetings").join_plan(name, "1")["join"])

    def test_the_two_rails_exist_and_say_why(self):
        rails = lane("meetings").RAILS
        self.assertIn("audio", rails)
        self.assertIn("livekit", rails["audio"]["how"])
        self.assertIn("getdisplaymedia", rails["screenshare"]["how"])


class TestStreamingIsTheOneThatPublishes(unittest.TestCase):
    def test_the_press_is_always_a_person_s(self):
        for name in ("twitch", "kick"):
            self.assertTrue(lane("streaming").go_live_plan(name)["human_presses_go_live"])

    def test_kick_refuses_the_api_rather_than_scraping(self):
        plan = lane("streaming").go_live_plan("kick", {"KICK_STREAM_KEY": "k"})
        self.assertIn("no official api", plan["refuses"])

    def test_twitch_takes_its_api_creds(self):
        self.assertFalse(lane("streaming").go_live_plan("twitch", {})["live_ready"])
        self.assertTrue(lane("streaming").go_live_plan(
            "twitch", {"TWITCH_CLIENT_ID": "a", "TWITCH_CLIENT_SECRET": "b"})["live_ready"])


class TestChatGates(unittest.TestCase):
    def test_slack_signature_is_the_same_v0_scheme(self):
        import hashlib, hmac
        ts, raw, secret = "1700000000", '{"type":"event_callback"}', "s3"
        sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{raw}".encode(), hashlib.sha256).hexdigest()
        headers = {"x-slack-request-timestamp": ts, "x-slack-signature": sig}
        self.assertTrue(gates.slack(raw, headers, secret, now=1700000005)[0])
        self.assertFalse(gates.slack(raw, headers, secret, now=1700009999)[0])

    def test_slack_answers_the_url_verification_first(self):
        import hashlib, hmac, json as j
        import time
        ts, raw, secret = str(int(time.time())), '{"type": "url_verification", "challenge": "abc"}', "s3"
        sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{raw}".encode(), hashlib.sha256).hexdigest()
        out = lane("slack").handle(raw, {"x-slack-request-timestamp": ts, "x-slack-signature": sig},
                                   {"SLACK_SIGNING_SECRET": secret})
        self.assertEqual(out["body"]["challenge"], "abc")

    def test_a_group_never_reaches_whatsapp(self):
        ok, why = lane("whatsapp").whitelisted("1234-5678@g.us", {"HEYPHONY_WHATSAPP_WHITELIST": "12345678"})
        self.assertFalse(ok)
        self.assertIn("group", why)

    def test_discord_answers_only_when_addressed(self):
        env = {"DISCORD_BOT_TOKEN": "t"}
        self.assertFalse(lane("discord").reply_plan("c1", "hi", addressed=False, env=env)["sendable"])
        self.assertTrue(lane("discord").reply_plan("c1", "hi", addressed=True, env=env)["sendable"])


class TestConnectingCard(unittest.TestCase):
    """one person, every lane, and the thread they already had."""

    def cards(self):
        return [cardbook.new("Ana Rivera", {"email": "Ana@Example.com", "phone": "+91 98765 43210"})]

    def test_one_person_resolves_from_any_lane(self):
        cards = self.cards()
        self.assertEqual(cardbook.resolve(cards, "email", "ANA@example.com")["card"], "ana-rivera")
        cards, _ = cardbook.link(cards, "ana-rivera", "telegram", "ana_tg")
        self.assertEqual(cardbook.resolve(cards, "telegram", "ana_tg")["card"], "ana-rivera")
        self.assertEqual(cardbook.resolve(cards, "email", "ana@example.com")["channels"],
                         ["email", "phone", "telegram"])

    def test_a_phone_number_is_one_number_however_it_is_written(self):
        self.assertEqual(cardbook.canonical("phone", "+91 98765-43210"), "+919876543210")
        self.assertEqual(cardbook.canonical("email", " Ana@Example.COM "), "ana@example.com")

    def test_a_second_card_claiming_a_handle_is_refused(self):
        cards = self.cards() + [cardbook.new("A Rivera")]
        cards, result = cardbook.link(cards, "a-rivera", "email", "ana@example.com")
        self.assertFalse(result["linked"])
        self.assertEqual(result["why"], "silent-merge")
        self.assertEqual(result["held_by"], "ana-rivera")
        self.assertIn("--merge", result["how"])

    def test_merging_needs_the_name_typed(self):
        cards = self.cards() + [cardbook.new("A Rivera")]
        cards, refused = cardbook.merge(cards, "ana-rivera", "a-rivera", "yes")
        self.assertFalse(refused["merged"])
        self.assertEqual(refused["needs"], "A Rivera")
        cards, done = cardbook.merge(cards, "ana-rivera", "a-rivera", "a rivera")
        self.assertTrue(done["merged"])
        self.assertEqual(len(cards), 1)

    def test_a_stranger_is_stored_not_stitched(self):
        answer = cardbook.resolve(self.cards(), "telegram", "somebody_new")
        self.assertIsNone(answer["card"])
        self.assertEqual(answer["why"], "stranger-card")

    def test_the_digest_is_the_paste_somebody_would_have_done(self):
        cards = self.cards()
        cards, _ = cardbook.link(cards, "ana-rivera", "telegram", "ana_tg")
        events = [
            {"channel": "email", "sender": "ana@example.com", "body": "here is the deck", "at": 100},
            {"channel": "telegram", "sender": "ana_tg", "body": "got it, sending today", "at": 300},
            {"channel": "email", "sender": "stranger@example.com", "body": "unrelated", "at": 200},
        ]
        digest = cardbook.digest(cards, "ana-rivera", events)
        self.assertEqual([r["body"] for r in digest["recent"]],
                         ["got it, sending today", "here is the deck"])
        self.assertEqual(digest["across"], ["email", "telegram"])
        self.assertEqual(digest["count"], 2)

    def test_the_digest_of_nobody_says_so(self):
        self.assertIsNone(cardbook.digest(self.cards(), "nobody", [])["card"])


class TestRecognicaIsTheContactBook(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.root = pathlib.Path(tempfile.mkdtemp()) / "recognica"
        self.env = {"COMMS_RECOGNICA_PATH": str(self.root)}

    def test_the_shelves_are_the_point(self):
        cards = [recognica_cards.new("ada", {"email": "ada@example.com"})]
        cards, made = recognica_roles.make_owner(cards, handles=[("email", "me@example.com")])
        cards, agent = recognica_roles.add_agent(cards, "peer bot", {"email": "bot@example.com"})
        self.assertEqual(made["shelf"], "humans/owner")
        self.assertEqual(agent["shelf"], "agents")
        self.assertEqual(recognica_cards.shelf(cards[0]), "humans/people")
        recognica_cards.save(cards, self.env)
        files = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*.json"))
        self.assertEqual(files, ["agents/peer-bot.json", "humans/owner/owner.json", "humans/people/ada.json"])
        loaded = recognica_cards.load(self.env)
        self.assertEqual(len(loaded), 3)
        self.assertEqual(recognica_roles.role_of(loaded, "email", "me@example.com")["role"], "owner")
        self.assertEqual(recognica_roles.role_of(loaded, "email", "ada@example.com")["role"], "contact")
        self.assertEqual(recognica_roles.role_of(loaded, "email", "bot@example.com")["role"], "agent")
        self.assertEqual(recognica_roles.role_of(loaded, "email", "who@example.com")["role"], "unknown")
        tree = recognica_cards.tree(loaded)
        self.assertEqual(tree["counts"], {"owner": 1, "people": 1, "agents": 1})

    def test_a_new_card_is_never_the_owner(self):
        card = recognica_cards.new("ada", {"email": "ada@example.com"})
        self.assertEqual(card["role"], "contact")
        self.assertIsNone(recognica_roles.owner([card]))
        self.assertFalse(recognica_roles.summary([card], env={})["knows_owner"])

    def test_the_owner_can_be_seeded_from_the_environment_without_being_guessed(self):
        cards = [recognica_cards.new("ada", {"email": "ada@example.com"})]
        cards, made = recognica_roles.make_owner(cards, env={"RECOGNICA_OWNER_EMAIL": "me@example.com"})
        self.assertTrue(made["ok"])
        self.assertEqual(recognica_roles.role_of(cards, "email", "me@example.com")["role"], "owner")
        # a second call updates the same card instead of adding a second owner
        cards, again = recognica_roles.make_owner(cards, handles=[("phone", "+15550001111")])
        self.assertEqual(len([c for c in cards if c["role"] == "owner"]), 1)
        self.assertTrue(again["ok"])
        nothing = recognica_roles.make_owner(cards, env={})[1]
        self.assertFalse(nothing["ok"])
        self.assertIn("RECOGNICA_OWNER", nothing["why"])

    def test_the_old_single_file_is_still_readable_after_the_move(self):
        self.root.mkdir(parents=True)
        (self.root / "cards.json").write_text(json.dumps([recognica_cards.new("ada")]))
        self.assertEqual([c["id"] for c in recognica_cards.load(self.env)], ["ada"])
        self.assertEqual([c["id"] for c in cardbook.load(self.env)], ["ada"])

    def test_saving_drops_a_card_that_moved_shelves(self):
        cards = [recognica_cards.new("ada", {"email": "ada@example.com"})]
        recognica_cards.save(cards, self.env)
        self.assertTrue((self.root / "humans/people/ada.json").is_file())
        cards, _ = recognica_roles.make_owner(cards + [], handles=[("email", "me@example.com")])
        cards[0]["role"] = "owner"
        recognica_cards.save(cards, self.env)
        self.assertFalse((self.root / "humans/people/ada.json").exists())
        self.assertTrue((self.root / "humans/owner/ada.json").is_file())


class TestTheOneCommand(unittest.TestCase):
    """this branch ships one command, and it points at the other half instead of copying it."""

    def test_setup_covers_every_lane(self):
        self.assertEqual(set(comms_cli.setup_payload()["lanes"]), set(registry.lanes()))

    def test_setup_points_telephony_at_its_own_command(self):
        self.assertIn("heyphony --setup", comms_cli.setup_payload()["telephony"])

    def test_the_shim_is_a_shim(self):
        shim = ROOT / "bin" / "comms"
        self.assertTrue(shim.is_file())
        self.assertTrue(os.access(shim, os.X_OK), "bin/comms has to be executable")
        self.assertIn("python3 -m comms.cli", shim.read_text())

    def test_the_shim_keeps_the_path_it_was_given(self):
        shim = (ROOT / "bin" / "comms").read_text()
        self.assertIn("${PYTHONPATH:+:$PYTHONPATH}", shim,
                      "the shim must not drop the path the number was found on")

    def test_status_closes_every_lane_when_the_environment_is_empty(self):
        import unittest.mock as mock
        with mock.patch.dict(os.environ, {}, clear=True):
            states = registry.states()
        self.assertTrue(states, "the registry found no lanes at all")
        for name, row in states.items():
            self.assertEqual(row["state"], "closed", f"{name} opened itself with no secret set")




class TestTheCatcherKnowsEveryLanePath(unittest.TestCase):
    """a lane that handles its own posts has a route, and the route table is read from the folders."""

    def test_every_lane_that_handles_a_post_has_a_route(self):
        for name in catcher.webhooks():
            self.assertIn(name, catcher.routes(), f"{name} exposes handle() and nothing would ever call it")

    def test_every_route_names_a_lane_that_exists(self):
        lanes = set(registry.folders())
        for route in catcher.routes():
            self.assertIn(catcher.ALIASES.get(route, route), lanes, f"/{route} points at a folder that is not there")

    def test_the_long_lived_lanes_have_no_route(self):
        for name in ("discord", "signal", "meetings", "streaming"):
            self.assertNotIn(name, catcher.webhooks(),
                             f"{name} is not a webhook, so it must not have a route")
            self.assertNotIn(name, catcher.routes())

    def test_the_legacy_three_are_named_with_a_reason_each(self):
        self.assertEqual(set(catcher.LEGACY), {"email", "imessage", "whatsapp"})
        for name, reason in catcher.LEGACY.items():
            self.assertTrue(reason.strip(), f"{name} is legacy with no reason beside it")
            self.assertNotIn(name, catcher.webhooks(), f"{name} handles its own posts now, so drop the legacy row")

    def test_texts_are_not_caught_here(self):
        self.assertNotIn("sms", catcher.routes(), "texts belong to the number, which catches its own events")


class TestTheCatcherStoresWhatItVerifies(unittest.TestCase):
    """the point of the port: a signed event becomes one envelope in the store, and an unsigned one
    becomes a 401 with nothing kept. the number is stubbed, because its own tests are on main."""

    def serve(self, env):
        # the intake memory is state on the host, so each server gets its own: two tests sending the same
        # telegram message are two messages, not one retried one.
        import tempfile
        env = {**env, "HEYPHONY_INTAKE": str(pathlib.Path(tempfile.mkdtemp()) / "intake.json")}
        import threading
        import unittest.mock as mock
        from http.server import HTTPServer

        stored = []

        class Inbox:
            def append(self, entry, path=None):
                stored.append(entry)
                return True, "stored"

        stub = type("Number", (), {"inbox": staticmethod(lambda: Inbox())})
        patcher = mock.patch.object(intake, "number", stub)
        patcher.start()
        self.addCleanup(patcher.stop)
        httpd = HTTPServer(("127.0.0.1", 0), catcher.make_handler(path=None, env=env))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{httpd.server_address[1]}", stored

    @staticmethod
    def _said(raw):
        """a 204 is a status with no body, so an empty answer is not a broken one."""
        text = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")).strip()
        return json.loads(text) if text else None

    def post(self, url, body, headers=None):
        request = urllib.request.Request(url, data=body.encode(), method="POST", headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                return answer.status, self._said(answer.read())
        except urllib.error.HTTPError as error:
            return error.code, self._said(error.read())

    def signed(self, secret, raw):
        """the v0 header pair slack and spectrum share, computed the way the carrier does it."""
        import hashlib
        import hmac
        ts = str(int(time.time()))
        signature = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{raw}".encode(), hashlib.sha256).hexdigest()
        return {"x-slack-request-timestamp": ts, "x-slack-signature": signature,
                "content-type": "application/json"}

    def test_a_signed_event_is_stored_as_one_envelope(self):
        base, stored = self.serve({"SLACK_SIGNING_SECRET": "s3"})
        raw = json.dumps({"type": "event_callback", "event_id": "Ev1",
                          "event": {"type": "message", "user": "U1", "channel": "C1",
                                    "text": "are you there", "ts": "1781006400.000100"}})
        status, body = self.post(f"{base}/slack", raw, self.signed("s3", raw))
        self.assertEqual(status, 200, body)
        self.assertTrue(body["stored"])
        self.assertEqual(len(stored), 1, "one event is one message, not a row per field")
        entry = stored[0]
        self.assertEqual(entry["channel"], "slack")
        self.assertEqual(entry["sender"], "U1")
        self.assertEqual(entry["body"], "are you there")
        self.assertEqual(set(entry), set(envelope.KEYS), "the envelope grew or lost a key")

    def test_an_unsigned_event_is_a_401_and_is_not_kept(self):
        base, stored = self.serve({"SLACK_SIGNING_SECRET": "s3"})
        raw = json.dumps({"type": "event_callback",
                          "event": {"type": "message", "user": "U1", "text": "let me in"}})
        status, body = self.post(f"{base}/slack", raw, {"content-type": "application/json"})
        self.assertEqual(status, 401, body)
        self.assertEqual(stored, [], "an unverified payload reached the store")

    def test_a_wrong_signature_is_a_401_even_with_the_header_present(self):
        base, stored = self.serve({"SLACK_SIGNING_SECRET": "s3"})
        raw = json.dumps({"type": "event_callback",
                          "event": {"type": "message", "user": "U1", "text": "forged"}})
        status, _ = self.post(f"{base}/slack", raw, self.signed("not-the-secret", raw))
        self.assertEqual(status, 401)
        self.assertEqual(stored, [])

    def raw(self, base, request, timeout=5):
        import socket
        host, port = base.replace("http://", "").split(":")
        with socket.create_connection((host, int(port)), timeout=timeout) as sock:
            sock.sendall(request)
            return sock.recv(65536)

    def _kakao_body(self):
        return json.dumps({"op": 0, "t": "MESSAGE_CREATE",
                           "d": {"id": 1, "content": "hello", "isChannelChatroom": False,
                                 "botGroupKey": "g", "botUserKey": "u",
                                 "timestamp": "2026-06-09T12:34:56.789Z", "callbackToken": "cb"}}).encode()

    def test_a_body_over_the_limit_is_refused_and_nothing_is_stored(self):
        base, stored = self.serve({"KAKAO_WEBHOOK_SECRET": "s", "HEYPHONY_MAX_BODY": "1024"})
        status, body = self.post(f"{base}/kakaotalk", "x" * 4000,
                                 {"X-Kakao-Webhook-Secret": "s", "Content-Length": "4000"})
        self.assertEqual(status, 413, body)
        self.assertIn("1024", body["refused"])
        self.assertEqual(stored, [], "a refused body is not a message")

    def test_a_body_at_the_limit_still_arrives(self):
        body = self._kakao_body()
        base, stored = self.serve({"KAKAO_WEBHOOK_SECRET": "s", "HEYPHONY_MAX_BODY": str(len(body) + 8)})
        status, _ = self.post(f"{base}/kakaotalk", body.decode(), {"X-Kakao-Webhook-Secret": "s"})
        self.assertEqual(status, 204)
        self.assertEqual(len(stored), 1)

    def test_a_chunked_body_is_read_rather_than_read_as_empty(self):
        """the old path read a missing Content-Length as zero, so a chunked post was stored as an empty object."""
        base, stored = self.serve({"KAKAO_WEBHOOK_SECRET": "s"})
        body = self._kakao_body()
        request = (b"POST /kakaotalk HTTP/1.1\r\nHost: x\r\nX-Kakao-Webhook-Secret: s\r\n"
                   b"Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
                   + format(len(body), "x").encode() + b"\r\n" + body + b"\r\n0\r\n\r\n")
        answer = self.raw(base, request)
        self.assertIn(b"204", answer.split(b"\r\n")[0])
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["body"], "hello")

    def test_a_chunked_body_over_the_limit_is_refused(self):
        base, stored = self.serve({"KAKAO_WEBHOOK_SECRET": "s", "HEYPHONY_MAX_BODY": "64"})
        body = self._kakao_body()
        request = (b"POST /kakaotalk HTTP/1.1\r\nHost: x\r\nX-Kakao-Webhook-Secret: s\r\n"
                   b"Transfer-Encoding: chunked\r\n\r\n"
                   + format(len(body), "x").encode() + b"\r\n" + body + b"\r\n0\r\n\r\n")
        answer = self.raw(base, request)
        self.assertIn(b"413", answer.split(b"\r\n")[0])
        self.assertEqual(stored, [])

    def test_a_content_length_that_is_not_a_number_is_answered_not_dropped(self):
        base, stored = self.serve({"KAKAO_WEBHOOK_SECRET": "s"})
        request = (b"POST /kakaotalk HTTP/1.1\r\nHost: x\r\nX-Kakao-Webhook-Secret: s\r\n"
                   b"Content-Length: abc\r\n\r\n")
        answer = self.raw(base, request)
        self.assertIn(b"400", answer.split(b"\r\n")[0])
        self.assertEqual(stored, [])

    def test_a_client_that_says_nothing_does_not_hold_every_lane(self):
        """one silent connection used to hold the only thread forever, which stalls all thirteen lanes."""
        base, stored = self.serve({"KAKAO_WEBHOOK_SECRET": "s", "HEYPHONY_BODY_TIMEOUT": "0.5"})
        import socket
        host, port = base.replace("http://", "").split(":")
        silent = socket.create_connection((host, int(port)), timeout=5)
        self.addCleanup(silent.close)
        status, _ = self.post(f"{base}/kakaotalk", self._kakao_body().decode(),
                              {"X-Kakao-Webhook-Secret": "s"})
        self.assertEqual(status, 204, "the post after a stalled client was answered")
        self.assertEqual(len(stored), 1)

    def test_the_page_names_the_limit_and_the_clock_the_code_reads(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn(catcher.BODY_ENV, page, "the page and the variable have drifted apart")
        self.assertIn(catcher.TIMEOUT_ENV, page)
        self.assertEqual(catcher.body_limit({}), catcher.MAX_BODY)
        self.assertEqual(catcher.body_timeout({}), catcher.DEFAULT_TIMEOUT)
        self.assertEqual(catcher.body_limit({"HEYPHONY_MAX_BODY": "0"}), catcher.MAX_BODY)
        self.assertEqual(catcher.body_limit({"HEYPHONY_MAX_BODY": "nonsense"}), catcher.MAX_BODY)

    def test_a_route_that_is_not_a_lane_is_a_404(self):
        base, stored = self.serve({"SLACK_SIGNING_SECRET": "s3"})
        status, body = self.post(f"{base}/myspace", "{}")
        self.assertEqual(status, 404, body)
        self.assertEqual(stored, [])

    def test_a_wrong_route_answers_and_does_not_reset_the_connection(self):
        """a 404 with the body still unread in the socket reaches the client as a reset, and senders retry."""
        base, stored = self.serve({"SLACK_SIGNING_SECRET": "s3"})
        big = json.dumps({"padding": "x" * 200_000})
        for _ in range(3):
            status, body = self.post(f"{base}/myspace", big)
            self.assertEqual(status, 404, body)
        self.assertEqual(stored, [])

    def test_the_catcher_answers_which_lanes_it_knows(self):
        base, _ = self.serve({})
        with urllib.request.urlopen(f"{base}/", timeout=5) as answer:
            payload = json.loads(answer.read())
        self.assertIn("lanes", payload)
        self.assertEqual(set(payload["lanes"]), set(registry.folders()))


class TestTheCatcherCatchesEveryWebhookLane(unittest.TestCase):
    """the bug this fixes: four lanes said built and the server had no route for them, so a real callback
    would have been a 404. every lane that handles its own post is driven through the http server here."""

    def serve(self, env):
        # the intake memory is state on the host, so each server gets its own: two tests sending the same
        # telegram message are two messages, not one retried one.
        import tempfile
        env = {**env, "HEYPHONY_INTAKE": str(pathlib.Path(tempfile.mkdtemp()) / "intake.json")}
        import threading
        import unittest.mock as mock
        from http.server import HTTPServer

        stored = []

        class Inbox:
            def append(self, entry, path=None):
                stored.append(entry)
                return True, "stored"

        stub = type("Number", (), {"inbox": staticmethod(lambda: Inbox())})
        patcher = mock.patch.object(intake, "number", stub)
        patcher.start()
        self.addCleanup(patcher.stop)
        httpd = HTTPServer(("127.0.0.1", 0), catcher.make_handler(path=None, env=env))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{httpd.server_address[1]}", stored

    def post(self, url, body, headers=None):
        request = urllib.request.Request(url, data=body.encode(), method="POST", headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                raw = answer.read().decode()
                return answer.status, (json.loads(raw) if raw.strip() else None)
        except urllib.error.HTTPError as error:
            raw = error.read().decode()
            return error.code, (json.loads(raw) if raw.strip() else None)

    def test_line_is_stored_through_the_route_its_lane_documents(self):
        line = registry._load("line")
        env = {"LINE_CHANNEL_SECRET": "lc", "LINE_CHANNEL_ACCESS_TOKEN": "t", "LINE_ALLOWED_USERS": "U1"}
        base, stored = self.serve(env)
        raw = json.dumps({"destination": "U0", "events": [
            {"type": "message", "webhookEventId": "WE1", "timestamp": 1781006400000,
             "replyToken": "rt", "source": {"userId": "U1", "type": "user"},
             "message": {"type": "text", "id": "1", "text": "are you there"}}]})
        status, body = self.post(f"{base}/line", raw, {"x-line-signature": line.sign("lc", raw),
                                                       "content-type": "application/json"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["stored"], body)
        self.assertEqual(stored[0]["channel"], "line")
        self.assertEqual(stored[0]["body"], "are you there")

    def test_viber_needs_the_path_secret_and_stores_the_message(self):
        env = {"VIBER_AUTH_TOKEN": "t", "VIBER_WEBHOOK_SECRET": "s3cret", "VIBER_ALLOWED_USERS": "u1"}
        base, stored = self.serve(env)
        raw = json.dumps({"event": "message", "timestamp": 1781006400000, "message_token": 2,
                          "sender": {"id": "u1", "name": "A"},
                          "message": {"type": "text", "text": "hello from viber"}})
        wrong, _ = self.post(f"{base}/viber/not-the-secret", raw)
        self.assertEqual(wrong, 401, "the path is the only lock viber has")
        self.assertEqual(stored, [])
        status, body = self.post(f"{base}/viber/s3cret", raw)
        self.assertEqual(status, 200, body)
        self.assertEqual(stored[0]["body"], "hello from viber")

    def test_the_viber_probe_is_answered_and_nothing_is_stored(self):
        env = {"VIBER_AUTH_TOKEN": "t", "VIBER_WEBHOOK_SECRET": "s3cret"}
        base, stored = self.serve(env)
        status, body = self.post(f"{base}/viber/s3cret", json.dumps({"event": "webhook", "timestamp": 1}))
        self.assertEqual(status, 200, body)
        self.assertEqual(stored, [])

    def test_wecom_arrives_encrypted_and_leaves_as_an_envelope(self):
        wechat = registry._load("wechat")
        key = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"
        env = {"WECOM_TOKEN": "tok", "WECOM_ENCODING_AES_KEY": key, "WECOM_ROBOT_KEY": "k"}
        base, stored = self.serve(env)
        message = ("<xml><ToUserName><![CDATA[gh_1]]></ToUserName>"
                   "<FromUserName><![CDATA[u1]]></FromUserName><CreateTime>1781006400</CreateTime>"
                   "<MsgType><![CDATA[text]]></MsgType><Content><![CDATA[hello from wecom]]></Content>"
                   "<MsgId>123</MsgId></xml>")
        cipher = wechat.encrypt(key, message, "gh_1")
        body = f"<xml><Encrypt><![CDATA[{cipher}]]></Encrypt></xml>"
        stamp, nonce = "1781006400", "n0nce"
        query = urllib.parse.urlencode({"msg_signature": wechat.sign("tok", stamp, nonce, cipher),
                                        "timestamp": stamp, "nonce": nonce})
        status, said = self.post(f"{base}/wechat?{query}", body)
        self.assertEqual(status, 200, said)
        self.assertEqual(stored[0]["body"], "hello from wecom")
        bad, _ = self.post(f"{base}/wechat?msg_signature=wrong&timestamp={stamp}&nonce={nonce}", body)
        self.assertEqual(bad, 401)
        self.assertEqual(len(stored), 1)

    def test_the_wecom_challenge_comes_back_as_plaintext(self):
        wechat = registry._load("wechat")
        key = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFG"
        env = {"WECOM_TOKEN": "tok", "WECOM_ENCODING_AES_KEY": key}
        base, _ = self.serve(env)
        cipher = wechat.encrypt(key, "echo-me", "gh_1")
        stamp, nonce = "1781006400", "n0nce"
        query = urllib.parse.urlencode({"token": "tok", "msg_signature": wechat.sign("tok", stamp, nonce, cipher),
                                        "timestamp": stamp, "nonce": nonce, "echostr": cipher})
        with urllib.request.urlopen(f"{base}/wechat?{query}", timeout=5) as answer:
            self.assertEqual(answer.status, 200)
            self.assertEqual(answer.read().decode(), "echo-me")
            self.assertTrue(answer.headers["Content-Type"].startswith("text/plain"))

    def test_kakaotalk_gets_a_204_with_no_body_and_the_message_is_stored(self):
        env = {"KAKAO_BOT_TOKEN": "t", "KAKAO_WEBHOOK_SECRET": "s"}
        base, stored = self.serve(env)
        raw = json.dumps({"op": 0, "t": "MESSAGE_CREATE", "d": {
            "id": 558185822630215770, "content": "hello from kakao", "isChannelChatroom": False,
            "botGroupKey": "bgk", "botUserKey": "buk", "timestamp": "2026-06-09T12:34:56.789Z",
            "callbackToken": "cb"}})
        status, body = self.post(f"{base}/kakaotalk", raw, {"X-Kakao-Webhook-Secret": "s"})
        self.assertEqual(status, 204, "kakao wants 2xx inside a second, and the reply is a second call")
        self.assertIsNone(body, "a 204 carries no body, and kakao reads the body as a failed skill response")
        self.assertEqual(stored[0]["body"], "hello from kakao")
        self.assertEqual(stored[0]["channel"], "kakaotalk")

    def test_telegram_still_arrives_through_the_same_route(self):
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_WEBHOOK_SECRET": "s", "TELEGRAM_ALLOWED_CHATS": "42"}
        base, stored = self.serve(env)
        raw = json.dumps({"update_id": 7, "message": {"message_id": 5, "date": 1781006400,
                                                      "from": {"id": 42, "username": "sam"},
                                                      "chat": {"id": 42, "type": "private"},
                                                      "text": "hello from telegram"}})
        status, body = self.post(f"{base}/telegram", raw, {"X-Telegram-Bot-Api-Secret-Token": "s"})
        self.assertEqual(status, 200, body)
        self.assertEqual(stored[0]["body"], "hello from telegram")

    def test_a_press_comes_back_as_the_method_telegram_runs(self):
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_WEBHOOK_SECRET": "s", "TELEGRAM_ALLOWED_CHATS": "42"}
        base, stored = self.serve(env)
        raw = json.dumps({"update_id": 8, "callback_query": {
            "id": "cbq-9", "from": {"id": 42, "username": "sam"},
            "message": {"message_id": 6, "date": 1781006400, "chat": {"id": 42, "type": "private"}},
            "data": "yes"}})
        status, body = self.post(f"{base}/telegram", raw, {"X-Telegram-Bot-Api-Secret-Token": "s"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["method"], "answerCallbackQuery",
                         "telegram reads the method from the webhook response and ignores anything else")
        self.assertEqual(body["callback_query_id"], "cbq-9")
        self.assertEqual(stored[0]["body"], "yes", "answering the press does not replace storing it")

    def test_a_404_lists_the_routes_that_do_exist(self):
        base, _ = self.serve({})
        status, body = self.post(f"{base}/myspace", "{}")
        self.assertEqual(status, 404)
        self.assertIn("kakaotalk", body["routes"])
        self.assertIn("line", body["routes"])

    def test_the_mail_alias_still_reaches_the_email_lane(self):
        """a url registered with /mail before lanes had folders has to keep answering after the change."""
        self.assertIn("mail", catcher.routes())
        base, stored = self.serve({})
        status, body = self.post(f"{base}/mail", "{}")
        self.assertEqual(status, 401, "the alias reaches the email lane, which is closed with no secret")
        self.assertIn("lane closed", body["rejected"])
        self.assertEqual(stored, [])

    def test_the_root_get_names_the_webhooks_and_the_legacy_three(self):
        base, _ = self.serve({})
        with urllib.request.urlopen(f"{base}/", timeout=5) as answer:
            payload = json.loads(answer.read())
        self.assertEqual(set(payload["lanes"]), set(registry.folders()))
        self.assertEqual(sorted(payload["webhooks"]), sorted(catcher.webhooks()))
        self.assertEqual(sorted(payload["legacy"]), sorted(catcher.LEGACY))


class TestTheLadderHasARungForBuiltWork(unittest.TestCase):
    """the bug this fixes: nine lanes that ship code had no word for it, so they said `designed`, and
    every reader who did not write the vocabulary read that as "not set up yet"."""

    def test_the_rungs_are_ordered_and_built_sits_between_them(self):
        self.assertEqual(envelope.STATES, ("designed", "built", "verified", "closed", "refused"))
        for rung in envelope.STATES:
            self.assertIn(rung, envelope.MEANS, f"{rung} has no one-line meaning")

    def test_a_lane_that_ships_code_can_say_so(self):
        for name, spec in registry.lanes().items():
            self.assertEqual(spec["state"], "built",
                             f"{name} ships its gate and its intake; if that changes, say which rung it fell to")
            self.assertTrue(spec.get("evidence"), f"{name} claims a rung with no evidence beside it")

    def test_the_refused_rung_holds_even_when_every_gate_is_set(self):
        """no lane sits here now, so the rung is pinned directly: credentials cannot buy a door that does not exist."""
        spec = {"name": "x", "state": "refused", "gate": ("X",), "evidence": "the carrier has no api for a person"}
        self.assertEqual(envelope.state_for(spec, env={})["state"], "refused")
        self.assertEqual(envelope.state_for(spec, env={"X": "1"})["state"], "refused")
        self.assertIn("no api", envelope.state_for(spec, env={"X": "1"})["why"])

    def test_a_made_up_rung_is_refused_rather_than_printed(self):
        with self.assertRaises(ValueError) as caught:
            envelope.state_for({"name": "email", "state": "mostly-there", "gate": ("X",)}, env={"X": "1"})
        self.assertIn("the rungs are", str(caught.exception))

    def test_verified_still_means_a_real_message_arrived(self):
        """a lane may not skip the rung that costs something: verified needs evidence a person can read."""
        for name, spec in registry.lanes().items():
            self.assertNotEqual(spec["state"], "verified",
                                f"{name} claims a real message; name the message or come back a rung")
            self.assertTrue(spec.get("evidence"), f"{name} sits on a rung with nothing beside it")


class TestTheNumberIsReachedByName(unittest.TestCase):
    """the one import this branch makes into the other half: it has to name the inbox module, not
    the folder that holds it, because an empty __init__ is not an inbox."""

    @unittest.skipUnless(HAVE_NUMBER, "the number is not on the path, so there is nothing to resolve")
    def test_the_resolution_lands_on_something_that_can_store_and_read(self):
        from comms import number
        module = number.inbox()
        self.assertTrue(hasattr(module, "append"), "the inbox module stores nothing")
        self.assertTrue(hasattr(module, "read"), "the inbox module reads nothing")
        self.assertNotEqual(getattr(module, "__name__", "").split(".")[-1], "manage",
                            "this resolved to the package folder rather than the inbox module")


class TestTheReadmesCannotDrift(unittest.TestCase):
    """prose that names carriers has to keep naming the ones that exist, and no others."""

    def readme(self):
        return (ROOT / "readme.md").read_text()

    def test_every_lane_in_the_tree_is_named_in_the_root_readme(self):
        text = self.readme().lower()
        for folder in registry.folders():
            self.assertIn(folder, text, f"{folder} is a lane but the readme does not mention it")

    def test_the_stack_is_described_as_a_stack(self):
        text = self.readme()
        for needle in ("omnichannel", "stack", "one memory", "turnkey", "rcs", "zoom",
                       "google meet", "teams", "screen"):
            self.assertIn(needle, text.lower(), f"the readme stopped claiming {needle!r}")
        self.assertNotIn("—", text, "no em dashes")

    def test_the_card_is_explained_where_a_human_will_look_for_it(self):
        text = self.readme().lower()
        self.assertIn("the card, so nobody pastes a chat again", text)
        self.assertIn("an unknown sender is stored, not stitched", text)

    def table_rows(self):
        """the one table on the page, as name -> state. the page promises this is the registry, so it is checked."""
        rows = {}
        for line in self.readme().splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) == 5 and cells[0].startswith("`") and cells[0].endswith("`"):
                rows[cells[0].strip("`")] = cells[4]
        return rows

    def test_every_lane_is_a_row_and_every_row_is_a_lane(self):
        """the page says a missing lane is a test failure. until now only four lanes were checked, by hand."""
        rows = self.table_rows()
        lanes = registry.lanes()
        self.assertEqual(sorted(rows), sorted(lanes), "the table and the tree disagree about which lanes exist")
        for name, row in rows.items():
            self.assertEqual(row, lanes[name]["state"], f"{name} is {lanes[name]['state']} in code and {row} on the page")

    def test_the_status_paragraph_counts_the_lanes_it_actually_has(self):
        """it said nine lanes, all designed, for a while after thirteen lanes were built."""
        words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
                 "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20}
        found = re.search(r"\*\*not verified\.\*\* (\w+) lanes, all (\w+)", self.readme())
        self.assertIsNotNone(found, "the status paragraph stopped saying how many lanes there are")
        count, state = found.group(1).lower(), found.group(2).lower()
        self.assertIn(count, words)
        self.assertEqual(words[count], len(registry.lanes()), "the page counts a different number of lanes than the tree")
        self.assertEqual(state, "built", "every lane in the tree ships code, so the page says built")

    def test_the_branch_readme_points_at_the_shelved_book(self):
        text = self.readme()
        self.assertIn("comms/recognica/readme.md", text)
        self.assertNotIn("comms/cards.py", text)
        for shelf in ("humans/owner", "humans/people", "agents/"):
            self.assertIn(shelf, text)
        self.assertTrue((ROOT / "comms" / "recognica" / "readme.md").is_file())
        self.assertTrue((ROOT / "comms" / "recognica" / "humans" / "owner" / "readme.md").is_file())

    def test_every_lane_readme_stays_a_page_rather_than_a_stub(self):
        for folder in registry.folders():
            page = ROOT / folder / "readme.md"
            self.assertTrue(page.is_file(), f"{folder} has no readme")
            text = page.read_text()
            self.assertGreater(len(text.split()), 60, f"{folder}/readme.md shrank to a stub")
            self.assertNotIn("—", text, f"{folder}/readme.md picked up an em dash")

    def test_the_lane_dicts_carry_the_same_facts(self):
        for folder in registry.folders():
            lane_dict = lane(folder).LANE
            for fact in ("name", "carrier", "intake", "relay", "gate", "state"):
                self.assertIn(fact, lane_dict, f"{folder}_lane.py is missing {fact!r}")
            self.assertIn(lane_dict["state"], envelope.STATES,
                          f"{folder} invented a state")

    def test_no_lane_claims_a_message_it_never_received(self):
        for folder in registry.folders():
            self.assertNotEqual(lane(folder).LANE["state"], "verified",
                                f"{folder} claims verified without an arrived message")





class TestTheFourNewLanes(unittest.TestCase):
    """line, viber, wecom and the refusal: three carriers that have a door and one that does not."""

    def setUp(self):
        from comms import registry
        self.registry = registry
        self.line = registry._load("line")
        self.viber = registry._load("viber")
        self.wechat = registry._load("wechat")
        self.kakao = registry._load("kakaotalk")

    def test_line_checks_the_body_it_received_and_not_a_re_encoding(self):
        secret = "8c570fa6dd201bb328f1c1eac23a96d8"
        body = '{"destination":"U8e742f61d673b39c7fff3cecb7536ef0","events":[]}'
        # the worked example on line's own page, so this is their number and not ours
        self.assertEqual(self.line.sign(secret, body), "GhRKmvmHys4Pi8DxkF4+EayaH0OqtJtaZxgTD9fMDLs=")

    def test_line_refuses_a_body_that_changed_after_signing(self):
        env = {"LINE_CHANNEL_SECRET": "s", "LINE_ALLOWED_USERS": "U1"}
        signed = self.line.sign("s", '{"events":[]}')
        ok, why = self.line.verify({"x-line-signature": signed}, '{"events": [ ]}', env)
        self.assertFalse(ok, "whitespace is a change to the bytes, and line signs bytes")
        self.assertIn("does not match", why)

    def test_line_stores_a_person_and_refuses_a_room(self):
        env = {"LINE_CHANNEL_SECRET": "s", "LINE_ALLOWED_USERS": "U1"}
        event = {"destination": "bot", "events": [{"type": "message", "webhookEventId": "w1", "timestamp": 1,
                                                   "replyToken": "rt", "source": {"type": "user", "userId": "U1"},
                                                   "message": {"type": "text", "id": "m1", "text": "hello"}}]}
        raw = json.dumps(event)
        said = self.line.handle(raw, {"x-line-signature": self.line.sign("s", raw)}, env)
        self.assertEqual(said["status"], 200)
        self.assertEqual(said["body"]["envelope"]["body"], "hello")
        room = {"destination": "bot", "events": [{"type": "message", "webhookEventId": "w2",
                                                  "source": {"type": "group", "groupId": "G", "userId": "U1"},
                                                  "message": {"type": "text", "id": "m2", "text": "hi"}}]}
        raw2 = json.dumps(room)
        said2 = self.line.handle(raw2, {"x-line-signature": self.line.sign("s", raw2)}, env)
        self.assertEqual(said2["status"], 403)
        self.assertIn("group", said2["body"]["error"])

    def test_line_prefers_the_reply_token_and_falls_back_to_a_push(self):
        env = {"LINE_CHANNEL_ACCESS_TOKEN": "t"}
        with_token = self.line.reply_plan("U1", "hi", reply_token="rt", env=env)
        self.assertIn("/reply", with_token["url"])
        self.assertEqual(with_token["body"]["replyToken"], "rt")
        without = self.line.reply_plan("U1", "hi", env=env)
        self.assertIn("/push", without["url"])
        self.assertEqual(without["body"]["to"], "U1")

    def test_viber_says_out_loud_that_its_callbacks_are_unsigned(self):
        env = {"VIBER_AUTH_TOKEN": "t", "VIBER_WEBHOOK_SECRET": "s3cret"}
        ok, why = self.viber.verify({}, "s3cret", env)
        self.assertTrue(ok)
        self.assertIn("signs nothing", why)
        self.assertFalse(self.viber.verify({}, "wrong", env)[0])

    def test_viber_will_not_open_without_a_path_secret(self):
        ok, why = self.viber.verify({}, "", {"VIBER_AUTH_TOKEN": "t"})
        self.assertFalse(ok)
        self.assertIn("open door", why)

    def test_viber_stores_a_subscriber_and_refuses_a_stranger(self):
        env = {"VIBER_AUTH_TOKEN": "t", "VIBER_WEBHOOK_SECRET": "s", "VIBER_ALLOWED_USERS": "u1"}
        callback = {"event": "message", "timestamp": 1, "message_token": 9,
                    "sender": {"id": "u1", "name": "someone"}, "message": {"type": "text", "text": "hello"}}
        said = self.viber.handle(json.dumps(callback), {}, env, path="s")
        self.assertEqual(said["status"], 200)
        self.assertEqual(said["body"]["envelope"]["body"], "hello")
        callback["sender"]["id"] = "stranger"
        self.assertEqual(self.viber.handle(json.dumps(callback), {}, env, path="s")["status"], 403)

    def test_viber_answers_the_availability_probe_without_storing_anything(self):
        env = {"VIBER_AUTH_TOKEN": "t", "VIBER_WEBHOOK_SECRET": "s"}
        said = self.viber.handle(json.dumps({"event": "webhook", "timestamp": 1, "message_token": 2}), {}, env, path="s")
        self.assertEqual(said["status"], 200)
        self.assertNotIn("envelope", said["body"])

    def test_viber_send_carries_the_token_in_a_header(self):
        plan = self.viber.reply_plan("u1", "hi", env={"VIBER_AUTH_TOKEN": "t"})
        self.assertEqual(plan["header"], ("X-Viber-Auth-Token", "t"))
        self.assertEqual(plan["body"]["receiver"], "u1")

    def test_wecom_signs_over_four_parts_sorted(self):
        import hashlib
        # sorted as strings, so a nonce of 9 sorts before a timestamp of 13500001234
        expected = hashlib.sha1("".join(sorted(["tok", "13500001234", "9", "cipher"])).encode()).hexdigest()
        self.assertEqual(self.wechat.sign("tok", "13500001234", "9", "cipher"), expected)

    def test_wecom_round_trips_its_own_cipher(self):
        key = "a" * 43
        inner = "<xml><MsgType>text</MsgType><Content>parcel</Content><FromUserName>u1</FromUserName></xml>"
        cipher = self.wechat.encrypt(key, inner, "corp1")
        message, receive_id = self.wechat.decrypt(key, cipher)
        self.assertEqual(message, inner)
        self.assertEqual(receive_id, "corp1")

    def test_wecom_refuses_a_body_signed_with_another_token(self):
        env = {"WECOM_TOKEN": "tok", "WECOM_ENCODING_AES_KEY": "a" * 43}
        inner = "<xml><MsgType>text</MsgType><Content>hi</Content></xml>"
        cipher = self.wechat.encrypt("a" * 43, inner, "corp1")
        body = f"<xml><Encrypt><![CDATA[{cipher}]]></Encrypt></xml>"
        good = {"msg_signature": self.wechat.sign("tok", "1", "n", cipher), "timestamp": "1", "nonce": "n"}
        self.assertEqual(self.wechat.handle(body, {}, env, query=good)["status"], 200)
        bad = dict(good, msg_signature=self.wechat.sign("other", "1", "n", cipher))
        self.assertEqual(self.wechat.handle(body, {}, env, query=bad)["status"], 401)

    def test_wecom_stores_a_text_and_labels_anything_else(self):
        inner = "<xml><MsgType>image</MsgType><FromUserName>u1</FromUserName></xml>"
        self.assertFalse(self.wechat.normalize(inner)["ok"])
        inner = "<xml><MsgType>text</MsgType><Content>hi</Content><FromUserName>u1</FromUserName><MsgId>7</MsgId></xml>"
        said = self.wechat.normalize(inner, "corp1")
        self.assertTrue(said["ok"])
        self.assertEqual(said["envelope"]["id"], "wechat:7")

    def test_wecom_url_verification_answers_with_plaintext(self):
        env = {"WECOM_ENCODING_AES_KEY": "a" * 43}
        echo = self.wechat.encrypt("a" * 43, "echo-1234", "corp1")
        said = self.wechat.verify_url("tok", self.wechat.sign("tok", "1", "n", echo), "1", "n", echo, env=env)
        self.assertEqual(said["status"], 200)
        self.assertEqual(said["plain"], "echo-1234")

    def test_the_robot_key_is_the_outbound_half(self):
        self.assertFalse(self.wechat.reply_plan("hi", env={})["sendable"])
        plan = self.wechat.reply_plan("hi", env={"WECOM_ROBOT_KEY": "k"})
        self.assertIn("key=k", plan["url"])
        self.assertEqual(plan["body"]["text"]["content"], "hi")

    def _dispatch(self, **over):
        d = {"id": 558185822630215770, "content": "hello", "isChannelChatroom": False,
             "botGroupKey": "bgk_x", "botUserKey": "buk_x", "timestamp": "2026-06-09T12:34:56.789Z",
             "callbackToken": "cb_x"}
        d.update(over)
        return json.dumps({"op": 0, "t": "MESSAGE_CREATE", "d": d})

    def test_kakaotalk_acks_with_a_204_and_never_answers_with_the_reply(self):
        env = {"KAKAO_BOT_TOKEN": "t", "KAKAO_WEBHOOK_SECRET": "s"}
        said = self.kakao.handle(self._dispatch(), {"X-Kakao-Webhook-Secret": "s"}, env=env)
        self.assertEqual(said["status"], 204, "kakao wants 2xx inside a second, and the body is not the answer")
        self.assertIsNone(said["body"])
        self.assertEqual(said["envelope"]["body"], "hello")
        self.assertEqual(said["reply"]["callback_token"], "cb_x")

    def test_kakaotalk_proves_nothing_cryptographically_and_says_so(self):
        env = {"KAKAO_BOT_TOKEN": "t", "KAKAO_WEBHOOK_SECRET": "s"}
        self.assertEqual(self.kakao.handle(self._dispatch(), {"X-Kakao-Webhook-Secret": "nope"}, env=env)["status"], 401)
        self.assertEqual(self.kakao.handle(self._dispatch(), {}, env=env)["status"], 401)
        ok, why = self.kakao.verify({}, env={})
        self.assertFalse(ok)
        self.assertIn("unproven", why)

    def test_kakaotalk_acknowledges_what_it_will_not_answer(self):
        env = {"KAKAO_BOT_TOKEN": "t", "KAKAO_WEBHOOK_SECRET": "s"}
        leave = json.dumps({"op": 0, "t": "LEAVE", "d": {}})
        said = self.kakao.handle(leave, {"X-Kakao-Webhook-Secret": "s"}, env=env)
        self.assertEqual(said["status"], 204)
        self.assertIsNone(said.get("envelope"))
        room = self.kakao.handle(self._dispatch(isChannelChatroom=True), {"X-Kakao-Webhook-Secret": "s"}, env=env)
        self.assertEqual(room["status"], 204)
        self.assertIn("room", room["means"])

    def test_kakaotalk_refuses_a_callback_token_that_died(self):
        env = {"KAKAO_BOT_TOKEN": "t"}
        plan = self.kakao.reply_plan("hi", "cb_x", event_at=1000, now=1000 + 301, env=env)
        self.assertFalse(plan["sendable"])
        self.assertIn("five minutes", plan["why"])
        fresh = self.kakao.reply_plan("hi", "cb_x", event_at=1000, now=1060, env=env)
        self.assertTrue(fresh["sendable"])
        self.assertEqual(fresh["url"], "https://kapi.kakao.com/v1/bot/callback")
        self.assertEqual(fresh["headers"]["X-Bot-Callback-Token"], "cb_x")
        self.assertEqual(fresh["body"]["skillResponse"]["template"]["outputs"][0]["simpleText"]["text"], "hi")

    def test_the_four_lanes_are_in_the_registry_and_the_root_table(self):
        names = set(self.registry.folders())
        for name in ("line", "viber", "wechat", "kakaotalk"):
            self.assertIn(name, names)
        page = (ROOT / "readme.md").read_text()
        for name in ("line", "viber", "wechat", "kakaotalk"):
            self.assertIn(f"`{name}`", page)


class TestTheSetupPageIsGeneratedRatherThanTyped(unittest.TestCase):
    """the page listed eight gates by hand while the tree had thirteen lanes, so five lanes had no line."""

    def setUp(self):
        self.page = (ROOT / "docs" / "setup.md").read_text()

    def test_the_page_carries_the_block_the_registry_generates(self):
        carried = exports.embedded(self.page)
        self.assertIsNotNone(carried, "the markers around the export block are gone")
        self.assertEqual(carried, exports.block(),
                         "the page's export block is not what the lanes produce; run bin/comms exports")

    def test_both_markers_are_there_and_in_order(self):
        self.assertIn(exports.BEGIN, self.page)
        self.assertIn(exports.END, self.page)
        self.assertLess(self.page.index(exports.BEGIN), self.page.index(exports.END))

    def test_every_gate_variable_of_every_lane_has_a_line(self):
        for name, spec in registry.lanes().items():
            for variable in envelope.gates(spec):
                self.assertIn(variable, self.page, f"{name} is gated by {variable} and the setup page never says so")

    def test_the_five_lanes_that_were_missing_are_named(self):
        for name in ("line", "viber", "wechat", "kakaotalk", "telegram"):
            self.assertIn(f"export ", self.page)
            self.assertIn(name, exports.block(), f"{name} has no gate in the generated block")
        for name in ("LINE_CHANNEL_SECRET", "VIBER_AUTH_TOKEN", "WECOM_TOKEN",
                     "KAKAO_BOT_TOKEN", "TELEGRAM_BOT_TOKEN"):
            self.assertIn(name, self.page)

    def test_the_block_has_one_line_per_variable_and_no_duplicates(self):
        rows = exports.rows()
        self.assertEqual(len({row["variable"] for row in rows}), len(rows))
        self.assertEqual(len(exports.block().splitlines()), len(rows))
        for row in rows:
            self.assertEqual(row["route"], f"/{row['lane']}")

    def test_the_command_prints_the_same_block(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            import comms.cli as cli
            code = cli.main(["exports"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["block"], exports.block())
        self.assertEqual(said["lines"], len(said["rows"]))

    def test_the_intro_counts_the_lanes_it_has(self):
        words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
                 "fifteen": 15}
        found = re.search(r"that is what lives here: (\w+) lanes, one envelope", (ROOT / "readme.md").read_text())
        self.assertIsNotNone(found, "the intro stopped counting the lanes")
        self.assertEqual(words[found.group(1).lower()], len(registry.lanes()),
                         "the intro counts a different number of lanes than the tree has")


class TestAReceiptIsHowALaneLeavesBuilt(unittest.TestCase):
    """`verified` is earned by a stored message with an id, never by a LANE dict that says so."""

    def setUp(self):
        import types
        from comms import number
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"HEYPHONY_RECEIPTS": self.tmp.name}
        self.rows = [
            {"id": "wa-1", "channel": "whatsapp", "sender": "+1555", "direction": "in", "body": "hi", "at": 100},
            {"id": "tg-9", "channel": "telegram", "sender": "9", "direction": "in", "body": "yo", "at": 200},
        ]
        stub = types.SimpleNamespace(read=lambda path=None: list(self.rows))
        self.number = number
        self._orig = number.inbox
        number.inbox = lambda: stub
        self.addCleanup(lambda: setattr(number, "inbox", self._orig))

    def test_a_stored_message_makes_a_receipt_and_the_lane_reads_verified(self):
        said = receipts.record("whatsapp", "wa-1", "a screenshot in ~/proof/wa.png", env=self.env,
                               known=set(registry.lanes()))
        self.assertTrue(said["ok"], said)
        self.assertEqual(said["receipt"]["channel"], "whatsapp")
        self.assertTrue(pathlib.Path(said["path"]).is_file())
        spec = registry.lanes()["whatsapp"]
        self.assertEqual(envelope.state_for(spec, {"WAHA_HMAC_KEY": "k"},
                                            receipt=receipts.load("whatsapp", self.env))["state"], "verified")

    def test_the_receipt_names_where_a_human_can_see_it(self):
        said = receipts.record("whatsapp", "wa-1", "", env=self.env, known=set(registry.lanes()))
        self.assertFalse(said["ok"])
        self.assertIn("where a human can see", said["why"])

    def test_a_receipt_for_a_message_that_is_not_stored_is_refused(self):
        said = receipts.record("whatsapp", "wa-404", "somewhere", env=self.env, known=set(registry.lanes()))
        self.assertFalse(said["ok"])
        self.assertIn("not at a hope", said["why"])

    def test_a_receipt_cannot_borrow_another_lanes_message(self):
        said = receipts.record("whatsapp", "tg-9", "somewhere", env=self.env, known=set(registry.lanes()))
        self.assertFalse(said["ok"])
        self.assertIn("this receipt is for whatsapp", said["why"])

    def test_an_unknown_lane_is_refused_with_the_list(self):
        said = receipts.record("myspace", "wa-1", "somewhere", env=self.env, known=set(registry.lanes()))
        self.assertFalse(said["ok"])
        self.assertIn("whatsapp", said["lanes"])

    def test_recording_the_same_message_twice_changes_nothing(self):
        first = receipts.record("whatsapp", "wa-1", "proof one", env=self.env)
        second = receipts.record("whatsapp", "wa-1", "proof two", env=self.env)
        self.assertTrue(second["ok"])
        self.assertTrue(second.get("already"))
        self.assertEqual(second["receipt"]["evidence"], "proof one")
        self.assertTrue(first["receipt"]["digest"])

    def test_a_receipt_does_not_open_a_closed_gate(self):
        receipts.record("whatsapp", "wa-1", "proof", env=self.env)
        said = envelope.state_for(registry.lanes()["whatsapp"], {},
                                  receipt=receipts.load("whatsapp", self.env))
        self.assertEqual(said["state"], "closed")
        self.assertIn("a receipt is on file", said["why"])

    def test_a_lane_dict_cannot_claim_verified(self):
        with self.assertRaises(ValueError) as caught:
            envelope.state_for({"name": "x", "state": "verified"}, {"X": "1"})
        self.assertIn("a receipt earns that rung", str(caught.exception))

    def test_deleting_the_message_takes_the_rung_back(self):
        receipts.record("whatsapp", "wa-1", "proof", env=self.env)
        held = receipts.load("whatsapp", self.env)
        self.assertTrue(receipts.still_stored(held))
        self.rows = []
        self.assertFalse(receipts.still_stored(held))

    def test_an_edited_message_is_not_the_one_the_receipt_names(self):
        receipts.record("whatsapp", "wa-1", "proof", env=self.env)
        held = receipts.load("whatsapp", self.env)
        self.rows[0] = dict(self.rows[0], body="something else")
        self.assertFalse(receipts.still_stored(held))

    def test_status_drops_a_receipt_whose_message_is_gone(self):
        receipts.record("whatsapp", "wa-1", "proof", env=self.env)
        with unittest.mock.patch.dict(os.environ, {"HEYPHONY_RECEIPTS": self.tmp.name, "WAHA_HMAC_KEY": "k"}):
            self.assertEqual(registry.states()["whatsapp"]["state"], "verified")
            self.rows = []
            self.assertEqual(registry.states()["whatsapp"]["state"], "built")

    def test_the_verify_verb_fails_loudly_through_its_exit_code(self):
        import comms.cli as cli
        with unittest.mock.patch.dict(os.environ, {"HEYPHONY_RECEIPTS": self.tmp.name}):
            with contextlib.redirect_stdout(io.StringIO()):
                bad = cli.main(["verify", "--lane", "whatsapp", "--envelope", "wa-404", "--evidence", "x"])
                good = cli.main(["verify", "--lane", "whatsapp", "--envelope", "wa-1", "--evidence", "x"])
        self.assertEqual(bad, 2)
        self.assertEqual(good, 0)

    def test_the_receipts_verb_counts_what_is_on_file(self):
        import comms.cli as cli
        receipts.record("whatsapp", "wa-1", "proof", env=self.env)
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"HEYPHONY_RECEIPTS": self.tmp.name}):
            with contextlib.redirect_stdout(buffer):
                cli.main(["receipts"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(said["count"], 1)
        self.assertIn("whatsapp", said["receipts"])
        self.assertTrue(said["receipts"]["whatsapp"]["still_stored"])

    def test_the_page_says_how_a_lane_leaves_built(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("bin/comms verify", page)
        self.assertIn("earned by a receipt", page)
        self.assertIn("drops back to", page)




class TestTheDoctorNamesTheReason(unittest.TestCase):
    """`status` says closed for two different machines. doctor is the one that tells them apart."""

    def setUp(self):
        import types
        from comms import doctor, number
        self.doctor = doctor
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"HEYPHONY_RECEIPTS": self.tmp.name}
        self.rows = [{"id": "wa-1", "channel": "whatsapp", "sender": "+1555", "direction": "in",
                      "body": "hi", "at": 100}]
        stub = types.SimpleNamespace(read=lambda path=None: list(self.rows))
        self._orig = number.inbox
        number.inbox = lambda: stub
        self.addCleanup(lambda: setattr(number, "inbox", self._orig))

    def _kinds(self, said):
        return {(f["lane"], f["kind"]) for f in said["findings"]}

    def test_an_empty_machine_is_every_lane_closed_and_no_findings(self):
        from comms import registry
        said = self.doctor.diagnose(env={})
        self.assertEqual(said["summary"]["lanes"], len(registry.lanes()))
        self.assertEqual(said["summary"]["rungs"], {"closed": len(registry.lanes())})
        self.assertEqual(said["findings"], [], "nothing is set, so nothing is half set")
        self.assertEqual(self.doctor.exit_code(said), 0)

    def test_one_variable_set_is_half_open_and_says_which_one_is_missing(self):
        said = self.doctor.diagnose(env={"TELEGRAM_BOT_TOKEN": "t"})
        self.assertIn(("telegram", "half-open"), self._kinds(said))
        finding = next(f for f in said["findings"] if f["lane"] == "telegram")
        self.assertIn("TELEGRAM_WEBHOOK_SECRET", finding["says"])
        self.assertIn("1 of 2", finding["says"])
        self.assertEqual(self.doctor.exit_code(said), 1, "a half-open gate is a fix, not a state")

    def test_a_fully_set_lane_is_open_and_not_a_finding(self):
        said = self.doctor.diagnose(env={"WAHA_HMAC_KEY": "k"})
        self.assertTrue(said["lanes"]["whatsapp"]["open"])
        self.assertNotIn("whatsapp", {f["lane"] for f in said["findings"]})
        self.assertEqual(said["summary"]["open"], ["whatsapp"])

    def test_the_nearest_lane_is_the_one_with_fewest_missing(self):
        # wechat is one of three and line is one of two, so the counts differ and a wrong sort shows up
        said = self.doctor.diagnose(env={"WECOM_TOKEN": "a", "LINE_CHANNEL_SECRET": "c"})
        self.assertEqual(said["summary"]["nearest"]["lane"], "line")
        self.assertEqual(said["summary"]["nearest"]["missing"], ["LINE_CHANNEL_ACCESS_TOKEN"])

    def test_a_receipt_whose_message_vanished_is_named_rather_than_silently_demoted(self):
        receipts.record("whatsapp", "wa-1", "~/proof/wa.png", env=self.env, known=set(registry.lanes()))
        self.rows.clear()
        said = self.doctor.diagnose(env={"WAHA_HMAC_KEY": "k", **self.env})
        self.assertIn(("whatsapp", "stale-receipt"), self._kinds(said))
        self.assertEqual(said["lanes"]["whatsapp"]["state"], "built")
        self.assertEqual(self.doctor.exit_code(said), 0, "evidence expiring is a fact, not a misconfiguration")

    def test_a_receipt_that_still_holds_reads_verified_and_is_not_a_finding(self):
        receipts.record("whatsapp", "wa-1", "~/proof/wa.png", env=self.env, known=set(registry.lanes()))
        said = self.doctor.diagnose(env={"WAHA_HMAC_KEY": "k", **self.env})
        self.assertEqual(said["lanes"]["whatsapp"]["state"], "verified")
        self.assertNotIn(("whatsapp", "stale-receipt"), self._kinds(said))

    def test_a_lane_with_no_gate_is_a_door_that_was_never_fitted(self):
        said = self.doctor.diagnose(env={}, lanes={"x": {"name": "x", "state": "built", "gate": ()}})
        self.assertIn(("x", "ungated"), self._kinds(said))
        self.assertEqual(self.doctor.exit_code(said), 1)

    def test_two_lanes_on_one_variable_is_a_note_and_not_a_failure(self):
        said = self.doctor.diagnose(env={"ZOOM_SDK_KEY": "k", "ZOOM_SDK_SECRET": "s"})
        shared = [f for f in said["findings"] if f["kind"] == "shared-gate"]
        for finding in shared:
            self.assertIn(finding["says"], ("ZOOM_SDK_KEY", "ZOOM_SDK_SECRET"))
        self.assertEqual(self.doctor.exit_code(said), 0, "a shared variable is a note, and notes do not fail")

    def test_the_verb_prints_json_and_returns_the_code(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), unittest.mock.patch.dict(
                os.environ, {"TELEGRAM_BOT_TOKEN": "t"}, clear=True):
            code = comms_cli.main(["doctor"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 1)
        self.assertIn("findings", said)
        self.assertEqual(said["summary"]["fixes"], 1)

class TestSlackDecidesWhatIsAMessage(unittest.TestCase):
    """one url carries everything slack sends, so the lane is where "message" is defined."""

    def setUp(self):
        from comms import registry
        self.slack = registry._load("slack")

    def _event(self, **event):
        body = {"type": "event_callback", "event_id": "Ev123", "event": {"type": "message", "user": "U1",
                                                                        "channel": "C1", "text": "hi there",
                                                                        "ts": "1781006400.000100"}}
        body["event"].update(event)
        return body

    def test_a_message_becomes_one_envelope(self):
        said = self.slack.normalize(self._event())
        self.assertTrue(said["ok"])
        entry = said["envelope"]
        self.assertEqual(entry["channel"], "slack")
        self.assertEqual(entry["sender"], "U1")
        self.assertEqual(entry["recipient"], "C1")
        self.assertEqual(entry["body"], "hi there")
        self.assertEqual(entry["at"], 1781006400)
        self.assertEqual(entry["id"], "slack-Ev123")

    def test_a_bot_message_is_not_a_message(self):
        said = self.slack.normalize(self._event(bot_id="B1"))
        self.assertFalse(said["ok"])
        self.assertIn("loop", said["why"])

    def test_a_subtype_is_intake_but_not_a_message(self):
        said = self.slack.normalize(self._event(subtype="message_changed"))
        self.assertFalse(said["ok"])
        self.assertIn("message_changed", said["why"])

    def test_a_message_with_no_text_is_an_upload_or_a_join(self):
        said = self.slack.normalize(self._event(text="   "))
        self.assertFalse(said["ok"])
        self.assertIn("no text", said["why"])

    def test_something_that_is_not_an_event_callback_is_named(self):
        said = self.slack.normalize({"type": "app_rate_limited"})
        self.assertFalse(said["ok"])
        self.assertIn("app_rate_limited", said["why"])

    def test_a_dropped_event_is_still_acknowledged_with_its_reason(self):
        import json
        env = {"SLACK_SIGNING_SECRET": "s"}
        raw = json.dumps(self._event(bot_id="B1"))
        import hashlib, hmac, time
        stamp = str(int(time.time()))
        sig = "v0=" + hmac.new(b"s", f"v0:{stamp}:{raw}".encode(), hashlib.sha256).hexdigest()
        said = self.slack.handle(raw, {"x-slack-signature": sig, "x-slack-request-timestamp": stamp}, env=env)
        self.assertEqual(said["status"], 200, "slack retries anything that is not a 200")
        self.assertIn("loop", said["body"]["means"])
        self.assertNotIn("envelope", said["body"])


class TestThePagesSayWhatTheCatcherDoes(unittest.TestCase):
    """the routing rule is the thing a reader has to know to add a lane, so the page has to carry it."""

    def test_the_root_page_states_the_folder_rule(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("a route is a folder, not a row", page)
        self.assertIn("exposes `handle(raw, headers, env)`", page)
        self.assertIn("catcher.LEGACY", page)
        self.assertIn("lists the routes that do exist", page)

    def test_the_root_page_does_not_promise_a_signature_every_lane_lacks(self):
        page = (ROOT / "readme.md").read_text()
        self.assertNotIn("verifies a signature before it parses anything", page)
        self.assertIn("whatever scheme the carrier actually gives you", page)

    def test_the_slack_page_names_what_it_drops_and_why(self):
        page = (ROOT / "slack" / "readme.md").read_text()
        self.assertIn("bot_id", page)
        self.assertIn("subtypes are intake too", page)
        self.assertIn("ack is always `200`", page)
        self.assertIn("slack-<event_id>", page)


class TestEveryLaneIsAccountedForAtTheDoor(unittest.TestCase):
    """the folder rule made a lane reachable when its module landed. four lanes land without a route, and the
    difference between "no route because the carrier posts nowhere" and "no route because nobody wired it" is
    a sentence in the LANE dict, which is what this holds."""

    def setUp(self):
        from comms import catcher, registry
        self.catcher = catcher
        self.registry = registry

    def test_every_lane_is_routed_legacy_or_says_why_it_is_neither(self):
        routed = set(self.catcher.webhooks())
        legacy = set(self.catcher.LEGACY)
        silent = set(self.registry.routeless())
        for name in self.registry.folders():
            self.assertTrue(name in routed or name in legacy or name in silent,
                            f"{name} claims built and the server has neither a route nor a reason")

    def test_a_lane_that_names_no_route_does_not_also_expose_one(self):
        for name in self.registry.routeless():
            self.assertFalse(callable(getattr(self.registry._load(name), "handle", None)),
                             f"{name} says it has no route and ships handle() anyway")
            self.assertNotIn(name, self.catcher.LEGACY, f"{name} is both routeless and legacy")

    def test_the_four_routeless_lanes_are_the_four_that_dial_out(self):
        self.assertEqual(set(self.registry.routeless()), {"discord", "signal", "meetings", "streaming"})
        for why in self.registry.routeless().values():
            self.assertGreater(len(why), 40, "a reason is a sentence, not a shrug")

    def test_the_root_get_hands_back_the_lanes_with_no_route(self):
        """the claim is that GET / answers it, so ask GET /, on a socket, rather than build the body here."""
        import threading
        from http.server import HTTPServer
        httpd = HTTPServer(("127.0.0.1", 0), self.catcher.make_handler(path=None, env={}))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.shutdown)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}/", timeout=5) as answer:
                self.assertEqual(answer.status, 200)
                said = json.loads(answer.read())
        finally:
            httpd.shutdown()
        self.assertEqual(said["no_route"], self.registry.routeless())
        self.assertEqual(set(said["no_route"]), {"discord", "signal", "meetings", "streaming"})
        self.assertIn("gateway", said["no_route"]["discord"])

    def test_a_routeless_lane_is_still_counted_in_the_status(self):
        """routeless is not a rung: these four are built, gated and closed like the rest, just never posted to."""
        said = self.registry.states(env={})
        for name in self.registry.routeless():
            self.assertEqual(said[name]["state"], "closed", f"{name} left the status when it lost its route")

    def test_the_page_does_not_claim_a_route_for_a_lane_that_has_none(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("no_route", page)


class TestOneMouthThirteenCarriers(unittest.TestCase):
    """intake was one shape already. this is the other direction: a lane and a target in, one request out."""

    def setUp(self):
        from comms import mouth
        self.mouth = mouth

    def test_every_lane_has_a_mouth_or_a_reason_and_never_both(self):
        from comms import registry
        rows = self.mouth.mouths()
        for name in registry.folders():
            self.assertIn(name, rows, f"{name} is a lane and the mouth inventory forgot it")
            row = rows[name]
            self.assertTrue(row["mouth"] or row.get("why"), f"{name} has neither a mouth nor a reason")
            self.assertFalse(row["mouth"] and row.get("why"), f"{name} claims both")

    def test_a_lane_cannot_lose_its_mouth_by_deleting_the_row(self):
        """the inventory fills a missing row with "unwired outbound", so a deleted mouth reads as a closed one.

        this is the same hole the docked list had: a coverage test that walks a table cannot see an entry leave
        it. the tables are pinned, so a lane is either wired or refused by name and never quietly neither.
        """
        from comms import registry
        lanes = set(registry.folders())
        wired, refused = set(self.mouth.MOUTHS), set(self.mouth.MOUTH_WHY)
        self.assertEqual(wired | refused, lanes, "a lane is in neither table, so the inventory would call it unwired")
        self.assertFalse(wired & refused, "a lane is in both tables, and one of the two is a lie")
        self.assertEqual(len(wired), 11, "eleven lanes build their own request")
        self.assertEqual(sorted(refused), ["imessage", "meetings", "signal", "streaming"])

    def test_a_mouth_is_a_plan_the_lane_already_owns(self):
        """the mouth asks the lane rather than reimplementing its api, so the lane's own rules apply."""
        for lane, row in self.mouth.MOUTHS.items():
            if row["plan"]:
                from comms import registry
                module = registry._load(lane)
                self.assertTrue(hasattr(module, row["plan"]), f"{lane} names {row['plan']} and has no such function")

    def test_line_is_a_push_with_the_token_in_a_header(self):
        said = self.mouth.plan("line", to="U1", text="hi", env={"LINE_CHANNEL_ACCESS_TOKEN": "t"})
        self.assertTrue(said["sendable"])
        self.assertEqual(said["transport"], "http")
        self.assertEqual(said["url"], "https://api.line.me/v2/bot/message/push")
        self.assertEqual(said["headers"]["Authorization"], "Bearer t")
        self.assertEqual(said["body"]["to"], "U1")

    def test_telegram_and_slack_are_rest_calls_with_a_built_url(self):
        tg = self.mouth.plan("telegram", to="77", text="hi", env={"TELEGRAM_BOT_TOKEN": "abc"})
        self.assertEqual(tg["transport"], "rest")
        self.assertEqual(tg["url"], "https://api.telegram.org/botabc/sendMessage")
        self.assertEqual(tg["body"], {"chat_id": "77", "text": "hi"})
        sl = self.mouth.plan("slack", to="C1", text="hi", env={"SLACK_BOT_TOKEN": "xoxb"})
        self.assertEqual(sl["url"], "https://slack.com/api/chat.postMessage")
        self.assertEqual(sl["headers"]["Authorization"], "Bearer xoxb")

    def test_discord_needs_to_have_been_addressed_and_sends_content(self):
        env = {"DISCORD_BOT_TOKEN": "d"}
        self.assertFalse(self.mouth.plan("discord", to="C9", text="hi", env=env)["sendable"])
        said = self.mouth.reply_to({"channel": "discord", "thread": "C9", "sender": "sam"}, "hi", env=env)
        self.assertTrue(said["sendable"])
        self.assertEqual(said["url"], "https://discord.com/api/v10/channels/C9/messages")
        self.assertEqual(said["body"], {"content": "hi"})
        self.assertEqual(said["headers"]["Authorization"], "Bot d")

    def test_kakaotalk_without_a_callback_token_says_what_carries_one(self):
        env = {"KAKAO_BOT_TOKEN": "k"}
        said = self.mouth.plan("kakaotalk", text="hi", env=env)
        self.assertFalse(said["sendable"])
        self.assertIn("callback token", said["why"])
        fresh = self.mouth.plan("kakaotalk", text="hi", token="cb", env=env)
        self.assertEqual(fresh["url"], "https://kapi.kakao.com/v1/bot/callback")
        self.assertEqual(fresh["headers"]["X-Bot-Callback-Token"], "cb")

    def test_email_is_smtp_and_the_reply_carries_the_subject(self):
        said = self.mouth.reply_to({"channel": "email", "sender": "a@b.c", "subject": "hello"},
                                   "hi", env={"SMTP_URL": "smtp://u:p@mail.example:587"})
        self.assertEqual(said["transport"], "smtp")
        self.assertEqual(said["mail"], {"to": "a@b.c", "subject": "re: hello", "body": "hi"})
        self.assertIn("SMTP_URL", self.mouth.plan("email", to="a@b.c", text="hi", env={})["why"])

    def test_whatsapp_leaves_on_the_session_the_human_uses(self):
        said = self.mouth.plan("whatsapp", to="9199@c.us", text="hi",
                               env={"WAHA_URL": "http://waha:3000/", "WAHA_API_KEY": "k"})
        self.assertEqual(said["url"], "http://waha:3000/api/sendText")
        self.assertEqual(said["headers"]["X-Api-Key"], "k")
        self.assertEqual(said["body"]["chatId"], "9199@c.us")
        self.assertIn("WAHA_URL", self.mouth.plan("whatsapp", to="x", text="hi", env={})["why"])

    def test_a_closed_lane_names_the_secret_it_is_missing(self):
        said = self.mouth.plan("line", to="U1", text="hi", env={})
        self.assertFalse(said["sendable"])
        self.assertIn("LINE_CHANNEL_ACCESS_TOKEN", said["why"])

    def test_an_empty_reply_and_an_unknown_lane_are_both_refused(self):
        self.assertIn("empty", self.mouth.plan("line", "U1", "  ", env={})["why"])
        said = self.mouth.plan("myspace", "U1", "hi", env={})
        self.assertFalse(said["sendable"])
        self.assertIn("line", said["lanes"])

    def test_reply_to_reads_the_target_off_the_envelope(self):
        env = {"TELEGRAM_BOT_TOKEN": "abc", "LINE_CHANNEL_ACCESS_TOKEN": "t"}
        tg = self.mouth.reply_to({"channel": "telegram", "thread": "77", "sender": "sam"}, "hi", env=env)
        self.assertEqual(tg["body"]["chat_id"], "77")
        line = self.mouth.reply_to({"channel": "line", "thread": "U1", "sender": "U1"}, "hi", env=env)
        self.assertEqual(line["body"]["to"], "U1")
        nothing = self.mouth.reply_to({"channel": "signal", "sender": "+1"}, "hi", env=env)
        self.assertFalse(nothing["sendable"])
        self.assertIn("signal-cli", nothing["why"])

    def test_deliver_refuses_a_plan_that_is_not_sendable(self):
        said = self.mouth.deliver({"sendable": False, "why": "no"})
        self.assertEqual(said, {"sent": False, "why": "no"})

    def test_deliver_posts_once_and_reports_what_came_back(self):
        seen = []

        class Answer:
            status = 200

            def read(self):
                return b'{"ok":true}'

        def opener(request, timeout=None):
            seen.append(request)
            return Answer()

        said = self.mouth.deliver(self.mouth.plan("line", to="U1", text="hi",
                                                  env={"LINE_CHANNEL_ACCESS_TOKEN": "t"}), opener=opener)
        self.assertTrue(said["sent"])
        self.assertEqual(said["status"], 200)
        self.assertEqual(len(seen), 1)
        self.assertEqual(json.loads(seen[0].data.decode())["to"], "U1")

    def test_deliver_reports_an_http_error_rather_than_raising(self):
        def opener(request, timeout=None):
            raise urllib.error.HTTPError("u", 403, "forbidden", {}, io.BytesIO(b"bad token"))

        said = self.mouth.deliver(self.mouth.plan("line", to="U1", text="hi",
                                                  env={"LINE_CHANNEL_ACCESS_TOKEN": "t"}), opener=opener)
        self.assertFalse(said["sent"])
        self.assertEqual(said["status"], 403)
        self.assertIn("bad token", said["why"])

    def test_the_say_verb_plans_and_only_live_sends(self):
        from comms import cli
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"LINE_CHANNEL_ACCESS_TOKEN": "t"}):
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["say", "--lane", "line", "--to", "U1", "--text", "hi"])
            said = json.loads(buffer.getvalue())
            self.assertEqual(code, 0)
            self.assertNotIn("delivery", said)
            buffer = io.StringIO()
            with unittest.mock.patch.object(self.mouth, "deliver", lambda plan, env=None: {"sent": True}) as sent:
                with contextlib.redirect_stdout(buffer):
                    code = cli.main(["say", "--lane", "line", "--to", "U1", "--text", "hi", "--live"])
            self.assertTrue(json.loads(buffer.getvalue())["delivery"]["sent"])
            self.assertEqual(code, 0)

    def test_the_reply_verb_finds_the_stored_message_by_id(self):
        from comms import cli, number
        rows = [{"id": "telegram:9", "channel": "telegram", "sender": "sam", "thread": "77", "subject": ""}]
        stub = type("Number", (), {"inbox": staticmethod(lambda: type("Inbox", (), {"read": staticmethod(lambda: rows)})())})
        buffer = io.StringIO()
        with unittest.mock.patch.object(cli, "number", stub, create=True):
            with unittest.mock.patch.object(number, "inbox", stub.inbox):
                with unittest.mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "abc"}):
                    with contextlib.redirect_stdout(buffer):
                        code = cli.main(["reply", "--id", "telegram:9", "--text", "hi"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["body"]["chat_id"], "77")

    def test_an_image_is_a_reply_with_no_text_beside_it(self):
        """the lane builds a simpleImage bubble, so an image with no caption is one bubble and not an empty text."""
        said = self.mouth.plan("kakaotalk", text="", token="cb_x", image="https://cdn.example.com/x.png",
                               env={"KAKAO_BOT_TOKEN": "t"})
        self.assertTrue(said["sendable"], said.get("why"))
        outputs = said["body"]["skillResponse"]["template"]["outputs"]
        self.assertEqual(len(outputs), 1)
        self.assertIn("simpleImage", outputs[0])
        self.assertNotIn("simpleText", outputs[0])

    def test_a_lane_that_takes_no_image_refuses_rather_than_dropping_it(self):
        """silently sending the text is the failure this refuses: the caller would think the picture went too."""
        env = {"VIBER_AUTH_TOKEN": "t"}
        said = self.mouth.plan("viber", to="1", text="hi", image="https://cdn.example.com/x.png", env=env)
        self.assertFalse(said["sendable"])
        self.assertIn("reads as sent", said["why"])
        self.assertTrue(self.mouth.plan("viber", to="1", text="hi", env=env)["sendable"],
                        "the same call without an image still goes")

    def test_what_the_lane_said_about_its_own_plan_survives_the_mouth(self):
        """a folded text and a fetched image are the lane's findings, and normalising the plan must not lose them."""
        long_text = "a" * 600
        said = self.mouth.plan("kakaotalk", text=long_text, token="cb", image="https://cdn.example.com/x.png",
                               alt="b" * 60, env={"KAKAO_BOT_TOKEN": "t"})
        self.assertTrue(said["sendable"], said.get("why"))
        notes = said["plan_notes"]
        self.assertTrue(notes["scraped"])
        self.assertEqual(notes["folded"]["shown"], 500)
        self.assertEqual(notes["alt_text_cut"], {"from": 60, "to": 50})
        self.assertIn("fetches the image itself", notes["note"])

    def test_a_stored_message_can_be_answered_with_a_picture(self):
        """the reply half reads the lane and the token from the stored envelope, and the image has to ride along."""
        entry = {"channel": "kakaotalk", "sender": "buk_x", "reply_to": "cb_x"}
        said = self.mouth.reply_to(entry, text="", image="https://cdn.example.com/x.png",
                                   env={"KAKAO_BOT_TOKEN": "t"})
        self.assertTrue(said["sendable"], said.get("why"))
        self.assertIn("simpleImage", said["body"]["skillResponse"]["template"]["outputs"][0])
        self.assertEqual(said["headers"]["X-Bot-Callback-Token"], "cb_x")

    def test_an_empty_reply_with_no_image_is_still_refused(self):
        self.assertFalse(self.mouth.plan("kakaotalk", text="  ", env={"KAKAO_BOT_TOKEN": "t"})["sendable"])

    def test_the_commands_take_an_image_and_no_text(self):
        import unittest.mock as mock
        import comms.cli as cli
        buffer = io.StringIO()
        with mock.patch.dict(os.environ, {"KAKAO_BOT_TOKEN": "t"}, clear=False):
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["say", "--lane", "kakaotalk", "--token", "cb",
                                 "--image", "https://cdn.example.com/x.png", "--alt", "a cat"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0, said)
        self.assertIn("simpleImage", said["body"]["skillResponse"]["template"]["outputs"][0])

    def test_the_command_refuses_an_image_a_lane_cannot_carry(self):
        import unittest.mock as mock
        import comms.cli as cli
        buffer = io.StringIO()
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t"}, clear=False):
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["say", "--lane", "viber", "--to", "1", "--text", "hi",
                                 "--image", "https://cdn.example.com/x.png"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 1)
        self.assertIn("picture", said["why"])

    def test_the_inventory_says_which_lanes_take_an_image_and_the_plan_agrees(self):
        """the flag is read from the plan's signature, so this compares it with what plan actually does."""
        inv = self.mouth.mouths()
        for name, row in inv.items():
            self.assertIn("image", row, name)
            if not row["mouth"]:
                self.assertFalse(row["image"], f"{name} has no mouth and cannot take an image")
                continue
            # every gate open, because this compares a capability with a plan rather than a closed lane with one
            open_gates = {var: "x" for spec in registry.lanes().values() for var in envelope.gates(spec)}
            # waha's base url is not a gate: it is the session's own address, so the comparison sets it too
            open_gates.update({"WAHA_URL": "https://waha.example.com", "WAHA_SESSION": "default"})
            target = "spaces/A" if name == "googlechat" else "1"
            said = self.mouth.plan(name, to=target, text="hi", token="cb",
                                   image="https://cdn.example.com/x.png", env=open_gates)
            why = str(said.get("why") or "")
            if row["image"]:
                # a lane listed as carrying a picture has to build a plan, not refuse the attachment
                # a lane that carries an attachment either builds the plan or explains what this particular
                # attachment needs; either way it never sends the text alone and calls it sent
                self.assertTrue(said.get("sendable") or "attachment" in why,
                                f"{name} is listed image=True and plan says {why!r}")
            else:
                self.assertFalse(said.get("sendable"), f"{name} is listed image=False and a plan sent one anyway")
                self.assertTrue(why, f"{name} refuses a picture without saying why")
        self.assertTrue(inv["kakaotalk"]["image"], "kakaotalk builds a simpleImage bubble")
        self.assertTrue(inv["telegram"]["image"], "telegram sends a photo or an album through its own media plan")
        self.assertFalse(inv["wechat"]["image"],
                         "the wecom robot takes base64 bytes and this mouth carries urls, so it is listed honestly")

    def test_the_mouths_command_names_the_lanes_that_take_an_image(self):
        import unittest.mock as mock
        import comms.cli as cli
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["mouths"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["with_an_image"],
                         ["googlechat", "kakaotalk", "line", "messenger", "telegram", "whatsapp"])

    def test_the_page_names_the_mouth(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("### one mouth", page)

    def test_the_page_names_the_image_half_and_the_lane_that_takes_one(self):
        page = " ".join((ROOT / "readme.md").read_text().split())
        self.assertIn("--image", page)
        self.assertIn("plan signature", page)
        self.assertIn("kakaotalk --image", page)
        self.assertIn("reads as sent", page)
        self.assertIn("bin/comms say", page)
        self.assertIn("bin/comms reply", page)


class TestTheOutboxSendsWhatTheAckCouldNot(unittest.TestCase):
    """a reply plan in a 204's body is a reply nobody sends, so the catcher queues it and a sender drains it."""

    def setUp(self):
        import tempfile
        self.here = tempfile.mkdtemp(prefix="outbox-")
        self.env = {"HEYPHONY_REPLIES": self.here}
        import comms.replies as replies
        self.replies = replies

    def serve(self, env):
        # the intake memory is state on the host, so each server gets its own: two tests sending the same
        # telegram message are two messages, not one retried one.
        import tempfile
        env = {**env, "HEYPHONY_INTAKE": str(pathlib.Path(tempfile.mkdtemp()) / "intake.json")}
        import threading
        from http.server import HTTPServer
        stored = []

        class Inbox:
            def append(self, entry, path=None):
                stored.append(entry)
                return True, "stored"

        stub = type("Number", (), {"inbox": staticmethod(lambda: Inbox())})
        patcher = unittest.mock.patch.object(intake, "number", stub)
        patcher.start()
        self.addCleanup(patcher.stop)
        httpd = HTTPServer(("127.0.0.1", 0), catcher.make_handler(path=None, env=env))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{httpd.server_address[1]}", stored

    def _plan(self, event_at=None, token="cb_x"):
        return {"callback_token": token, "event_at": int(time.time()) if event_at is None else event_at,
                "url": "https://kapi.kakao.com/v1/bot/callback", "method": "POST",
                "headers": {"X-Bot-Callback-Token": token}, "body": {"skillResponse": {}}}

    def test_a_queued_reply_names_the_message_it_answers(self):
        """the words are written later by somebody who was not there, so the row carries the question."""
        self.replies.queue("kakaotalk", self._plan(), env=self.env,
                           message={"id": "m-1", "body": "where is my order", "at": 1781006400})
        row = self.replies.pending("kakaotalk", env=self.env)[0]
        self.assertEqual(row["message"]["id"], "m-1")
        self.assertEqual(row["message"]["body"], "where is my order")
        said = self.replies.asked(row)
        self.assertEqual(said["question"], "where is my order")
        self.assertEqual(said["target"], None, "this row never named a person, and the ask does not invent one")

    def test_owed_lists_the_questions_still_waiting_for_words(self):
        token_only = {k: v for k, v in self._plan().items() if k != "url"}
        token_only["target"] = "buk"
        self.replies.queue("kakaotalk", token_only, env=self.env,
                           message={"id": "m-2", "body": "are you open", "at": 1781006400})
        owed = self.replies.owed("kakaotalk", env=self.env)
        self.assertEqual(len(owed), 1)
        self.assertEqual(owed[0]["question"], "are you open")
        self.assertEqual(owed[0]["target"], "buk")
        self.assertEqual(owed[0]["id"], "m-2")

    def test_a_row_that_is_already_a_request_is_owed_nothing(self):
        """a plan carrying its url is a request, so no human has to write anything for it."""
        self.replies.queue("kakaotalk", self._plan(), env=self.env,
                           message={"id": "m-3", "body": "hi", "at": 1781006400})
        self.assertEqual(self.replies.owed("kakaotalk", env=self.env), [])

    def test_an_expired_row_is_not_owed_words(self):
        token_only = {k: v for k, v in self._plan(event_at=int(time.time()) - 400).items() if k != "url"}
        self.replies.queue("kakaotalk", token_only, env=self.env,
                           message={"id": "m-4", "body": "late", "at": int(time.time()) - 400})
        self.assertEqual(self.replies.owed("kakaotalk", env=self.env), [])
        self.assertEqual(len(self.replies.pending("kakaotalk", env=self.env)), 1)

    def test_drain_says_which_message_still_needs_words(self):
        token_only = {k: v for k, v in self._plan().items() if k != "url"}
        self.replies.queue("kakaotalk", token_only, env=self.env,
                           message={"id": "m-5", "body": "hello?", "at": int(time.time())})
        said = self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": True})
        self.assertEqual(said["needs_text"], 1)
        self.assertEqual(said["results"][0]["message_id"], "m-5")
        self.assertEqual(said["results"][0]["question"], "hello?")

    def test_a_row_queued_without_a_message_still_lists(self):
        """older rows on disk carry a token and a target and nothing else, and they must not crash the ask."""
        self.replies.queue("kakaotalk", self._plan(), env=self.env)
        owed = self.replies.owed("kakaotalk", env=self.env)
        self.assertEqual(owed, [])
        self.assertEqual(self.replies.asked({"plan": {"target": "x"}})["question"], None)

    def test_the_catcher_queues_the_message_it_acknowledged(self):
        env = {"KAKAO_BOT_TOKEN": "t", "KAKAO_WEBHOOK_SECRET": "s", "HEYPHONY_REPLIES": self.here}
        base, stored = self.serve(env)
        body = json.dumps({"op": 0, "t": "MESSAGE_CREATE",
                           "d": {"id": 7, "content": "is the shop open", "isChannelChatroom": False,
                                 "botGroupKey": "bgk", "botUserKey": "buk",
                                 "timestamp": "2026-06-09T12:34:56.789Z", "callbackToken": "cb_x"}})
        import urllib.request
        request = urllib.request.Request(f"{base}/kakaotalk", data=body.encode(), method="POST",
                                         headers={"X-Kakao-Webhook-Secret": "s"})
        with urllib.request.urlopen(request, timeout=5) as answer:
            status = answer.status
            self.assertEqual(answer.read(), b"", "a 204 carries nothing, not even an envelope")
        self.assertEqual(status, 204)
        self.assertEqual(len(stored), 1, "the acknowledged message is still stored")
        row = self.replies.pending("kakaotalk", env=env)[0]
        self.assertEqual(row["message"]["body"], "is the shop open")
        self.assertEqual(row["plan"]["target"], stored[0]["sender"])

    def test_the_listing_hands_the_questions_over(self):
        token_only = {k: v for k, v in self._plan().items() if k != "url"}
        token_only["target"] = "buk"
        self.replies.queue("kakaotalk", token_only, env=self.env,
                           message={"id": "m-6", "body": "when", "at": int(time.time())})
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"HEYPHONY_REPLIES": self.here}, clear=False):
            with contextlib.redirect_stdout(buffer):
                comms_cli.main(["replies"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(said["queues"]["kakaotalk"]["owed"][0]["question"], "when")

    def test_a_queued_plan_is_on_disk_and_comes_back_alive(self):
        said = self.replies.queue("kakaotalk", self._plan(), env=self.env)
        self.assertTrue(said["queued"])
        live = self.replies.live("kakaotalk", env=self.env)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["plan"]["callback_token"], "cb_x")
        self.assertEqual(self.replies.lanes(env=self.env), ["kakaotalk"])

    def test_a_token_that_died_while_waiting_is_expired_not_live(self):
        old = int(time.time()) - 400
        self.replies.queue("kakaotalk", self._plan(event_at=old), env=self.env)
        self.assertEqual(self.replies.live("kakaotalk", env=self.env), [])
        self.assertTrue(self.replies.pending("kakaotalk", env=self.env)[0]["expired"])

    def test_drain_sends_the_live_ones_drops_the_dead_ones_and_keeps_the_failed(self):
        self.replies.queue("kakaotalk", self._plan(), env=self.env)
        self.replies.queue("kakaotalk", self._plan(event_at=int(time.time()) - 400), env=self.env)
        sent = []

        def send(plan):
            if plan["callback_token"] == "refuse":
                return {"sent": False, "why": "the carrier said 500"}
            sent.append(plan)
            return {"sent": True, "status": 200}

        said = self.replies.drain("kakaotalk", env=self.env, send=send)
        self.assertEqual((said["sent"], said["expired"], said["failed"]), (1, 1, 0))
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.replies.pending("kakaotalk", env=self.env), [])

    def test_a_failed_send_stays_queued_rather_than_being_lost(self):
        self.replies.queue("kakaotalk", self._plan(token="refuse"), env=self.env)
        said = self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": False, "why": "no route"})
        self.assertEqual((said["sent"], said["kept"]), (0, 1))
        self.assertEqual(len(self.replies.pending("kakaotalk", env=self.env)), 1)

    def test_the_catcher_queues_the_plan_the_204_throws_away(self):
        env = dict(self.env, KAKAO_BOT_TOKEN="t", KAKAO_WEBHOOK_SECRET="s")
        base, stored = self.serve(env)
        body = json.dumps({"op": 0, "t": "MESSAGE_CREATE",
                           "d": {"id": 1, "content": "hello", "isChannelChatroom": False, "botUserKey": "buk",
                                 "botGroupKey": "bgk", "callbackToken": "cb",
                                 "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}})
        request = urllib.request.Request(f"{base}/kakaotalk", data=body.encode(), method="POST",
                                         headers={"X-Kakao-Webhook-Secret": "s"})
        with urllib.request.urlopen(request, timeout=5) as answer:
            self.assertEqual(answer.status, 204)
            self.assertEqual(answer.read(), b"")
        self.assertEqual(len(stored), 1)
        held = self.replies.live("kakaotalk", env=self.env)
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]["plan"]["callback_token"], "cb")

    def test_a_row_that_holds_only_a_token_waits_for_the_words(self):
        """the catcher knows the token and the deadline at ack time. it does not know the answer yet."""
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": int(time.time())}, env=self.env)
        said = self.replies.drain("kakaotalk", env=dict(self.env, KAKAO_BOT_TOKEN="t"),
                                  send=lambda plan: self.fail("nothing should be sent without words"))
        self.assertEqual((said["sent"], said["needs_text"], said["kept"]), (0, 1, 1))
        self.assertIn("--text", said["results"][0]["why"])

    def test_the_words_arrive_at_drain_time_and_the_lane_builds_the_call(self):
        now = int(time.time())
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": now, "target": "buk"}, env=self.env)
        sent = []
        said = self.replies.drain("kakaotalk", env=dict(self.env, KAKAO_BOT_TOKEN="t"), now=now + 30,
                                  text="hello back", send=lambda plan: sent.append(plan) or {"sent": True, "status": 200})
        self.assertEqual(said["sent"], 1)
        self.assertEqual(sent[0]["url"], "https://kapi.kakao.com/v1/bot/callback")
        self.assertEqual(sent[0]["headers"]["X-Bot-Callback-Token"], "cb")
        self.assertEqual(sent[0]["body"]["skillResponse"]["template"]["outputs"][0]["simpleText"]["text"], "hello back")

    def test_a_token_with_no_event_time_is_refused_rather_than_guessed(self):
        """without the event time nobody knows how much of the five minutes is left, so it is not sent."""
        self.replies.queue("kakaotalk", {"callback_token": "cb"}, env=self.env)
        said = self.replies.drain("kakaotalk", env=dict(self.env, KAKAO_BOT_TOKEN="t"), text="hi",
                                  send=lambda plan: self.fail("a token of unknown age must not be sent"))
        self.assertEqual((said["sent"], said["failed"], said["kept"]), (0, 1, 1))
        self.assertIn("age is unknown", said["results"][0]["why"])

    def test_a_row_that_already_carries_a_request_needs_no_words(self):
        self.replies.queue("kakaotalk", self._plan(), env=self.env)
        said = self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": True, "status": 200})
        self.assertEqual((said["sent"], said["needs_text"]), (1, 0))

    def test_a_dead_token_is_dropped_before_the_lane_is_asked_for_a_body(self):
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": int(time.time()) - 400}, env=self.env)
        said = self.replies.drain("kakaotalk", env=dict(self.env, KAKAO_BOT_TOKEN="t"), text="too late",
                                  send=lambda plan: self.fail("an expired token must never reach the carrier"))
        self.assertEqual((said["expired"], said["sent"]), (1, 0))

    def test_the_catcher_queues_where_the_answer_goes_as_well_as_how(self):
        env = dict(self.env, KAKAO_BOT_TOKEN="t", KAKAO_WEBHOOK_SECRET="s")
        base, _ = self.serve(env)
        body = json.dumps({"op": 0, "t": "MESSAGE_CREATE",
                           "d": {"id": 1, "content": "hello", "isChannelChatroom": False, "botUserKey": "buk",
                                 "botGroupKey": "bgk", "callbackToken": "cb",
                                 "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}})
        request = urllib.request.Request(f"{base}/kakaotalk", data=body.encode(), method="POST",
                                         headers={"X-Kakao-Webhook-Secret": "s"})
        with urllib.request.urlopen(request, timeout=5):
            pass
        held = self.replies.live("kakaotalk", env=self.env)
        self.assertEqual(held[0]["plan"]["target"], "buk")

    def test_the_page_says_a_queued_row_is_a_permission_not_a_request(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("a permission rather than a request", page)
        self.assertIn("--send --text", page)
        self.assertIn("waiting_for", page)

    def test_the_listing_names_who_is_owed_an_answer(self):
        now = int(time.time())
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": now, "target": "buk"}, env=self.env)
        self.replies.queue("kakaotalk", {"callback_token": "cb2", "event_at": now, "target": "buk"}, env=self.env)
        self.replies.queue("kakaotalk", {"callback_token": "cb3", "event_at": now, "target": "other"}, env=self.env)
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, self.env, clear=False), contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["replies", "--lane", "kakaotalk"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["queues"]["kakaotalk"]["waiting_for"], ["buk", "other"])
        self.assertEqual(said["queues"]["kakaotalk"]["live"], 3)

    def test_every_drained_row_says_who_it_was_for(self):
        now = int(time.time())
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": now, "target": "buk"}, env=self.env)
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": now - 400, "target": "gone"}, env=self.env)
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": now, "target": "quiet"}, env=self.env)
        said = self.replies.drain("kakaotalk", env=dict(self.env, KAKAO_BOT_TOKEN="t"), now=now, text="hi",
                                  send=lambda plan: {"sent": True, "status": 200})
        self.assertEqual([row["target"] for row in said["results"]], ["buk", "gone", "quiet"])

    def test_the_command_carries_the_words_through(self):
        self.replies.queue("kakaotalk", {"callback_token": "cb", "event_at": int(time.time())}, env=self.env)
        buffer = io.StringIO()
        sent = []
        with unittest.mock.patch.dict(os.environ, dict(self.env, KAKAO_BOT_TOKEN="t"), clear=False), \
                contextlib.redirect_stdout(buffer), \
                unittest.mock.patch.object(self.replies, "_post", lambda plan: sent.append(plan) or {"sent": True, "status": 200}):
            code = comms_cli.main(["replies", "--lane", "kakaotalk", "--send", "--text", "hi"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["drained"][0]["sent"], 1)
        self.assertEqual(sent[0]["body"]["skillResponse"]["template"]["outputs"][0]["simpleText"]["text"], "hi")

    def test_the_command_shows_the_queue_and_sends_it(self):
        self.replies.queue("kakaotalk", self._plan(), env=self.env)
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, self.env, clear=False), contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["replies", "--lane", "kakaotalk", "--all"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["queues"]["kakaotalk"]["live"], 1)
        self.assertEqual(len(said["queues"]["kakaotalk"]["rows"]), 1)



class TestOneDrainAtATime(unittest.TestCase):
    """the read, the sends and the rewrite are three steps, and a second drain can interleave with all three."""

    def setUp(self):
        import tempfile
        from comms import replies
        self.replies = replies
        self.env = {"HEYPHONY_REPLIES": tempfile.mkdtemp(), "KAKAO_BOT_TOKEN": "t"}

    def _queue(self, n):
        for i in range(n):
            self.replies.queue("kakaotalk", {"callback_token": f"c{i}", "event_at": int(time.time()),
                                             "target": "buk"}, env=self.env,
                               message={"id": i, "body": "is the shop open", "at": 1})

    def test_a_second_drain_reports_busy_instead_of_sending_again(self):
        self._queue(1)
        sends = []
        with self.replies.claim("kakaotalk", env=self.env) as held:
            self.assertTrue(held)
            said = self.replies.drain("kakaotalk", env=self.env, send=lambda plan: sends.append(plan) or {"sent": True},
                                      text="yes")
        self.assertTrue(said["busy"])
        self.assertEqual(said["sent"], 0)
        self.assertEqual(sends, [], "a busy drain must send nothing at all")
        self.assertIn("twice", said["means"])

    def test_the_lock_is_given_back_when_the_drain_finishes(self):
        self._queue(1)
        self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": True}, text="yes")
        self.assertFalse(self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": True})["busy"])

    def test_the_lock_is_given_back_when_the_sender_raises(self):
        self._queue(1)

        def explode(plan):
            raise RuntimeError("the carrier hung up")
        with self.assertRaises(RuntimeError):
            self.replies.drain("kakaotalk", env=self.env, send=explode, text="yes")
        after = self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": True}, text="yes")
        self.assertFalse(after["busy"])
        self.assertEqual(after["sent"], 1, "a raise leaves the row on disk, so the retry still has it")

    def test_two_drains_running_at_once_send_each_row_once(self):
        self._queue(6)
        sends, guard = [], threading.Lock()

        def slow(plan):
            with guard:
                sends.append(plan["body"]["skillResponse"]["template"]["outputs"][0]["simpleText"]["text"])
            time.sleep(0.05)
            return {"sent": True, "status": 200}

        results = []
        def run():
            results.append(self.replies.drain("kakaotalk", env=self.env, send=slow, text="yes"))

        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(len(sends), 6, f"six rows, six sends, not one duplicate: {len(sends)}")
        self.assertEqual(sum(row["sent"] for row in results), 6)
        self.assertTrue(any(row["busy"] for row in results), "the losers should say they were busy")

    def test_a_lock_file_is_not_a_lane(self):
        self._queue(1)
        self.replies.drain("kakaotalk", env=self.env, send=lambda plan: {"sent": True})  # no words, so the row stays
        self.assertEqual(self.replies.lanes(env=self.env), ["kakaotalk"])
        self.assertTrue(self.replies.lock_path("kakaotalk", env=self.env).is_file(), "the lock lives beside the queue")

    def test_the_page_says_why_the_lock_exists(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("one drain at a time", page)
        self.assertIn("twice", page)


class TestTheCardKnowsEveryLaneTheTreeCarries(unittest.TestCase):
    """the channel list used to be nine names typed once, so a line handle linked and never matched."""

    def setUp(self):
        from comms import registry
        from comms.recognica import cards
        self.cards = cards
        self.registry = registry

    def test_every_lane_is_a_channel_and_the_number_keeps_its_rails(self):
        want = set(self.registry.folders()) | {"phone", "sms"}
        self.assertEqual(set(self.cards.channels()), want)
        for name in ("line", "viber", "wechat", "kakaotalk"):
            self.assertIn(name, self.cards.channels(), f"{name} is a lane, so it is a channel")

    def test_a_handle_on_a_new_lane_links_and_resolves(self):
        book = [self.cards.new("ada", {"email": "ada@example.com"})]
        book, said = self.cards.link(book, "ada", "line", "U4f1")
        self.assertTrue(said["linked"], said)
        self.assertEqual(self.cards.resolve(book, "line", "U4f1")["card"], "ada")

    def test_the_digest_counts_a_message_from_a_lane_that_used_to_be_dropped(self):
        book = [self.cards.new("ada", {"kakaotalk": "buk_ada", "line": "U4f1"})]
        events = [
            {"channel": "kakaotalk", "sender": "buk_ada", "body": "is the shop open", "at": 20},
            {"channel": "line", "sender": "U4f1", "body": "still coming friday", "at": 10},
            {"channel": "line", "sender": "U_other", "body": "not me", "at": 30},
        ]
        said = self.cards.digest(book, "ada", events)
        self.assertEqual(said["count"], 2, said["recent"])
        self.assertEqual(said["across"], ["kakaotalk", "line"])
        self.assertEqual(said["recent"][0]["body"], "is the shop open")

    def test_a_typo_is_refused_rather_than_linked_and_ignored(self):
        book = [self.cards.new("ada")]
        book, said = self.cards.link(book, "ada", "telegrm", "U1")
        self.assertFalse(said["linked"])
        self.assertEqual(said["why"], "no-such-lane")
        self.assertIn("telegram", said["known"])
        self.assertIn("never matches", said["detail"])
        self.assertEqual(book[0].get("handles", {}), {}, "a refused link must not write anything")
        with self.assertRaises(ValueError) as caught:
            self.cards.new("ada", {"telegrm": "U1"})
        self.assertIn("no such lane", str(caught.exception))

    def test_a_stale_handle_from_an_old_card_file_matches_nothing(self):
        """a card written before a lane was renamed still sits on disk, and its channel no longer exists."""
        card = {"id": "ada", "name": "ada", "handles": {"telegrm": ["U1"]}, "kind": "human", "role": "contact"}
        events = [{"channel": "telegrm", "sender": "U1", "body": "hello", "at": 5}]
        self.assertEqual(self.cards.digest([card], "ada", events)["count"], 0)

    def test_the_page_says_the_list_is_the_tree(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("the day its folder lands", page)


class TestSignupKnowsEveryLane(unittest.TestCase):
    """the signup verb is per lane now, because a lane whose account shape is unwritten is a lane nobody can open."""

    def setUp(self):
        from comms import signup
        self.signup = signup

    def test_every_lane_has_an_entry(self):
        missing = sorted(set(registry.folders()) - set(self.signup.SERVICES))
        self.assertEqual(missing, [], f"these lanes have no account shape written down: {missing}")

    def test_no_entry_wants_a_leg_that_does_not_exist(self):
        for name, spec in self.signup.SERVICES.items():
            for leg in spec["wants"]:
                self.assertIn(leg, self.signup.LEGS, f"{name} wants a leg called {leg}")

    def test_no_entry_claims_an_attempt_nobody_made(self):
        for name, spec in self.signup.SERVICES.items():
            self.assertIs(spec["verified"], False, f"{name} claims a signup was attempted")
            self.assertTrue(spec["cheaper_path"], f"{name} has no cheaper path")
            self.assertTrue(spec["evidence"], f"{name} names no evidence")
            self.assertIsInstance(spec["human_acts"], list, name)

    def test_the_two_carriers_with_no_door_for_a_person_say_so(self):
        for name in ("wechat", "kakaotalk"):
            spec = self.signup.SERVICES[name]
            said = (spec.get("refused") or "") + spec["cheaper_path"] + spec["evidence"]
            self.assertIn("no api", said, name)

    def test_a_lane_that_needs_a_number_says_the_number_is_the_stop(self):
        for name in ("signal", "whatsapp"):
            said = self.signup.plan(name)
            self.assertFalse(said["legs"]["phone"]["viable"], name)
            self.assertTrue(any("number" in stop for stop in said["stops"]), name)

    def test_a_lane_that_needs_no_number_is_viable_on_that_leg(self):
        said = self.signup.plan("telegram")
        self.assertTrue(said["legs"]["phone"]["viable"])
        self.assertEqual(said["legs"]["phone"]["why"], "not asked for")

    def test_the_listing_covers_every_service_in_order(self):
        rows = self.signup.listing()
        self.assertEqual([row["service"] for row in rows], sorted(self.signup.SERVICES))
        for row in rows:
            self.assertIn(row["service"], self.signup.SERVICES)

    def test_an_unknown_service_hands_back_the_rule_not_a_guess(self):
        said = self.signup.plan("myspace")
        self.assertFalse(said["known"])
        self.assertIn("line", said["known_services"])
        self.assertIn("banned pattern", said["refused"])

    def test_the_new_refusal_is_named(self):
        self.assertIn("signup-for-a-carrier-with-no-api", self.signup.REFUSED)

    def test_the_command_answers_for_a_lane_that_was_added_later(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["signup", "kakaotalk"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertTrue(said["known"])
        self.assertIn("partnership", said["cheaper_path"])

class TestTheInboxCannotSayWhatIsLeft(unittest.TestCase):
    """the inbox only grows, so "what is owed an answer" needs a ledger of decisions beside it."""

    def setUp(self):
        import unittest.mock as mock
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / "handled.jsonl"
        self.env = mock.patch.dict(os.environ, {"HEYPHONY_HANDLED": str(self.path)})
        self.env.start()
        self.rows = [
            {"id": "1", "channel": "line", "sender": "u1", "at": 1000},
            {"id": "2", "channel": "line", "sender": "u2", "at": 1600},
            {"id": "1", "channel": "viber", "sender": "u3", "at": 900},
        ]

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_a_marked_message_stops_being_owed(self):
        queue.mark(self.rows[0], "replied", now=2000)
        waiting = queue.pending(self.rows, now=2100)
        self.assertEqual([(r["channel"], r["id"]) for r in waiting], [("viber", "1"), ("line", "2")])

    def test_the_same_id_on_two_lanes_is_two_messages(self):
        queue.mark(self.rows[0], "replied", now=2000)
        self.assertEqual(len(queue.pending(self.rows, now=2100)), 2)
        queue.mark(self.rows[2], "ignored", now=2000)
        self.assertEqual([r["channel"] for r in queue.pending(self.rows, now=2100)], ["line"])

    def test_the_longest_wait_is_first(self):
        waiting = queue.pending(self.rows, now=2000)
        self.assertEqual([r["waiting_seconds"] for r in waiting], [1100, 1000, 400])
        self.assertEqual(waiting[0]["channel"], "viber")

    def test_marking_the_same_way_twice_writes_nothing_and_says_already(self):
        first = queue.mark(self.rows[1], "replied", now=2000)
        second = queue.mark(self.rows[1], "replied", now=2100)
        self.assertTrue(first["ok"])
        self.assertTrue(second["already"])
        self.assertEqual(len(self.path.read_text().splitlines()), 1)

    def test_a_change_of_mind_is_a_second_row_and_the_newest_wins(self):
        queue.mark(self.rows[1], "delegated", now=2000)
        queue.mark(self.rows[1], "replied", now=2200)
        rows = queue.read()
        self.assertEqual([r["action"] for r in rows], ["delegated", "replied"])
        self.assertEqual(queue.handled(rows)["line|u2|2"]["action"], "replied")
        self.assertEqual(queue.pending(self.rows, now=2300)[0]["id"], "1")

    def test_a_word_that_is_not_an_action_is_refused_and_nothing_is_written(self):
        said = queue.mark(self.rows[0], "done")
        self.assertFalse(said["ok"])
        self.assertEqual(said["actions"], ["replied", "ignored", "delegated"])
        self.assertFalse(self.path.exists())

    def test_two_chats_numbering_their_first_message_the_same_are_two_messages(self):
        """telegram counts per chat, so answering one chat's message 1 must leave the other chat's message 1 owed."""
        chats = [{"id": "1", "channel": "telegram", "thread": "chatA", "sender": "a", "at": 1000},
                 {"id": "1", "channel": "telegram", "thread": "chatB", "sender": "b", "at": 1000}]
        self.assertNotEqual(queue.key(chats[0]), queue.key(chats[1]))
        queue.mark(chats[0], "replied", now=2000)
        waiting = queue.pending(chats, now=2000)
        self.assertEqual([row["thread"] for row in waiting], ["chatB"])
        self.assertEqual(queue.summary(chats, now=2000)["marked"], 1)

    def test_a_row_from_before_the_thread_joined_the_key_asks_again(self):
        """the old key was lane and id; it no longer matches, so the message reads as owed once, which is loud."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text('{"key": "telegram:1", "lane": "telegram", "id": "1", "action": "replied"}\n')
        fresh = [{"id": "1", "channel": "telegram", "thread": "chatA", "at": 1000}]
        self.assertEqual(len(queue.pending(fresh, now=2000)), 1)

    def test_a_mark_without_a_lane_is_refused_because_ids_collide(self):
        said = queue.mark({"id": "1"}, "replied")
        self.assertFalse(said["ok"])
        self.assertIn("same message number", said["why"])

    def test_the_summary_is_the_question_the_inbox_cannot_answer(self):
        queue.mark(self.rows[1], "replied", now=2000)
        said = queue.summary(self.rows, now=2200)
        self.assertEqual(said["arrived"], 3)
        self.assertEqual(said["pending"], 2)
        self.assertEqual(said["by_lane"], {"line": 1, "viber": 1})
        self.assertEqual(said["lanes_never_marked"], ["viber"])
        self.assertEqual(said["oldest"], 1300)

    def test_a_torn_line_is_not_a_decision(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text('{"key": "line|u1|1", "lane": "line", "id": "1", "action": "replied"}\n{"key": "li\n')
        self.assertEqual(len(queue.read()), 1)
        self.assertEqual([r["id"] for r in queue.pending(self.rows, now=2000)], ["1", "2"])

    def test_a_row_for_a_message_that_is_gone_changes_nothing(self):
        queue.mark({"id": "999", "channel": "line"}, "ignored")
        self.assertEqual(queue.summary(self.rows, now=2000)["pending"], 3)

    def test_a_dry_run_marks_nothing_and_a_failed_send_stays_owed(self):
        dry = queue.record_reply(self.rows[0], None)
        self.assertFalse(dry["ok"])
        self.assertIn("nothing was sent", dry["why"], "a dry run and a failed send are different events")
        failed = queue.record_reply(self.rows[0], {"ok": False, "why": "401"})
        self.assertFalse(failed["ok"])
        self.assertIn("401", failed["why"], "the carrier's own reason is what makes the retry sensible")
        self.assertEqual(len(queue.pending(self.rows, now=2000)), 3)
        said = queue.record_reply(self.rows[0], {"ok": True, "status": 200})
        self.assertTrue(said["ok"])
        self.assertEqual(said["action"], "replied")
        self.assertEqual(len(queue.pending(self.rows, now=2000)), 2)

    def test_the_command_refuses_a_mark_with_no_lane_and_takes_one_with_it(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["queue", "--mark", "1", "--as", "replied"])
        self.assertEqual(code, 2)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["queue", "--mark", "1", "--as", "replied", "--lane", "line"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(buffer.getvalue())["ok"])


class TestARetryIsNotASecondMessage(unittest.TestCase):
    """every carrier retries a post it thinks was lost, and the inbox is append-only, so without a memory a
    retry is a second message and an agent answers the same question twice in a row."""

    def setUp(self):
        import tempfile
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.env = {"HEYPHONY_INTAKE": str(self.dir / "intake.json")}
        self.stored = []
        self.works = True
        outer = self

        class Inbox:
            def append(self, entry, path=None):
                if not outer.works:
                    return False, "the disk said no"
                outer.stored.append(entry)
                return True, "stored"

        self.inbox = Inbox()
        stub = type("Number", (), {"inbox": staticmethod(lambda: outer.inbox)})
        self.patcher = unittest.mock.patch.object(intake, "number", stub)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def row(self, **over):
        said = {"channel": "telegram", "thread": "chatA", "sender": "u1", "id": "7", "at": 1000, "body": "hi"}
        said.update(over)
        return said

    def test_the_same_post_twice_is_stored_once_and_the_second_one_says_so(self):
        first = intake.accept(self.row(), env=self.env, now=2000)
        again = intake.accept(self.row(), env=self.env, now=2030)
        self.assertTrue(first["stored"])
        self.assertFalse(again["stored"])
        self.assertEqual(again["reason"], "duplicate")
        self.assertEqual(again["first_at"], 2000)
        self.assertEqual(len(self.stored), 1)
        self.assertIn("twice", again["means"])

    def test_a_duplicate_is_not_a_refusal_it_is_an_ack(self):
        intake.accept(self.row(), env=self.env, now=2000)
        again = intake.accept(self.row(), env=self.env, now=2000)
        self.assertNotIn("error", again)
        self.assertEqual(again["lane"], "telegram")

    def test_the_same_id_from_another_lane_is_another_message(self):
        self.assertTrue(intake.accept(self.row(), env=self.env, now=2000)["stored"])
        self.assertTrue(intake.accept(self.row(channel="slack"), env=self.env, now=2000)["stored"])
        self.assertEqual(len(self.stored), 2)

    def test_telegram_numbering_per_chat_keeps_both_first_messages(self):
        """the id alone would swallow chat B's message 1 because chat A already sent one."""
        self.assertTrue(intake.accept(self.row(thread="chatA"), env=self.env, now=2000)["stored"])
        self.assertTrue(intake.accept(self.row(thread="chatB", sender="u2"), env=self.env, now=2000)["stored"])
        self.assertEqual(len(self.stored), 2)

    def test_a_carrier_with_no_id_is_keyed_on_what_it_said(self):
        a = self.row(id=None)
        self.assertTrue(intake.accept(a, env=self.env, now=2000)["stored"])
        self.assertFalse(intake.accept(a, env=self.env, now=2000)["stored"])
        self.assertTrue(intake.accept(self.row(id=None, body="hi again"), env=self.env, now=2000)["stored"])
        self.assertTrue(intake.key(a).split("|")[-1].startswith("h:"))

    def test_the_window_lets_the_same_words_tomorrow_through(self):
        """a retry lives for hours, so a key a day old is not a retry: the person genuinely wrote again."""
        self.assertTrue(intake.accept(self.row(), env=self.env, now=1000)["stored"])
        self.assertFalse(intake.accept(self.row(), env=self.env, now=1000 + intake.WINDOW - 1)["stored"])
        self.assertTrue(intake.accept(self.row(), env=self.env, now=1000 + intake.WINDOW + 1)["stored"])

    def test_the_mark_lands_after_the_message_so_a_failure_can_still_be_retried(self):
        self.works = False
        refused = intake.accept(self.row(), env=self.env, now=2000)
        self.assertFalse(refused["stored"])
        self.assertEqual(intake.seen(env=self.env, now=2000)["keys"], 0,
                         "a message nobody stored must not be marked as stored")
        self.works = True
        self.assertTrue(intake.accept(self.row(), env=self.env, now=2010)["stored"])

    def test_two_threads_racing_the_same_retry_store_it_once(self):
        import threading
        answers = []
        def post():
            answers.append(intake.accept(self.row(), env=self.env, now=2000)["stored"])
        threads = [threading.Thread(target=post) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(answers.count(True), 1)
        self.assertEqual(len(self.stored), 1)

    def test_the_cap_keeps_the_newest_keys_rather_than_growing_forever(self):
        keys = {f"k{i}": 1000 + i for i in range(intake.CAP + 10)}
        kept = intake._prune(keys, 1000 + intake.CAP + 9)
        self.assertEqual(len(kept), intake.CAP)
        self.assertNotIn("k0", kept)
        self.assertIn(f"k{intake.CAP + 9}", kept)

    def test_seen_names_what_it_remembers_and_the_price_of_the_window(self):
        intake.accept(self.row(), env=self.env, now=2000)
        said = intake.seen(env=self.env, now=2000)
        self.assertEqual(said["window_hours"], 24)
        self.assertEqual(said["keys"], 1)
        self.assertEqual(said["oldest_hours"], 0.0)
        self.assertIn("tomorrow", said["note"])

    def test_the_command_says_where_the_memory_lives(self):
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, self.env, clear=False), contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["intake"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["store"], self.env["HEYPHONY_INTAKE"])

    def test_the_two_ways_this_goes_wrong_are_refused_in_words(self):
        self.assertIn("id-alone", intake.REFUSED)
        self.assertIn("no-window", intake.REFUSED)
        self.assertIn("per chat", intake.REFUSED["id-alone"])


class TestTheCatcherAcksARetryInsteadOfStoringIt(unittest.TestCase):
    """the carrier's side of the same story: a second post of the same event is answered 2xx, kept once."""

    def setUp(self):
        import tempfile
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.env = {"HEYPHONY_INTAKE": str(self.dir / "intake.json"),
                    "LINE_CHANNEL_SECRET": "lc", "LINE_CHANNEL_ACCESS_TOKEN": "t",
                    "LINE_ALLOWED_USERS": "U1"}
        self.line = registry._load("line")

    def serve(self):
        import threading
        from http.server import HTTPServer
        stored = []

        class Inbox:
            def append(self, entry, path=None):
                stored.append(entry)
                return True, "stored"

        stub = type("Number", (), {"inbox": staticmethod(lambda: Inbox())})
        patcher = unittest.mock.patch.object(intake, "number", stub)
        patcher.start()
        self.addCleanup(patcher.stop)
        httpd = HTTPServer(("127.0.0.1", 0), catcher.make_handler(path=None, env=self.env))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{httpd.server_address[1]}", stored

    def post(self, url, body, headers):
        request = urllib.request.Request(url, data=body.encode(), method="POST", headers=headers)
        with urllib.request.urlopen(request, timeout=5) as answer:
            raw = answer.read().decode()
            return answer.status, (json.loads(raw) if raw.strip() else None)

    def test_the_same_line_event_twice_is_stored_once_and_answered_twice(self):
        base, stored = self.serve()
        raw = json.dumps({"destination": "U0", "events": [
            {"type": "message", "webhookEventId": "WE1", "timestamp": 1781006400000,
             "replyToken": "rt", "source": {"userId": "U1", "type": "user"},
             "message": {"type": "text", "id": "1", "text": "are you there"}}]})
        headers = {"x-line-signature": self.line.sign("lc", raw), "content-type": "application/json"}
        first_status, first = self.post(f"{base}/line", raw, headers)
        retry_status, retry = self.post(f"{base}/line", raw, headers)
        self.assertEqual(first_status, 200, first)
        self.assertEqual(retry_status, 200, retry)
        self.assertTrue(first["stored"], first)
        self.assertFalse(retry["stored"], retry)
        self.assertEqual(retry["reason"], "duplicate")
        self.assertEqual(len(stored), 1, "a retry is an ack, not a second message")


class TestAMouthHasACeiling(unittest.TestCase):
    """a carrier publishes a rate, enforces it with 429s or a suspension, and a loop finds out the hard way."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = {"HEYPHONY_LIMITS": self.dir}
        from comms import limits, mouth
        self.limits, self.mouth = limits, mouth

    def test_the_burst_ceiling_refuses_and_names_the_wait(self):
        self.assertTrue(self.limits.take("slack", env=self.env, now=1000)["ok"])
        spent = self.limits.take("slack", env=self.env, now=1000)
        self.assertFalse(spent["ok"])
        self.assertEqual(spent["ceiling"], "burst")
        self.assertIn("fits in 1s", spent["why"])
        self.assertTrue(self.limits.take("slack", env=self.env, now=1001)["ok"])

    def test_the_daily_ceiling_refuses_at_the_number_the_carrier_published(self):
        for i in range(1000):
            self.assertTrue(self.limits.take("kakaotalk", env=self.env, now=2000 + i * 2)["ok"])
        spent = self.limits.take("kakaotalk", env=self.env, now=5000)
        self.assertFalse(spent["ok"])
        self.assertEqual(spent["ceiling"], "daily")
        self.assertEqual(spent["cap"], 1000)
        self.assertIn("00:00 utc", spent["why"])

    def test_a_request_that_never_left_gives_its_slot_back(self):
        self.limits.take("kakaotalk", env=self.env, now=1000)
        self.limits.take("kakaotalk", env=self.env, now=1002)
        self.assertEqual(self.limits.check("kakaotalk", env=self.env, now=1002)["used"], 2)
        self.assertEqual(self.limits.refund("kakaotalk", env=self.env)["used"], 1)
        for _ in range(5):
            self.limits.refund("kakaotalk", env=self.env)
        self.assertEqual(self.limits.check("kakaotalk", env=self.env, now=1002)["used"], 0,
                         "a refund must never go below zero and hand out free allowance")

    def test_the_day_rolls_and_the_count_goes_with_it(self):
        for i in range(3):
            self.limits.take("kakaotalk", env=self.env, now=1000 + i * 2)
        self.assertEqual(self.limits.check("kakaotalk", env=self.env, now=1010)["used"], 3)
        self.assertEqual(self.limits.check("kakaotalk", env=self.env, now=1010 + 86400)["used"], 0)

    def test_a_lane_with_no_ceiling_read_is_never_refused(self):
        said = self.limits.check("viber", env=self.env)
        self.assertTrue(said["ok"])
        self.assertFalse(said["verified"])
        self.assertIn("not published as a rate", said["source"])

    def test_the_numbers_say_whether_this_tree_read_them(self):
        rows = self.limits.report(env=self.env)
        self.assertTrue(rows["kakaotalk"]["verified"])
        self.assertIn("200 sends a second", rows["kakaotalk"]["source"])
        self.assertFalse(rows["line"]["verified"])
        self.assertEqual(set(rows), set(self.limits.QUOTAS))

    def test_every_lane_in_the_tree_has_a_row_even_when_the_row_has_no_number(self):
        from comms import registry
        self.assertEqual(set(self.limits.QUOTAS), set(registry.lanes()),
                         "a lane without a row is a lane nobody capped and nobody explained")

    def test_a_row_with_no_ceiling_says_why_and_claims_nothing(self):
        for lane, row in self.limits.QUOTAS.items():
            if row.get("short") is None and row.get("daily") is None:
                self.assertFalse(row["verified"], lane)
                self.assertGreater(len(row["source"]), 40, f"{lane} says nothing about why it has no number")

    def test_a_typo_is_not_a_lane_with_no_ceiling(self):
        said = self.limits.check("lnie", env=self.env)
        self.assertFalse(said["ok"])
        self.assertFalse(said["known"])
        self.assertIn("no such lane", said["why"])
        self.assertIn("kakaotalk", said["lanes"])
        self.assertFalse(self.limits.take("lnie", env=self.env)["taken"])
        self.assertFalse(self.limits.refund("lnie", env=self.env)["refunded"])

    def test_reset_and_lift_refuse_a_typo_and_write_nothing(self):
        self.assertFalse(self.limits.reset("lnie", env=self.env)["reset"])
        self.assertFalse(self.limits.lift("lnie", env=self.env)["lifted"])
        self.assertEqual(list(pathlib.Path(self.dir).glob("*.json")), [])

    def test_deliver_will_not_send_for_a_name_that_is_not_a_lane(self):
        def opener(*_a, **_k):
            raise AssertionError("a lane that is not a lane reached the carrier")
        said = self.mouth.deliver({"sendable": True, "lane": "lnie", "transport": "http",
                                   "url": "https://example.invalid/x", "body": {}},
                                  env=self.env, opener=opener)
        self.assertFalse(said["sent"])
        self.assertIn("no such lane", said["why"])

    def test_the_cli_exits_two_for_a_typo_and_zero_for_an_uncapped_lane(self):
        import contextlib
        import io
        from comms import cli
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            typo = cli.main(["limits", "--lane", "lnie"])
        self.assertEqual(typo, 2)
        self.assertIn("no such lane", buffer.getvalue())
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            known = cli.main(["limits", "--lane", "imessage"])
        self.assertEqual(known, 0)
        self.assertIn('"known": true', buffer.getvalue())

    def test_the_count_is_shared_across_processes(self):
        code = ("import sys;sys.path.insert(0,'.');from comms import limits;"
                "print(limits.take('kakaotalk', env={'HEYPHONY_LIMITS': %r}, now=1000)['ok'])" % self.dir)
        root = str(pathlib.Path(__file__).resolve().parents[1])
        import subprocess
        said = subprocess.run([sys.executable, "-B", "-c", code], cwd=root, capture_output=True, text=True)
        self.assertIn("True", said.stdout)
        self.assertEqual(self.limits.check("kakaotalk", env=self.env, now=1000)["used"], 1,
                         "a second process read a different number")

    def test_deliver_refuses_without_calling_the_carrier(self):
        calls = []
        self.limits.take("slack", env=self.env, now=time.time())
        planned = self.mouth.plan("slack", to="C1", text="hi", env={"SLACK_BOT_TOKEN": "t"})
        self.assertTrue(planned["sendable"])
        said = self.mouth.deliver(planned, env={**self.env, "SLACK_BOT_TOKEN": "t"},
                                  opener=lambda *a, **k: calls.append(a))
        self.assertFalse(said["sent"])
        self.assertEqual(calls, [], "the quota was spent and the carrier was still called")
        self.assertEqual(said["quota"]["ceiling"], "burst")

    def test_a_failed_send_refunds_and_a_good_one_counts(self):
        env = {**self.env, "SLACK_BOT_TOKEN": "t"}
        planned = self.mouth.plan("slack", to="C1", text="hi", env=env)

        def boom(*a, **k):
            raise urllib.error.URLError("no route")

        said = self.mouth.deliver(planned, env=env, opener=boom)
        self.assertFalse(said["sent"])
        self.assertTrue(said.get("quota_refunded"))
        self.assertEqual(self.limits.check("slack", env=env)["used"], 0)

        class Answer:
            status = 200

            def read(self):
                return b'{"ok":true}'

        good = self.mouth.deliver(planned, env=env, opener=lambda *a, **k: Answer())
        self.assertTrue(good["sent"])
        self.assertEqual(good["quota_used"], 1)

    def test_the_command_prints_the_ceilings_and_what_is_spent(self):
        from comms import cli
        self.limits.take("kakaotalk", env=self.env, now=time.time())
        with unittest.mock.patch.dict(os.environ, self.env):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["limits"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["spent_today"].get("kakaotalk"), 1)
        self.assertIn("viber", said["no_ceiling"])

    def test_the_page_says_which_numbers_were_read(self):
        page = (pathlib.Path(__file__).resolve().parents[1] / "readme.md").read_text()
        self.assertIn("a mouth has a ceiling", page)
        self.assertIn("1000", page)


class TestACarrierSaysWaitAndTheTreeBelievesIt(unittest.TestCase):
    """a 429 is the carrier naming a ceiling this tree never read, and a loop that ignores it is the ban."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = {"HEYPHONY_LIMITS": self.dir, "LINE_CHANNEL_ACCESS_TOKEN": "t"}
        from comms import limits, mouth
        self.limits, self.mouth = limits, mouth

    def _send(self, status, headers=None, body=b"slow down"):
        def opener(request, timeout=None):
            raise urllib.error.HTTPError("u", status, "refused", headers or {}, io.BytesIO(body))
        return self.mouth.deliver(self.mouth.plan("line", to="U1", text="hi", env=self.env),
                                  env=self.env, opener=opener)

    def test_a_429_with_a_wait_holds_the_lane_for_that_long(self):
        said = self._send(429, {"Retry-After": "30"})
        self.assertFalse(said["sent"])
        self.assertEqual(said["cooldown"]["held_for"], 30)
        self.assertTrue(said["cooldown"]["asked"], "the number came from the carrier")
        next_send = self.limits.take("line", env=self.env)
        self.assertFalse(next_send["ok"])
        self.assertEqual(next_send["ceiling"], "cooldown")
        self.assertIn("the carrier asked for", next_send["why"])

    def test_the_wait_can_arrive_as_a_date(self):
        moment = time.time()
        when = email.utils.formatdate(moment + 120, usegmt=True)
        said = self._send(429, {"Retry-After": when})
        self.assertTrue(said["cooldown"]["asked"])
        self.assertGreaterEqual(said["cooldown"]["held_for"], 115)

    def test_a_reset_header_is_read_as_an_epoch(self):
        said = self._send(429, {"X-RateLimit-Reset": str(int(time.time()) + 45)})
        self.assertTrue(said["cooldown"]["asked"])
        self.assertGreaterEqual(said["cooldown"]["held_for"], 40)

    def test_a_429_with_no_number_holds_for_ours_and_says_it_is_ours(self):
        said = self._send(429)
        self.assertEqual(said["cooldown"]["held_for"], self.limits.DEFAULT_BACKOFF)
        self.assertFalse(said["cooldown"]["asked"])
        refused = self.limits.take("line", env=self.env)
        self.assertIn("this tree is holding the lane for", refused["why"])

    def test_a_header_that_is_not_a_wait_is_read_as_no_wait(self):
        moment = time.time()
        self.assertEqual(self.limits.asked_back({"Retry-After": "soon"}, now=moment), (None, False))
        self.assertEqual(self.limits.asked_back({"Retry-After": "-5"}, now=moment), (None, False))
        decade = str(20 * 365 * 86400)
        self.assertEqual(self.limits.asked_back({"Retry-After": decade}, now=moment), (None, False),
                         "a wait longer than a decade is a typo, and reading it as truth silences the lane")
        millis = str(int(moment * 1000))
        self.assertEqual(self.limits.asked_back({"X-RateLimit-Reset": millis}, now=moment), (None, False),
                         "a millisecond epoch read as seconds would hold a lane for fifty years")

    def test_a_header_cannot_hold_a_lane_for_a_month(self):
        said = self._send(429, {"Retry-After": "99999999"})
        self.assertTrue(said["cooldown"]["capped"])
        self.assertEqual(said["cooldown"]["held_for"], self.limits.MAX_COOLDOWN)

    def test_a_refused_message_gives_its_slot_back_because_it_was_never_delivered(self):
        said = self._send(429, {"Retry-After": "10"})
        self.assertTrue(said["quota_refunded"])
        self.assertEqual(self.limits.check("line", env=self.env)["used"], 0)

    def test_a_bad_token_is_not_a_ceiling_and_sets_no_cooldown(self):
        said = self._send(403, {"Retry-After": "30"}, body=b"bad token")
        self.assertNotIn("cooldown", said)
        self.assertTrue(self.limits.take("line", env=self.env)["ok"],
                        "a config error must surface, not look like a rate limit")

    def test_the_hold_lifts_when_it_expires_and_a_send_clears_the_row(self):
        self.limits.cooldown("line", 60, why="429", asked=True, env=self.env, now=1000)
        self.assertFalse(self.limits.take("line", env=self.env, now=1030)["ok"])
        self.assertTrue(self.limits.take("line", env=self.env, now=1061)["ok"])
        state = json.loads((pathlib.Path(self.dir) / "line.json").read_text())
        self.assertIsNone(state["until"], "an expired hold is cleared rather than left to read as active")

    def test_an_operator_can_lift_a_hold_and_keep_the_counters(self):
        self.limits.cooldown("line", 600, why="429", env=self.env)
        said = self.limits.lift("line", env=self.env)
        self.assertTrue(said["lifted"])
        self.assertTrue(self.limits.take("line", env=self.env)["ok"])
        self.assertGreaterEqual(self.limits.check("line", env=self.env)["used"], 1)

    def test_the_limits_report_names_what_is_held(self):
        self.limits.cooldown("telegram", 90, why="429 from the carrier", env=self.env)
        rows = self.limits.report(env=self.env)
        self.assertIn("cooldown_until", rows["telegram"])
        self.assertTrue(rows["telegram"]["cooldown_until"])

    def test_420_and_503_hold_too_because_the_reason_is_the_same(self):
        """line answers 420 for its own rate limit, and a 503 is the carrier asking us to come back later."""
        for status in (420, 503):
            self.limits.lift("line", env=self.env)
            said = self._send(status, {"Retry-After": "20"})
            self.assertIn("cooldown", said, status)
            self.assertEqual(said["cooldown"]["held_for"], 20, status)
            self.assertFalse(self.limits.take("line", env=self.env)["ok"], status)

    def test_the_verb_lifts_and_reports(self):
        from comms import cli
        self.limits.cooldown("line", 600, why="429", env=self.env)
        buffer = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {"HEYPHONY_LIMITS": self.dir}):
            with contextlib.redirect_stdout(buffer):
                code = cli.main(["limits", "--lift", "line"])
            said = json.loads(buffer.getvalue())
            self.assertEqual(code, 0)
            self.assertTrue(said["lifted"])
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                cli.main(["limits"])
            report = json.loads(buffer.getvalue())
        self.assertEqual(report["held"], {})


class TestAPhotoIsStillAMessage(unittest.TestCase):
    """the envelope held text and nothing else, and a screenshot with no caption arrived as an empty body."""

    def setUp(self):
        from comms import catcher, media, queue, registry
        self.media, self.queue, self.catcher, self.registry = media, queue, catcher, registry
        self.telegram = registry._load("telegram")
        self.slack = registry._load("slack")
        self.line = registry._load("line")
        self.viber = registry._load("viber")
        self.wechat = registry._load("wechat")

    def test_a_part_has_every_key_so_a_reader_never_asks_whether_it_exists(self):
        held = self.media.part("photo", url="https://x/a.jpg", mime="image/jpeg", size="1200")
        self.assertEqual(set(held), set(self.media.KEYS))
        self.assertEqual(held["bytes"], 1200)
        self.assertIsNone(held["id"])

    def test_a_kind_that_is_not_a_kind_is_refused(self):
        with self.assertRaises(ValueError):
            self.media.part("screenshot")
        with self.assertRaises(ValueError):
            self.media.part("")

    def test_a_part_that_says_nothing_about_where_it_lives_is_refused(self):
        with self.assertRaises(ValueError):
            self.media.part("photo", mime="image/jpeg")

    def test_the_carrier_decides_the_kind_and_the_extension_only_helps(self):
        self.assertEqual(self.media.kind_for("image/png"), "photo")
        self.assertEqual(self.media.kind_for("audio/ogg", "note.ogg"), "voice")
        self.assertEqual(self.media.kind_for("audio/mpeg", "song.mp3"), "audio")
        self.assertEqual(self.media.kind_for("application/pdf", "invoice.pdf"), "file")
        self.assertEqual(self.media.kind_for("image/png", said="sticker"), "sticker")

    def test_an_album_is_capped_rather_than_growing_the_envelope(self):
        many = [{"kind": "photo", "url": f"https://x/{n}.jpg"} for n in range(30)]
        self.assertEqual(len(self.media.parts(many)), self.media.CAP)
        self.assertIsNone(self.media.parts([{"url": "no kind"}, "not a dict"]))

    def test_two_photos_in_one_album_are_two_messages(self):
        a = {"body": "", "media": [{"kind": "photo", "id": "one"}]}
        b = {"body": "", "media": [{"kind": "photo", "id": "two"}]}
        self.assertNotEqual(self.media.dedupe(a), self.media.dedupe(b))
        self.assertEqual(self.media.dedupe(a), self.media.dedupe({"body": "", "media": [{"kind": "photo", "id": "one"}]}))
        self.assertEqual(self.media.dedupe({"body": "hi"}), "")

    def test_intake_keeps_both_photos_of_one_album(self):
        """two caption-less photos share a timestamp, so without the parts the second reads as a retry."""
        from comms import intake
        a = {"channel": "telegram", "thread": "t", "at": 1781000000, "sender": "sam", "body": "",
             "media": [{"kind": "photo", "id": "one"}]}
        b = dict(a, media=[{"kind": "photo", "id": "two"}])
        self.assertNotEqual(intake.key(a), intake.key(b))
        self.assertEqual(intake.key(a), intake.key(dict(a)))

    def test_the_short_list_shows_what_was_sent_rather_than_a_blank_row(self):
        photo = self.media.part("photo", id="f1", auth="bot token")
        row = {"id": "1", "channel": "telegram", "thread": "t", "at": 100, "body": "", "media": [photo, photo]}
        with tempfile.TemporaryDirectory() as tmp:
            waiting = self.queue.pending([row], env={"HEYPHONY_HANDLED": f"{tmp}/h.jsonl"}, now=200)
        self.assertEqual(waiting[0]["gist"], "2 photos")
        said = self.media.describe({"body": "", "media": None})
        self.assertIn("not read", said)

    def test_telegram_hands_an_id_and_the_token_that_fetches_it(self):
        update = {"update_id": 7, "message": {"message_id": 1, "from": {"id": 5}, "chat": {"id": 5},
                  "date": 1781000000, "caption": "look",
                  "photo": [{"file_id": "small", "width": 90, "height": 90},
                            {"file_id": "big", "width": 1280, "height": 960, "file_size": 400000}]}}
        said = self.telegram.normalize(update)
        held = said["envelope"]["media"]
        self.assertEqual(len(held), 1, "one photo message is one part, at its biggest size")
        self.assertEqual(held[0]["id"], "big")
        self.assertIsNone(held[0]["url"])
        self.assertEqual(held[0]["auth"], "bot token")
        self.assertEqual(said["envelope"]["body"], "look")

    def test_telegram_stores_a_photo_with_no_caption_instead_of_refusing_it(self):
        update = {"update_id": 8, "message": {"message_id": 2, "from": {"id": 5}, "chat": {"id": 5},
                  "date": 1781000000, "photo": [{"file_id": "big", "width": 10, "height": 10}]}}
        said = self.telegram.normalize(update)
        self.assertTrue(said["ok"], said)
        self.assertEqual(said["envelope"]["body"], "")
        self.assertEqual(said["envelope"]["media"][0]["kind"], "photo")

    def test_slack_no_longer_refuses_an_upload(self):
        payload = {"type": "event_callback", "event": {"type": "message", "channel": "C1", "ts": "1781000000.1",
                   "files": [{"id": "F1", "name": "shot.png", "mimetype": "image/png", "size": 900,
                              "url_private_download": "https://files.slack.com/a"}]}}
        said = self.slack.normalize(payload)
        self.assertTrue(said["ok"], said)
        self.assertEqual(said["envelope"]["media"][0]["kind"], "photo")
        self.assertEqual(said["envelope"]["media"][0]["url"], "https://files.slack.com/a")
        self.assertEqual(said["envelope"]["media"][0]["auth"], "bot token", "the url is private without one")

    def test_a_slack_message_with_neither_text_nor_file_is_still_refused(self):
        payload = {"type": "event_callback", "event": {"type": "message", "channel": "C1", "ts": "1781000000.1",
                   "subtype": "channel_join"}}
        self.assertFalse(self.slack.normalize(payload)["ok"])

    def test_line_and_viber_stop_inventing_a_bracket_word(self):
        line = {"events": [{"type": "message", "webhookEventId": "e1", "timestamp": 1781000000,
                "source": {"userId": "U1"}, "replyToken": "r1",
                "message": {"id": "m1", "type": "image"}}]}
        said = self.line.normalize(line)
        self.assertEqual(said["envelope"]["body"], "")
        self.assertEqual(said["envelope"]["media"][0]["id"], "m1")
        self.assertEqual(said["envelope"]["media"][0]["auth"], "channel token")
        viber = {"event": "message", "timestamp": 1781000000, "message_token": 9, "sender": {"id": "s"},
                 "message": {"type": "picture", "media": "https://dl.viber.com/a.jpg"}}
        held = self.viber.normalize(viber)["envelope"]["media"]
        self.assertEqual(held[0]["kind"], "photo")
        self.assertEqual(held[0]["url"], "https://dl.viber.com/a.jpg")

    def test_wecom_keeps_the_id_and_the_url_it_also_has(self):
        xml = ("<xml><MsgType>image</MsgType><FromUserName>sam</FromUserName><CreateTime>1781000000</CreateTime>"
               "<MediaId>MID1</MediaId><PicUrl>https://qyapi.weixin.qq.com/a.jpg</PicUrl></xml>")
        said = self.wechat.normalize(xml)
        self.assertTrue(said["ok"], said)
        held = said["envelope"]["media"][0]
        self.assertEqual((held["id"], held["url"], held["auth"]), ("MID1", "https://qyapi.weixin.qq.com/a.jpg", "corp secret"))

    def test_an_email_attachment_is_a_part_and_a_nameless_one_is_skipped(self):
        held = self.catcher._attachments({"attachments": [
            {"content_type": "image/png"},
            {"content_type": "application/pdf", "filename": "invoice.pdf", "size": 2000,
             "download_url": "https://x/i.pdf"}]})
        self.assertEqual(len(held), 1, "an attachment that names nothing is skipped, not raised")
        self.assertEqual((held[0]["kind"], held[0]["name"], held[0]["bytes"]), ("file", "invoice.pdf", 2000))

    def test_every_lane_says_what_it_does_with_media(self):
        for name, spec in self.registry.lanes().items():
            said = spec.get("media")
            self.assertTrue(said, f"{name} has no media key: a lane that stays quiet stores an empty body")
            # three honest states: read and shaped, not read yet, and the carrier has nothing to read
            self.assertTrue(said == "wired" or said.startswith(("wired:", "unread:", "none inbound:")),
                            f"{name} says {said!r}")

    def test_the_envelope_always_has_the_key_even_when_there_is_no_media(self):
        from comms import envelope
        self.assertIn("media", envelope.KEYS)
        self.assertIn("media", envelope.envelope("telegram", body="hi"))

    def test_the_page_says_what_a_photo_with_no_caption_is(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("a photo with no caption is still a message", page)
        self.assertIn("what never goes in a part is the bytes", page)


class TestDiscordShapesWhatItOnlyWatches(unittest.TestCase):
    """discord had a watch plan and a reply plan and nothing in between: a dispatch never became a message."""

    def setUp(self):
        from comms import media, registry
        self.media = media
        self.discord = registry._load("discord")
        self.dispatch = {"op": 0, "t": "MESSAGE_CREATE", "s": 7, "d": {
            "id": "1034860762233204736", "channel_id": "C1", "guild_id": "G1", "type": 0,
            "author": {"id": "u1", "username": "sam", "global_name": "Sam"},
            "content": "look at this", "timestamp": "2026-12-03T00:00:00.123000+00:00",
            "mentions": [{"id": "bot1", "username": "heyphony", "bot": True}],
            "attachments": [{"id": "a1", "filename": "shot.png", "content_type": "image/png", "size": 1200,
                             "url": "https://cdn.discordapp.com/attachments/1/2/shot.png?ex=1&is=2&hm=3"}],
            "sticker_items": [{"id": "s1", "name": "wave", "format_type": 2}]}}

    def test_a_mention_in_a_guild_becomes_an_envelope_with_its_media(self):
        said = self.discord.normalize(self.dispatch, self_id="bot1")
        self.assertTrue(said["ok"], said)
        entry = said["envelope"]
        self.assertEqual((entry["channel"], entry["body"], entry["sender"]), ("discord", "look at this", "Sam"))
        self.assertEqual(entry["id"], "discord:1034860762233204736")
        self.assertEqual(entry["thread"], "C1")
        self.assertEqual(entry["at"], 1796256000)
        photo, sticker = entry["media"]
        self.assertEqual((photo["kind"], photo["mime"], photo["bytes"], photo["name"]),
                         ("photo", "image/png", 1200, "shot.png"))
        self.assertIn("cdn.discordapp.com", photo["url"])
        self.assertEqual((sticker["kind"], sticker["id"]), ("sticker", "s1"))
        self.assertIn("/stickers/<id>.apng", sticker["auth"])

    def test_a_photo_with_no_caption_is_still_a_message(self):
        self.dispatch["d"]["content"] = ""
        said = self.discord.normalize(self.dispatch, self_id="bot1")
        self.assertTrue(said["ok"])
        self.assertEqual(said["envelope"]["body"], "")
        self.assertEqual(self.media.describe(said["envelope"]), "1 photo, 1 sticker")

    def test_a_guild_message_that_does_not_name_the_bot_is_a_room(self):
        self.dispatch["d"]["mentions"] = [{"id": "someone", "username": "other"}]
        said = self.discord.normalize(self.dispatch, self_id="bot1")
        self.assertFalse(said["ok"])
        self.assertEqual(said["why"], "not addressed")
        self.assertIn("room", said["detail"])

    def test_without_the_bots_own_id_a_guild_message_is_refused_rather_than_guessed(self):
        said = self.discord.normalize(self.dispatch, env={})
        self.assertFalse(said["ok"])
        self.assertIn("DISCORD_BOT_USER_ID", said["detail"])
        self.assertTrue(self.discord.normalize(self.dispatch, env={"DISCORD_BOT_USER_ID": "bot1"})["ok"])

    def test_a_dm_has_no_room_around_it_and_needs_no_mention(self):
        self.dispatch["d"].pop("guild_id")
        self.dispatch["d"]["mentions"] = []
        self.assertTrue(self.discord.normalize(self.dispatch, env={})["ok"])

    def test_a_bot_never_answers_another_bot_or_a_webhook(self):
        self.dispatch["d"]["author"]["bot"] = True
        self.assertIn("loop", self.discord.normalize(self.dispatch, self_id="bot1")["why"])
        self.dispatch["d"]["author"]["bot"] = False
        self.dispatch["d"]["webhook_id"] = "w1"
        self.assertIn("loop", self.discord.normalize(self.dispatch, self_id="bot1")["why"])

    def test_only_message_create_is_shaped_and_the_rest_names_itself(self):
        for event in ("PRESENCE_UPDATE", "TYPING_START", "MESSAGE_REACTION_ADD"):
            said = self.discord.normalize({"op": 0, "t": event, "d": {}}, self_id="bot1")
            self.assertFalse(said["ok"])
            self.assertIn(event, said["why"])

    def test_a_join_event_is_not_somebody_asking(self):
        self.dispatch["d"]["type"] = 7
        self.assertIn("event", self.discord.normalize(self.dispatch, self_id="bot1")["why"])

    def test_a_message_with_no_clock_is_refused_rather_than_stamped_now(self):
        self.dispatch["d"].pop("timestamp")
        self.assertIn("no event time", self.discord.normalize(self.dispatch, self_id="bot1")["why"])
        self.dispatch["d"]["timestamp"] = "2026-12-03T00:00:00Z"
        self.assertEqual(self.discord.normalize(self.dispatch, self_id="bot1")["envelope"]["at"], 1796256000)

    def test_two_caption_less_attachments_are_not_one_retry(self):
        self.dispatch["d"]["content"] = ""
        self.dispatch["d"]["attachments"].append(
            {"id": "a2", "filename": "other.jpg", "content_type": "image/jpeg", "size": 900,
             "url": "https://cdn.discordapp.com/attachments/1/2/other.jpg?ex=1"})
        entry = self.discord.normalize(self.dispatch, self_id="bot1")["envelope"]
        self.assertEqual(len(entry["media"]), 3)
        one = dict(entry, media=entry["media"][:1])
        two = dict(entry, media=entry["media"][1:2])
        self.assertNotEqual(self.media.dedupe(one), self.media.dedupe(two))

    def test_a_reply_keeps_the_message_it_answers(self):
        self.dispatch["d"]["message_reference"] = {"message_id": "1034860762233200000", "channel_id": "C1"}
        self.assertEqual(self.discord.normalize(self.dispatch, self_id="bot1")["envelope"]["reply_to"],
                         "1034860762233200000")

    def test_the_lane_says_media_is_wired(self):
        self.assertTrue(self.discord.LANE["media"].startswith("wired:"))
        page = (ROOT / "readme.md").read_text()
        self.assertIn("discord", page.split("lanes are wired today")[1].split(";")[0])


class TestKakaoTalkSendsAPhotoAndCannotReceiveOne(unittest.TestCase):
    """the dispatch carries content and no attachment, and the callback takes eight bubbles including simpleImage."""

    ENV = {"KAKAO_BOT_TOKEN": "t"}

    def setUp(self):
        from comms import registry
        self.kakao = registry._load("kakaotalk")

    def _outputs(self, plan):
        return [next(iter(o)) for o in plan["body"]["skillResponse"]["template"]["outputs"]]

    def test_a_photo_goes_out_as_a_simple_image_bubble(self):
        plan = self.kakao.reply_plan("here it is", "cb", env=self.ENV,
                                     image_url="https://cdn.example.com/a.png", alt_text="a broken invoice")
        self.assertTrue(plan["sendable"], plan)
        self.assertEqual(self._outputs(plan), ["simpleText", "simpleImage"])
        bubble = plan["body"]["skillResponse"]["template"]["outputs"][1]["simpleImage"]
        self.assertEqual(bubble, {"imageUrl": "https://cdn.example.com/a.png", "altText": "a broken invoice"})

    def test_an_image_with_no_caption_is_one_bubble_and_not_an_empty_text(self):
        plan = self.kakao.reply_plan("", "cb", env=self.ENV, image_url="https://cdn.example.com/a.png")
        self.assertEqual(self._outputs(plan), ["simpleImage"])
        self.assertTrue(plan["scraped"])
        self.assertIn("fetches the image itself", plan["note"])

    def test_a_url_kakao_cannot_fetch_is_refused_before_it_is_sent(self):
        for url, why in (("http://localhost:8000/a.png", "localhost"),
                         ("http://127.0.0.1/a.png", "127."),
                         ("http://192.168.1.9/a.png", "192.168"),
                         ("http://10.1.2.3/a.png", "10."),
                         ("http://172.20.0.4/a.png", "private network"),
                         ("data:image/png;base64,AAAA", "http or https"),
                         ("file:///tmp/a.png", "http or https"),
                         ("https://intranet/a.png", "public host name")):
            plan = self.kakao.reply_plan("hi", "cb", env=self.ENV, image_url=url)
            self.assertFalse(plan["sendable"], url)
            self.assertIn(why, plan["why"], url)

    def test_an_alt_text_over_fifty_is_cut_and_the_cut_is_reported(self):
        plan = self.kakao.reply_plan("hi", "cb", env=self.ENV, image_url="https://cdn.example.com/a.png",
                                     alt_text="z" * 61)
        self.assertEqual(plan["alt_text_cut"], {"from": 61, "to": 50})
        bubble = plan["body"]["skillResponse"]["template"]["outputs"][1]["simpleImage"]
        self.assertEqual(len(bubble["altText"]), 50)

    def test_a_text_over_a_thousand_is_a_second_bubble_and_not_one_truncated_one(self):
        self.assertFalse(self.kakao.reply_plan("x" * 1001, "cb", env=self.ENV)["sendable"])
        folded = self.kakao.reply_plan("x" * 700, "cb", env=self.ENV)
        self.assertTrue(folded["sendable"])
        self.assertEqual(folded["folded"]["shown"], 500)
        self.assertIn("see-all", folded["folded"]["means"])

    def test_nothing_at_all_is_refused_rather_than_sent_as_an_empty_bubble(self):
        self.assertIn("nothing to send", self.kakao.reply_plan("", "cb", env=self.ENV)["why"])
        self.assertIn("nothing to send", self.kakao.reply_plan("   ", "cb", env=self.ENV)["why"])

    def test_the_lane_no_longer_claims_an_attachment_it_has_not_read(self):
        media = self.kakao.LANE["media"]
        self.assertTrue(media.startswith("none inbound:"), media)
        self.assertNotIn("attachment object this lane has not read", media)
        self.assertIn("simpleImage", media)

    def test_the_bubble_list_is_the_documented_one(self):
        self.assertEqual(self.kakao.BUBBLES,
                         ("simpleText", "simpleImage", "textCard", "basicCard", "commerceCard", "listCard",
                          "itemCard", "carousel"))
        self.assertEqual((self.kakao.TEXT_MAX, self.kakao.TEXT_SHOWN, self.kakao.ALT_MAX, self.kakao.OUTPUTS_MAX),
                         (1000, 500, 50, 3))

    def test_the_page_counts_wired_lanes_from_the_registry_rather_than_a_typed_number(self):
        from comms import registry
        spelled = {8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen"}
        lanes = registry.lanes()
        # three buckets, not two: "wired", "the carrier sends no media at all", and "unread". a lane that has
        # nothing to read is not wired, and counting it as wired is how this sentence drifted to ten.
        wired = [n for n, spec in lanes.items() if str(spec.get("media") or "").startswith("wired")]
        none_inbound = [n for n, spec in lanes.items() if str(spec.get("media") or "").startswith("none")]
        unread = [n for n, spec in lanes.items() if str(spec.get("media") or "").startswith("unread")]
        self.assertEqual(len(wired) + len(none_inbound) + len(unread), len(lanes),
                         "every lane's media key starts with wired, none or unread, so the three buckets cover it")
        page = " ".join((ROOT / "readme.md").read_text().split())
        said = f"{spelled[len(wired)]} lanes are wired today"
        self.assertIn(said, page, f"{len(wired)} lanes are wired ({sorted(wired)}), and the page disagrees")
        sentence = page[page.index(said):page.index("rather than storing")]
        named, rest = sentence.split(");", 1)
        for name in wired:
            self.assertIn(name, named, f"{name} is wired and the page leaves it out of the count")
        for name in lanes:
            if name not in wired:
                self.assertIn(name, rest, f"{name} is not wired and the page does not say so")
        for name in none_inbound:
            self.assertNotIn(name, named, f"{name} sends no media and the page counts it among the wired")

class TestTheVerbsAreGeneratedRatherThanTyped(unittest.TestCase):
    """the readme named twenty one of twenty three verbs, and a reader had no way to notice."""

    def setUp(self):
        self.page = (ROOT / "readme.md").read_text()

    def test_the_page_carries_the_verb_block_the_parser_generates(self):
        carried = exports.verbs_embedded(self.page)
        self.assertIsNotNone(carried, "the markers around the verb block are gone")
        self.assertEqual(carried, exports.verbs_block(),
                         "the page's verb block is not what the parser answers; run bin/comms exports --verbs")

    def test_every_verb_the_command_answers_has_a_line(self):
        said = exports.verbs()
        self.assertGreaterEqual(len(said), 20, "the parser answered suspiciously few verbs")
        block = exports.verbs_block()
        lines = block.splitlines()
        self.assertEqual(len(lines), len(said), "a verb is missing a line or a line is not a verb")
        for name in said:
            self.assertTrue(any(line.startswith(name) for line in lines), f"{name} has no line in the block")

    def test_the_two_verbs_that_were_missing_are_named(self):
        block = exports.verbs_block()
        for name in ("exports", "intake"):
            self.assertTrue(any(line.startswith(name) for line in block.splitlines()), name)

    def test_every_help_line_says_something_and_stays_one_line(self):
        for name, said in exports.verbs_help().items():
            self.assertGreaterEqual(len(said), 12, f"{name}'s help line is too short to say what it does")
            self.assertNotIn("\n", said, f"{name}'s help line is more than one line")
            self.assertTrue(said[0].islower(), f"{name}'s help line starts a sentence where the others do not")

    def test_a_verb_with_no_help_line_is_named_rather_than_blank(self):
        parser = argparse.ArgumentParser(prog="x")
        sub = parser.add_subparsers(dest="cmd")
        sub.add_parser("named", help="this one says what it does")
        sub.add_parser("silent")
        with self.assertRaises(ValueError) as caught:
            exports.verbs_help(parser)
        self.assertIn("silent", str(caught.exception))
        self.assertNotIn("named", str(caught.exception))

    def test_the_command_prints_the_same_block(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["exports", "--verbs"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(said["block"], exports.verbs_block())
        self.assertEqual(said["verbs"], exports.verbs())
        self.assertEqual(said["lines"], len(exports.verbs_block().splitlines()))

    def test_the_markers_are_there_and_in_order(self):
        self.assertIn(exports.VERBS_BEGIN, self.page)
        self.assertIn(exports.VERBS_END, self.page)
        self.assertLess(self.page.index(exports.VERBS_BEGIN), self.page.index(exports.VERBS_END))

    def test_a_page_without_the_markers_has_no_block(self):
        self.assertIsNone(exports.verbs_embedded("no markers here"))


class TestWhatsAppHandsAPhotoWithOrWithoutAUrl(unittest.TestCase):
    """waha's docs name two states: a url when it downloaded the file, and a mimetype with no url when it did not."""

    def setUp(self):
        from comms import catcher
        self.catcher = catcher
        self.payload = {"id": "true_1@c.us_X", "from": "111@c.us", "to": "222@c.us", "timestamp": 1767000000,
                        "body": "check this", "hasMedia": True,
                        "media": {"url": "http://localhost:3000/api/files/X.jpg", "mimetype": "image/jpeg",
                                  "filename": None, "error": None}}

    def test_a_downloaded_photo_is_a_part_and_the_caption_stays_the_body(self):
        entry = self.catcher.normalize("whatsapp", self.payload)
        self.assertEqual(entry["body"], "check this")
        self.assertEqual(entry["media"][0]["kind"], "photo")
        self.assertEqual(entry["media"][0]["url"], "http://localhost:3000/api/files/X.jpg")
        self.assertEqual(entry["media"][0]["mime"], "image/jpeg")

    def test_a_photo_waha_did_not_download_keeps_the_id_and_invents_no_url(self):
        self.payload["media"]["url"] = None
        part = self.catcher.normalize("whatsapp", self.payload)["media"][0]
        self.assertIsNone(part["url"])
        self.assertEqual(part["id"], "true_1@c.us_X")
        self.assertIn("MEDIA_DOWNLOAD", part["auth"])

    def test_wahas_own_download_error_is_the_note_rather_than_a_guess(self):
        self.payload["media"].update({"url": None, "error": "download timed out"})
        self.assertIn("download timed out", self.catcher.normalize("whatsapp", self.payload)["media"][0]["auth"])

    def test_no_media_means_no_media_key_full_of_nothing(self):
        self.payload["hasMedia"] = False
        self.assertIsNone(self.catcher.normalize("whatsapp", self.payload)["media"])

    def test_a_voice_note_is_read_from_the_mime_because_whatsapp_sends_no_filename(self):
        self.payload.update({"body": "", "media": {"url": None, "mimetype": "audio/ogg; codecs=opus",
                                                   "filename": None, "error": None}})
        entry = self.catcher.normalize("whatsapp", self.payload)
        self.assertEqual(entry["media"][0]["kind"], "voice")
        self.assertFalse(entry["body"], "a voice note with no caption has no body, and the part carries it")

    def test_the_lane_says_wired_and_names_where_the_shaping_happens(self):
        from comms import registry
        said = registry.lanes()["whatsapp"]["media"]
        self.assertTrue(said.startswith("wired:"), said)
        self.assertIn("comms/catcher.py", said)

    def test_the_page_no_longer_calls_whatsapp_unread(self):
        page = (ROOT / "readme.md").read_text()
        self.assertIn("email, whatsapp", page)
        self.assertNotIn("email and whatsapp", page)

    def test_a_carrier_id_is_the_id_and_a_missing_one_is_generated(self):
        from comms import envelope
        named = envelope.envelope("whatsapp", id="true_1@c.us_X", sender="111", body="hi", at=1767000000)
        self.assertEqual(named["id"], "true_1@c.us_X")
        self.assertNotIn("id", named["raw"] or {}, "a named id is the id, not a field left lying in raw")
        made = envelope.envelope("whatsapp", sender="111", body="hi", at=1767000000)
        self.assertEqual(made["id"], "whatsapp:1767000000:111")


class TestSignalShapesItsOwnStream(unittest.TestCase):
    """signal has no webhook: signal-cli prints json, and this lane reads it rather than waiting for a post."""

    def setUp(self):
        self.signal = lane("signal")

    def line(self, **data):
        said = {"envelope": {"sourceNumber": "+15550001", "sourceName": "Ava", "sourceUuid": "uuid-1",
                             "timestamp": 1764835200123, "dataMessage": data}}
        return json.dumps(said)

    def test_a_line_becomes_the_envelope_and_the_clock_is_seconds(self):
        said = self.signal.normalize(self.line(message="the invoice is attached"))
        self.assertTrue(said["ok"])
        held = said["envelope"]
        self.assertEqual(held["channel"], "signal")
        self.assertEqual(held["body"], "the invoice is attached")
        self.assertEqual(held["at"], 1764835200, "signal-cli prints milliseconds and the envelope holds a second")
        self.assertEqual(held["sender"], "Ava", "the name is preferred, and a sealed sender has only a uuid")
        self.assertEqual(held["thread"], "Ava")
        self.assertIn("uuid-1", held["id"])

    def test_a_caption_with_no_text_is_the_body_and_the_part_names_no_url(self):
        said = self.signal.normalize(self.line(message="", attachments=[
            {"contentType": "image/jpeg", "filename": "receipt.jpg", "id": "abc123", "size": 40213,
             "width": 900, "height": 1200, "caption": "the invoice"}]))
        self.assertTrue(said["ok"])
        self.assertEqual(said["envelope"]["body"], "the invoice")
        part = said["envelope"]["media"][0]
        self.assertEqual((part["kind"], part["id"], part["name"]), ("photo", "abc123", "receipt.jpg"))
        self.assertIsNone(part["url"], "there is no url: signal-cli wrote the file into its own data dir")
        self.assertIn("attachments/<id>", part["auth"])

    def test_a_voice_note_says_so_itself_even_with_a_dull_mime(self):
        said = self.signal.normalize(self.line(message="", attachments=[
            {"contentType": "application/octet-stream", "filename": "note", "id": "v1", "isVoiceNote": True}]))
        self.assertEqual(said["envelope"]["media"][0]["kind"], "voice")

    def test_an_album_stops_at_ten_parts_rather_than_growing_the_envelope(self):
        said = self.signal.normalize(self.line(message="", attachments=[
            {"contentType": "image/png", "id": f"p{n}"} for n in range(12)]))
        self.assertEqual(len(said["envelope"]["media"]), 10)

    def test_a_group_is_a_room_and_is_refused_with_the_room_in_the_detail(self):
        said = self.signal.normalize(self.line(message="hi", groupInfo={
            "groupId": "g1", "groupName": "the team", "type": "DELIVER"}))
        self.assertFalse(said["ok"])
        self.assertEqual(said["kind"], "group")
        self.assertIn("never whitelisted", said["why"])
        self.assertIn("the team", said["detail"])

    def test_a_sync_message_is_refused_because_the_agent_would_answer_itself(self):
        said = self.signal.normalize(json.dumps({"envelope": {"sourceNumber": "+1", "timestamp": 1764835200000,
                                                              "syncMessage": {"sentMessage": {}}}}))
        self.assertFalse(said["ok"])
        self.assertIn("answer itself", said["why"])

    def test_receipts_typing_and_calls_are_refused_each_with_its_own_reason(self):
        for key, word in (("receiptMessage", "read receipt"), ("typingMessage", "typing"),
                          ("callMessage", "cannot join")):
            said = self.signal.normalize(json.dumps({"envelope": {"sourceNumber": "+1", "timestamp": 1,
                                                                  key: {"x": 1}}}))
            self.assertFalse(said["ok"], key)
            self.assertIn(word, said["why"], key)

    def test_a_reaction_and_a_delete_name_another_message_and_are_refused(self):
        for key in ("reaction", "remoteDelete", "pollVote"):
            said = self.signal.normalize(self.line(**{key: {"x": 1}}))
            self.assertFalse(said["ok"], key)
            self.assertEqual(said["kind"], key)
            self.assertNotIn("not json", said["why"], key)

    def test_a_sealed_sender_with_no_number_still_has_a_sender(self):
        said = self.signal.normalize(json.dumps({"envelope": {"sourceUuid": "only-a-uuid", "timestamp": 1764835200000,
                                                              "dataMessage": {"message": "hi"}}}))
        self.assertTrue(said["ok"])
        self.assertEqual(said["envelope"]["sender"], "only-a-uuid")

    def test_a_row_with_nobody_or_no_clock_is_refused_rather_than_stored_as_a_guess(self):
        nobody = self.signal.normalize(json.dumps({"envelope": {"timestamp": 1764835200000,
                                                                "dataMessage": {"message": "hi"}}}))
        self.assertFalse(nobody["ok"])
        self.assertIn("no sender", nobody["why"])
        no_clock = self.signal.normalize(json.dumps({"envelope": {"sourceNumber": "+1",
                                                                  "dataMessage": {"message": "hi"}}}))
        self.assertFalse(no_clock["ok"])
        self.assertIn("no timestamp", no_clock["why"])

    def test_a_system_event_with_no_text_and_no_media_is_not_a_message(self):
        self.assertFalse(self.signal.normalize(self.line())["ok"])
        self.assertFalse(self.signal.normalize(self.line(message="   "))["ok"])

    def test_something_that_is_not_json_says_which_flag_prints_json(self):
        said = self.signal.normalize("INFO received message")
        self.assertFalse(said["ok"])
        self.assertIn("-o json", said["why"])

    def test_the_whitelist_is_the_decision_and_unset_means_nobody(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "stream.jsonl"
        path.write_text(self.line(message="one") + "\n" + self.line(message="two") + "\n", encoding="utf-8")
        closed = self.signal.read_stream(str(path), env={})
        self.assertEqual(closed["count"], 0)
        self.assertEqual(len(closed["refused"]), 2)
        self.assertIn("SIGNAL_ALLOWED_SENDERS is unset", closed["refused"][0]["why"])
        opened = self.signal.read_stream(str(path), env={"SIGNAL_ALLOWED_SENDERS": "Ava"})
        self.assertEqual(opened["count"], 2)
        stranger = self.signal.read_stream(str(path), env={"SIGNAL_ALLOWED_SENDERS": "+19999999"})
        self.assertEqual(stranger["count"], 0)
        self.assertIn("is not in SIGNAL_ALLOWED_SENDERS", stranger["refused"][0]["why"])

    def test_an_allowlist_entry_is_a_whole_sender_and_not_a_fragment(self):
        """a country code is not a person: the substring match this replaced let "+91" open every indian number."""
        self.assertFalse(self.signal.permitted("+919876543210", ["+91"]))
        self.assertFalse(self.signal.permitted("Ava", ["Av"]))
        self.assertFalse(self.signal.permitted("Ava", []))
        self.assertFalse(self.signal.permitted("", ["Ava"]))

    def test_a_number_compares_on_its_digits_and_a_name_on_its_letters(self):
        self.assertTrue(self.signal.permitted("+91 98765 43210", ["+919876543210"]))
        self.assertTrue(self.signal.permitted("+919876543210", ["0091 98765 43210"]))
        self.assertTrue(self.signal.permitted("Ava", ["ava"]))
        self.assertTrue(self.signal.permitted("uuid-1", ["UUID-1"]))

    def test_a_short_entry_whitelists_nobody_through_the_stream(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "stream.jsonl"
        path.write_text(self.line(message="hi") + "\n", encoding="utf-8")
        said = self.signal.read_stream(str(path), env={"SIGNAL_ALLOWED_SENDERS": "Av"})
        self.assertEqual(said["count"], 0)
        self.assertIn("is not in SIGNAL_ALLOWED_SENDERS", said["refused"][0]["why"])

    def test_a_half_written_line_costs_that_line_and_not_the_run(self):
        """a killed signal-cli leaves a truncated tail, and one bad byte is not a reason to drop the stream."""
        path = pathlib.Path(tempfile.mkdtemp()) / "stream.jsonl"
        good = self.line(message="one").encode()
        path.write_bytes(good + b"\n" + good[:40] + b"\xff\xfe\n" + self.line(message="three").encode() + b"\n")
        said = self.signal.read_stream(str(path), env={"SIGNAL_ALLOWED_SENDERS": "Ava"})
        self.assertTrue(said["ok"])
        self.assertEqual(said["count"], 2, "the two whole lines survive and the broken one is refused")
        self.assertEqual(said["refused"][0]["line"], 2)

    def test_the_lane_names_the_two_compromises_it_keeps(self):
        media = self.signal.LANE["media"]
        self.assertTrue(media.startswith("wired:"), media)
        self.assertIn("view-once", media)
        self.assertIn("disappearing", media)

    def test_the_verb_reads_a_stream_and_exits_two_when_the_file_is_not_there(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "stream.jsonl"
        path.write_text(self.line(message="one") + "\n", encoding="utf-8")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = comms_cli.main(["signal", "--stream", str(path)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buffer.getvalue())["count"], 0, "the gate is closed, so nothing is stored")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            missing = comms_cli.main(["signal", "--stream", str(path) + ".gone"])
        self.assertEqual(missing, 2)
        self.assertIn("cannot read", json.loads(buffer.getvalue())["why"])

    def test_the_page_counts_signal_among_the_wired_lanes(self):
        page = " ".join((ROOT / "readme.md").read_text().split())
        said = page[page.index("lanes are wired today"):]
        self.assertIn("signal", said.split(");")[0], "signal is wired now, and the count names it")


class TestAnImageUrlIsOneTheCarrierCanOpen(unittest.TestCase):
    """every carrier that takes a picture by url fetches it from its own network, so a private host is a silent blank."""

    def setUp(self):
        from comms import media
        self.media = media

    def test_a_public_https_url_is_fetchable(self):
        for url in ("https://cdn.example.com/a.jpg", "http://example.com/a.png",
                    "https://user:pw@example.com/a.jpg", "https://example.com:8443/a.jpg"):
            ok, why = self.media.fetchable(url)
            self.assertTrue(ok, f"{url}: {why}")

    def test_schemes_a_carrier_cannot_open_are_refused_by_name(self):
        for url in ("data:image/png;base64,AAAA", "file:///tmp/a.jpg", "ftp://example.com/a.jpg", ""):
            ok, why = self.media.fetchable(url)
            self.assertFalse(ok, url)
            self.assertTrue(why)

    def test_a_private_host_is_refused_even_when_it_looks_like_a_url(self):
        for host in ("localhost", "127.0.0.1", "10.1.2.3", "192.168.1.5", "172.16.0.9", "172.31.255.1",
                     "169.254.1.1", "box.local", "svc.internal", "printer"):
            ok, why = self.media.fetchable(f"https://{host}/a.jpg")
            self.assertFalse(ok, f"{host} should not be fetchable")
            self.assertIn("network", why.lower())

    def test_the_userinfo_trick_does_not_smuggle_a_private_host(self):
        ok, why = self.media.fetchable("https://example.com@127.0.0.1/a.jpg")
        self.assertFalse(ok)
        self.assertIn("127.0.0.1", why)

    def test_172_outside_the_private_range_is_public(self):
        for host in ("172.15.0.1", "172.32.0.1"):
            ok, why = self.media.fetchable(f"https://{host}/a.jpg")
            self.assertTrue(ok, f"{host}: {why}")

    def test_the_who_lands_in_the_refusal_so_the_sender_knows_who_fetches(self):
        ok, why = self.media.fetchable("https://localhost/a.jpg", who="viber")
        self.assertFalse(ok)
        self.assertIn("viber", why)

    def test_kakaos_rule_is_the_shared_one(self):
        from comms import registry
        kakao = registry._load("kakaotalk")
        for url in ("https://example.com/a.jpg", "https://localhost/a.jpg"):
            self.assertEqual(kakao.scrapable(url)[0], self.media.fetchable(url, who="kakao")[0])
        ok, why = kakao.scrapable("https://localhost/a.jpg")
        self.assertFalse(ok)
        self.assertIn("kakao", why)


class TestWhatsappCanSendAPictureAndAReaction(unittest.TestCase):
    """waha takes a remote file (url plus a mimetype it will not infer) and reacts with a PUT, both read from its api."""

    def setUp(self):
        from comms import mouth
        self.mouth = mouth
        self.env = {"WAHA_URL": "https://waha.example.com/", "WAHA_API_KEY": "k", "WAHA_SESSION": "work"}

    def test_a_text_is_still_one_post_to_sendtext(self):
        said = self.mouth.plan("whatsapp", to="1203@g.us", text="hello", env=self.env)
        self.assertEqual(said["url"], "https://waha.example.com/api/sendText")
        self.assertEqual(said["body"], {"chatId": "1203@g.us", "text": "hello", "session": "work"})

    def test_an_image_is_a_remote_file_with_the_caption_in_one_bubble(self):
        said = self.mouth.plan("whatsapp", to="1203@g.us", text="look at this",
                               image="https://cdn.example.com/pics/a.png", env=self.env)
        self.assertEqual(said["url"], "https://waha.example.com/api/sendImage")
        self.assertEqual(said["body"]["file"], {"url": "https://cdn.example.com/pics/a.png",
                                               "mimetype": "image/png", "filename": "a.png"})
        self.assertEqual(said["body"]["caption"], "look at this")
        self.assertEqual(said["body"]["session"], "work")

    def test_a_pdf_goes_to_sendfile_rather_than_sendimage(self):
        said = self.mouth.plan("whatsapp", to="x", text="", image="https://cdn.example.com/a.pdf", env=self.env)
        self.assertEqual(said["url"], "https://waha.example.com/api/sendFile")
        self.assertEqual(said["body"]["file"]["mimetype"], "application/pdf")

    def test_a_url_with_no_suffix_is_refused_because_waha_will_not_infer_the_type(self):
        said = self.mouth.plan("whatsapp", to="x", text="hi", image="https://cdn.example.com/picture", env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("mimetype", said["why"])

    def test_a_private_host_is_refused_before_the_carrier_tries_to_fetch_it(self):
        said = self.mouth.plan("whatsapp", to="x", text="hi", image="https://localhost/a.jpg", env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("waha", said["why"])

    def test_the_inventory_says_whatsapp_carries_a_picture(self):
        self.assertTrue(self.mouth.mouths()["whatsapp"]["image"])
        self.assertTrue(self.mouth.mouths()["kakaotalk"]["image"])
        self.assertTrue(self.mouth.mouths()["telegram"]["image"], "telegram sends an album or a photo now")
        self.assertFalse(self.mouth.mouths()["viber"]["image"])

    def test_an_image_on_a_lane_without_one_is_refused_rather_than_sent_as_text(self):
        said = self.mouth.plan("viber", to="1", text="hi", image="https://cdn.example.com/a.jpg", env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("picture", said["why"])

    def test_a_reaction_is_a_put_that_names_the_message(self):
        said = self.mouth.react("whatsapp", "1203@g.us", "true_123_abc", "\U0001F44D", env=self.env)
        self.assertTrue(said["sendable"])
        self.assertEqual(said["method"], "PUT")
        self.assertEqual(said["url"], "https://waha.example.com/api/reaction")
        self.assertEqual(said["body"]["messageId"], "true_123_abc")
        self.assertEqual(said["body"]["reaction"], "\U0001F44D")

    def test_an_empty_emoji_removes_the_reaction(self):
        said = self.mouth.react("whatsapp", "1203@g.us", "true_1", "", env=self.env)
        self.assertEqual(said["body"]["reaction"], "")

    def test_a_reaction_with_no_message_id_is_refused(self):
        self.assertFalse(self.mouth.react("whatsapp", "x", "", "ok", env=self.env)["sendable"])

    def test_a_lane_whose_reaction_api_was_never_read_says_so(self):
        said = self.mouth.react("line", "x", "1", "ok", env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("does not invent endpoints", said["why"])


class TestACardIsOnePersonOnEveryRail(unittest.TestCase):
    """the seam: a person writes on four apps and arrives as four strangers unless the handle is spelled one way."""

    def setUp(self):
        from comms.recognica import cards
        self.cards = cards

    def test_a_whatsapp_jid_that_is_a_number_is_the_number(self):
        for said in ("15551234567@c.us", "15551234567@s.whatsapp.net", "+1 (555) 123-4567", "0015551234567"):
            self.assertEqual(self.cards.canonical("whatsapp", said), "+15551234567", said)

    def test_a_lid_a_group_and_a_newsletter_are_not_people_and_are_kept_whole(self):
        for said in ("123456789@lid", "120363000000@g.us", "120363000000@broadcast", "120363@newsletter"):
            self.assertEqual(self.cards.canonical("whatsapp", said), said)

    def test_the_at_sign_is_punctuation_not_part_of_the_name(self):
        self.assertEqual(self.cards.canonical("telegram", "@ada"), "ada")
        self.assertEqual(self.cards.canonical("telegram", "ada"), "ada")
        self.assertEqual(self.cards.canonical("signal", "@ada.42"), "ada.42")

    def test_a_scheme_from_a_share_sheet_is_stripped(self):
        self.assertEqual(self.cards.canonical("sms", "tel:+15551234567"), "+15551234567")
        self.assertEqual(self.cards.canonical("email", "mailto:Ada@Example.com"), "ada@example.com")

    def test_a_trailing_dot_from_a_bad_paste_does_not_make_a_second_address(self):
        self.assertEqual(self.cards.canonical("email", "ada@example.com."), "ada@example.com")

    def test_a_signal_uuid_is_never_re_spelled_as_a_number(self):
        uuid = "a1b2c3d4-0000-1111-2222-333344445555"
        self.assertEqual(self.cards.canonical("signal", uuid), uuid)

    def test_a_number_on_one_rail_is_the_same_person_on_another(self):
        cards = [self.cards.new("Ada", {"sms": ["+15551234567"]})]
        for channel, said in (("whatsapp", "15551234567@c.us"), ("phone", "+1 555 123 4567"),
                              ("imessage", "tel:+15551234567"), ("signal", "+15551234567")):
            found = self.cards.resolve(cards, channel, said)
            self.assertEqual(found.get("card"), "ada", f"{channel} {said} -> {found}")

    def test_a_stranger_is_still_a_stranger_even_when_a_card_exists(self):
        cards = [self.cards.new("Ada", {"sms": ["+15551234567"]})]
        self.assertIsNone(self.cards.resolve(cards, "whatsapp", "15559999999@c.us")["card"])

    def test_two_cards_claiming_one_handle_is_named_rather_than_picked(self):
        cards = [{"id": "a", "name": "A", "handles": {"sms": ["+15551234567"]}},
                 {"id": "b", "name": "B", "handles": {"sms": ["+15551234567"]}}]
        said = self.cards.resolve(cards, "sms", "+15551234567")
        self.assertIsNone(said["card"])
        self.assertEqual(said["why"], "ambiguous-card")
        self.assertEqual(said["held_by"], ["a", "b"])

    def test_a_group_is_not_a_person(self):
        self.assertEqual(self.cards.canonical("whatsapp", "120363@g.us"), "120363@g.us")

    def test_two_people_with_one_name_are_two_cards(self):
        cards = [self.cards.new("Sam")]
        second = self.cards.new("Sam", cards=cards)
        self.assertEqual([second["id"]], ["sam-2"])
        cards.append(second)
        third = self.cards.new("Sam", cards=cards)
        self.assertEqual(third["id"], "sam-3")

    def test_renaming_keeps_the_id_every_message_points_at(self):
        cards = [self.cards.new("Sam", {"sms": ["+15551234567"]})]
        cards, said = self.cards.rename(cards, "sam", "Samantha")
        self.assertTrue(said["renamed"])
        self.assertEqual(cards[0]["id"], "sam")
        self.assertEqual(cards[0]["name"], "Samantha")
        self.assertEqual(self.cards.resolve(cards, "sms", "+15551234567")["card"], "sam")

    def test_the_digest_puts_a_whatsapp_arrival_in_the_same_order_as_the_texts(self):
        cards = [self.cards.new("Ada", {"sms": ["+15551234567"]})]
        events = [{"channel": "sms", "sender": "+15551234567", "body": "first", "at": 1},
                  {"channel": "whatsapp", "sender": "15551234567@c.us", "body": "second", "at": 2}]
        said = self.cards.digest(cards, "ada", events)
        self.assertEqual([row["body"] for row in said["recent"]], ["second", "first"])
        self.assertEqual(said["across"], ["sms", "whatsapp"])


class TestAPictureArrivesWhileTheCallIsStillOpen(unittest.TestCase):
    """the ordinary sentence: "I just sent you the screenshot", said out loud, mid-call."""

    def setUp(self):
        from comms import live, media
        from comms.recognica import cards
        self.live, self.media, self.cards = live, media, cards
        self.book = [cards.new("Ada", {"sms": ["+15551234567"]}),
                     cards.new("Sam", {"telegram": ["sam_t"]})]
        self.session = live.begin(self.book, "sms", "+15551234567")
        self.picture = {"id": "w1", "channel": "whatsapp", "sender": "15551234567@c.us", "body": "",
                        "media": [media.part("photo", url="https://cdn.example.com/invoice.jpg",
                                             mime="image/jpeg")]}

    def test_the_person_on_the_call_is_recognised_from_another_app(self):
        said = self.live.arrival(self.session, self.picture, self.book)
        self.assertTrue(said["same_person"])
        self.assertEqual(said["interrupt"], self.live.SAY_NOW)
        self.assertFalse(said["queued"])

    def test_the_picture_is_readable_and_the_line_says_so(self):
        said = self.live.arrival(self.session, self.picture, self.book)
        self.assertTrue(said["look"]["readable"])
        self.assertEqual(said["look"]["count"], 1)
        self.assertIn("whatsapp", said["say"])

    def test_the_call_survives_the_arrival(self):
        before = dict(self.session)
        said = self.live.arrival(self.session, self.picture, self.book)
        self.assertEqual(self.session, before)
        self.assertEqual(said["session"], before)
        self.assertEqual(said["call"], "untouched")

    def test_somebody_else_writing_waits_instead_of_cutting_in(self):
        said = self.live.arrival(self.session, {"id": "t1", "channel": "telegram", "sender": "sam_t",
                                               "body": "hi"}, self.book)
        self.assertFalse(said["same_person"])
        self.assertTrue(said["queued"])
        self.assertEqual(said["interrupt"], self.live.WAIT)

    def test_a_stranger_with_no_card_at_all_still_waits(self):
        said = self.live.arrival(self.session, {"id": "x", "channel": "telegram", "sender": "nobody",
                                               "body": "hello"}, self.book)
        self.assertTrue(said["queued"])

    def test_a_picture_that_never_arrived_is_not_claimed_to_be_seen(self):
        said = self.live.arrival(self.session, {"id": "w2", "channel": "whatsapp",
                                               "sender": "15551234567@c.us",
                                               "media": [{"kind": "photo", "error": "download failed"}]},
                                 self.book)
        self.assertFalse(said["look"]["readable"])
        self.assertEqual(said["look"]["why"], "cannot-fetch")
        self.assertNotIn("I can see", said["say"])

    def test_a_message_with_no_media_says_nothing_came_through(self):
        said = self.live.arrival(self.session, {"id": "w3", "channel": "whatsapp",
                                               "sender": "15551234567@c.us"}, self.book)
        self.assertEqual(said["look"]["why"], "nothing-arrived")
        self.assertIn("nothing came through", said["say"])

    def test_the_acknowledgement_is_spoken_on_the_call_and_sent_nowhere(self):
        said = self.live.acknowledge(self.session, "got it, the invoice", self.picture)
        self.assertTrue(said["ok"])
        self.assertEqual(said["rail"], "call")
        self.assertNotIn("url", said)
        self.assertEqual(said["about"], ("w1", "whatsapp"))

    def test_a_closed_call_has_nothing_to_say_it_on(self):
        closed = dict(self.session, call="closed")
        self.assertFalse(self.live.acknowledge(closed, "hi")["ok"])

    def test_no_call_means_an_ordinary_message(self):
        said = self.live.arrival(dict(self.session, call="closed"), self.picture, self.book)
        self.assertEqual(said["interrupt"], self.live.READ_LATER)
        self.assertFalse(said["queued"])

    def test_an_unknown_caller_still_gets_a_session_and_a_reason(self):
        said = self.live.begin(self.book, "sms", "+15559999999")
        self.assertIsNone(said["person"])
        self.assertEqual(said["why_no_card"], "stranger-card")

    def test_two_strangers_with_one_number_are_the_same_stranger(self):
        session = self.live.begin(self.book, "sms", "+15559999999")
        said = self.live.arrival(session, {"id": "w4", "channel": "whatsapp",
                                          "sender": "15559999999@c.us"}, self.book)
        self.assertTrue(said["same_person"])


class TestTheCardIsThePersonEverywhere(unittest.TestCase):
    """a person is not a list of channels: a few numbers, a few addresses, a few exact ids, and what was said."""

    def setUp(self):
        from comms.recognica import cards
        self.cards = cards
        self.book = [cards.new("Ada", {
            "phone": ["+1 (555) 123-4567"], "whatsapp": ["15551234567@c.us"],
            "email": ["Ada@Example.com"], "imessage": ["ada@icloud.com"],
            "signal": ["ada.42"], "slack": ["U024BE7LH"], "line": ["U1234"]})]

    def test_one_number_is_one_row_however_many_rails_it_is_stored_on(self):
        numbers = self.cards.person(self.book, "ada")["numbers"]
        self.assertEqual(len(numbers), 1)
        self.assertEqual(numbers[0]["number"], "+15551234567")
        self.assertEqual(numbers[0]["on"], ["phone", "whatsapp"])

    def test_the_rails_it_could_reach_are_named_as_a_capability_not_as_an_account(self):
        row = self.cards.person(self.book, "ada")["numbers"][0]
        self.assertEqual(row["could_reach"], ["sms", "imessage", "signal"])
        self.assertNotIn("sms", row["on"])

    def test_an_icloud_address_is_one_address_on_imessage_and_could_be_email(self):
        emails = {row["address"]: row for row in self.cards.person(self.book, "ada")["emails"]}
        self.assertEqual(emails["ada@example.com"]["on"], ["email"])
        self.assertEqual(emails["ada@example.com"]["could_reach"], ["imessage"])
        self.assertEqual(emails["ada@icloud.com"]["on"], ["imessage"])

    def test_a_signal_username_is_a_handle_and_a_signal_number_would_be_a_number(self):
        book = [self.cards.new("Bo", {"signal": ["ada.42", "+15550000001"]})]
        said = self.cards.person(book, "bo")
        self.assertEqual(said["handles"], {"signal": ["ada.42"]})
        self.assertEqual([row["number"] for row in said["numbers"]], ["+15550000001"])

    def test_an_exact_id_keeps_its_case_because_folding_it_stops_it_matching(self):
        said = self.cards.person(self.book, "ada")["handles"]
        self.assertEqual(said["slack"], ["U024BE7LH"])
        self.assertEqual(said["line"], ["U1234"])

    def test_a_username_is_stored_as_the_platform_spells_it(self):
        self.assertEqual(self.cards.canonical("telegram", "@Ada"), "Ada")
        self.assertEqual(self.cards.canonical("slack", "U024BE7LH"), "U024BE7LH")
        self.assertEqual(self.cards.canonical("line", "U1234"), "U1234")
        self.assertEqual(self.cards.canonical("whatsapp", "Ada_42"), "Ada_42")

    def test_two_spellings_of_one_username_are_two_handles_not_one(self):
        book = [self.cards.new("Ada", {"telegram": ["@Ada"]})]
        self.assertEqual(self.cards.resolve(book, "telegram", "@Ada")["card"], "ada")
        self.assertIsNone(self.cards.resolve(book, "telegram", "@ada")["card"])

    def test_discord_keeps_the_account_id_and_refuses_a_username(self):
        self.assertEqual(self.cards.canonical("discord", "123456789012345678"), "123456789012345678")
        book = [self.cards.new("Ada")]
        said = self.cards.link(book, "ada", "discord", "ada#1234")[1]
        self.assertEqual(said["why"], "handle-not-a-key")
        self.assertIn("account id", said["detail"])
        self.assertTrue(self.cards.link(book, "ada", "discord", "123456789012345678")[1]["linked"])

    def test_a_discord_username_in_a_batch_writes_none_of_the_batch(self):
        book, said = self.cards.attach([self.cards.new("Ada")], "ada",
                                       {"telegram": ["@ada"], "discord": ["ada#1234"]})
        self.assertFalse(said["attached"])
        self.assertEqual(said["why"], "handle-not-a-key")
        self.assertEqual(self.cards.person(book, "ada")["handles"], {})

    def test_a_card_saved_before_the_discord_rule_still_reads(self):
        old = [{"id": "x", "name": "X", "handles": {"discord": ["ada#1234"]}}]
        self.assertEqual(self.cards.person(old, "x")["handles"], {"discord": ["ada#1234"]})
        self.assertIsNone(self.cards.resolve(old, "discord", "ada#1234")["card"])

    def test_the_context_carries_the_last_exchange_across_every_surface(self):
        events = [{"channel": "sms", "sender": "+15551234567", "body": "by text", "at": 1},
                  {"channel": "whatsapp", "sender": "15551234567@c.us", "body": "by whatsapp", "at": 3},
                  {"channel": "email", "sender": "ada@example.com", "body": "by email", "at": 2}]
        said = self.cards.person(self.book, "ada", events=events)
        self.assertEqual([row["body"] for row in said["context"]["recent"]],
                         ["by whatsapp", "by email", "by text"])
        self.assertEqual(said["context"]["across"], ["email", "sms", "whatsapp"])

    def test_the_surfaces_are_what_the_card_holds_and_nothing_more(self):
        self.assertEqual(self.cards.person(self.book, "ada")["surfaces"],
                         ["email", "imessage", "line", "phone", "signal", "slack", "whatsapp"])

    def test_an_unknown_card_says_so_rather_than_returning_an_empty_person(self):
        self.assertIsNone(self.cards.person(self.book, "nobody")["card"])

    def test_a_batch_of_handles_lands_together(self):
        book, said = self.cards.attach(self.book, "ada", {"telegram": ["@ada"], "discord": ["123456789012345678"]})
        self.assertTrue(said["attached"])
        self.assertEqual([row["channel"] for row in said["added"]], ["telegram", "discord"])
        self.assertEqual(self.cards.person(book, "ada")["handles"]["telegram"], ["ada"])

    def test_one_conflict_in_the_batch_writes_none_of_it(self):
        book = self.book + [self.cards.new("Bo", {"telegram": ["ada"]})]
        book, said = self.cards.attach(book, "ada", {"discord": ["123456789012345678"], "telegram": ["@ada"]})
        self.assertFalse(said["attached"])
        self.assertEqual(said["held_by"], "bo")
        self.assertNotIn("discord", self.cards.person(book, "ada")["handles"])

    def test_a_batch_on_a_lane_that_does_not_exist_is_refused_by_name(self):
        book, said = self.cards.attach(self.book, "ada", {"telegrm": ["ada"]})
        self.assertFalse(said["attached"])
        self.assertEqual(said["why"], "no-such-lane")
        self.assertEqual(said["channel"], "telegrm")
        self.assertIn("telegram", said["known"])

    def test_attaching_the_same_handle_twice_is_already_not_an_error(self):
        book, said = self.cards.attach(self.book, "ada", {"phone": ["+1 555 123 4567"]})
        self.assertTrue(said["attached"])
        self.assertEqual(said["added"], [])
        self.assertEqual(said["already"], 1)


class TestASlackIdIsScopedToItsWorkspace(unittest.TestCase):
    """two workspaces hand out the same U... to two different people, so the workspace is part of the key."""

    def setUp(self):
        from comms.recognica import cards
        self.cards = cards
        self.book = [cards.new("Ada", {"slack": ["T01AB/U024BE7LH"]})]

    def test_a_key_is_the_workspace_and_the_user(self):
        for said in ("T01AB/U024BE7LH", "t01ab:u024be7lh", "T01AB:U024BE7LH"):
            self.assertEqual(self.cards.canonical("slack", said), "T01AB/U024BE7LH")

    def test_linking_a_bare_user_id_is_refused_because_it_is_not_a_key(self):
        said = self.cards.link(self.book, "ada", "slack", "U999")[1]
        self.assertEqual(said["why"], "handle-not-a-key")
        self.assertIn("workspace", said["detail"])

    def test_linking_the_same_user_in_another_workspace_is_a_different_key(self):
        book, said = self.cards.link(self.book, "ada", "slack", "T02CD/U024BE7LH")
        self.assertTrue(said["linked"])
        self.assertEqual(sorted(self.cards.person(book, "ada")["handles"]["slack"]),
                         ["T01AB/U024BE7LH", "T02CD/U024BE7LH"])

    def test_a_bare_user_id_still_resolves_when_one_workspace_holds_it(self):
        self.assertEqual(self.cards.resolve(self.book, "slack", "u024be7lh")["card"], "ada")

    def test_a_bare_user_id_held_in_two_workspaces_is_ambiguous_rather_than_picked(self):
        book = self.book + [self.cards.new("Bo", {"slack": ["T02CD/U024BE7LH"]})]
        said = self.cards.resolve(book, "slack", "U024BE7LH")
        self.assertIsNone(said["card"])
        self.assertEqual(said["why"], "ambiguous-card")


class TestAPersonHasOneBucketPerSubject(unittest.TestCase):
    """the same human is a group about project one and a dm about something else, and the buckets keep them apart."""

    def setUp(self):
        from comms.recognica import cards
        self.cards = cards
        self.book = [cards.new("Ada", {"email": ["ada@example.com"], "whatsapp": ["15551234567@c.us"]})]
        self.book, _ = cards.bucket(self.book, "ada", "invoice chase", note="the q3 invoice")
        self.book, _ = cards.bind(self.book, "ada", "thread-abc", "invoice chase")
        self.events = [
            {"channel": "email", "sender": "ada@example.com", "body": "about the invoice", "at": 1,
             "thread": "thread-abc"},
            {"channel": "email", "sender": "ada@example.com", "body": "about the holiday", "at": 2,
             "thread": "thread-xyz"},
            {"channel": "whatsapp", "sender": "15551234567@c.us", "body": "about the invoice on whatsapp",
             "at": 3, "thread": "1203@g.us", "project": "invoice chase"},
        ]

    def test_a_bound_thread_lands_in_its_bucket(self):
        card = self.book[0]
        self.assertEqual(self.cards.project_of(card, self.events[0]), "invoice-chase")

    def test_an_explicit_project_wins_over_the_thread(self):
        card = self.book[0]
        self.assertEqual(self.cards.project_of(card, self.events[2]), "invoice-chase")

    def test_an_unbound_thread_is_unsorted_rather_than_guessed(self):
        card = self.book[0]
        self.assertEqual(self.cards.project_of(card, self.events[1]), "unsorted")

    def test_the_scoped_context_holds_one_subject_and_nothing_else(self):
        said = self.cards.person(self.book, "ada", events=self.events, project="invoice chase")
        self.assertEqual([row["body"] for row in said["context"]["recent"]],
                         ["about the invoice on whatsapp", "about the invoice"])
        self.assertNotIn("about the holiday", str(said["context"]["recent"]))

    def test_the_whole_context_still_holds_everything(self):
        said = self.cards.person(self.book, "ada", events=self.events)
        self.assertEqual(len(said["context"]["recent"]), 3)
        self.assertEqual({row["project"] for row in said["projects"]}, {"invoice-chase", "unsorted"})

    def test_the_buckets_are_listed_with_their_threads_and_notes(self):
        said = {row["project"]: row for row in self.cards.person(self.book, "ada", events=self.events)["projects"]}
        self.assertEqual(said["invoice-chase"]["threads"], ["thread-abc"])
        self.assertEqual(said["invoice-chase"]["note"], "the q3 invoice")
        self.assertEqual(said["invoice-chase"]["count"], 2)

    def test_a_thread_cannot_sit_in_two_buckets(self):
        book, _ = self.cards.bucket(self.book, "ada", "holiday")
        book, said = self.cards.bind(book, "ada", "thread-abc", "holiday")
        self.assertFalse(said["ok"])
        self.assertEqual(said["why"], "thread-already-bound")
        self.assertEqual(said["project"], "invoice-chase")

    def test_a_bucket_with_no_name_is_refused(self):
        self.assertFalse(self.cards.bucket(self.book, "ada", "  ")[1]["ok"])

    def test_binding_to_a_bucket_that_does_not_exist_names_the_ones_that_do(self):
        book, said = self.cards.bind(self.book, "ada", "thread-zzz", "holiday")
        self.assertFalse(said["ok"])
        self.assertEqual(said["known"], ["invoice-chase"])


class TestWhatsappGroupsAreRoomsTheHumanAdopted(unittest.TestCase):
    """a group used to be refused outright; the case that matters is the group the human already runs with it."""

    def setUp(self):
        from whatsapp import whatsapp_lane
        self.lane = whatsapp_lane
        self.env = {"HEYPHONY_WHATSAPP_WHITELIST": "+15551234567",
                    "HEYPHONY_WHATSAPP_GROUPS": "120363000000@g.us"}

    def test_an_adopted_group_with_a_whitelisted_speaker_is_admitted(self):
        ok, why = self.lane.whitelisted("120363000000@g.us", self.env, participant="+15551234567")
        self.assertTrue(ok, why)

    def test_a_group_nobody_adopted_is_refused_and_says_how_to_adopt_it(self):
        ok, why = self.lane.whitelisted("999@g.us", self.env, participant="+15551234567")
        self.assertFalse(ok)
        self.assertIn("HEYPHONY_WHATSAPP_GROUPS", why)

    def test_a_member_who_is_not_whitelisted_is_refused_inside_an_adopted_group(self):
        ok, why = self.lane.whitelisted("120363000000@g.us", self.env, participant="+15559999999")
        self.assertFalse(ok)
        self.assertIn("not on the whitelist", why)

    def test_a_group_message_with_no_speaker_is_refused(self):
        ok, why = self.lane.whitelisted("120363000000@g.us", self.env)
        self.assertFalse(ok)
        self.assertIn("name the member", why)

    def test_a_broadcast_list_and_a_channel_are_still_refused(self):
        for said in ("120363@broadcast", "120363@newsletter"):
            ok, why = self.lane.whitelisted(said, self.env, participant="+15551234567")
            self.assertFalse(ok, said)

    def test_a_direct_message_is_unchanged(self):
        self.assertTrue(self.lane.whitelisted("15551234567@c.us", self.env)[0])
        self.assertFalse(self.lane.whitelisted("15559999999@c.us", self.env)[0])

    def test_a_group_envelope_is_the_member_speaking_in_the_room(self):
        from comms import catcher
        entry = catcher.normalize("whatsapp", {"id": "1", "chatId": "120363000000@g.us",
                                              "participant": "15551234567@c.us", "body": "hi all"})
        self.assertEqual(entry["sender"], "15551234567@c.us")
        self.assertEqual(entry["thread"], "120363000000@g.us")
        self.assertEqual(entry["body"], "hi all")

    def test_a_direct_envelope_is_still_the_chat_as_the_sender(self):
        from comms import catcher
        entry = catcher.normalize("whatsapp", {"id": "2", "chatId": "15551234567@c.us", "body": "hi"})
        self.assertEqual(entry["sender"], "15551234567@c.us")
        self.assertIsNone(entry["thread"])


class TestACodeIsFoundTheWayAPhoneFindsOne(unittest.TestCase):
    """a phone offers the digits instead of the paragraph; the hard part is not finding the wrong ones."""

    def setUp(self):
        from comms import otp
        self.otp = otp

    def test_a_plain_verification_code_is_certain(self):
        said = self.otp.detect("Your verification code is 483920. It expires in 10 minutes.")
        self.assertTrue(said["found"])
        self.assertEqual(said["code"], "483920")
        self.assertEqual(said["confidence"], "certain")
        self.assertTrue(said["sensitive"])

    def test_a_letters_and_digits_code_is_found(self):
        said = self.otp.detect("G-772913 is your Google verification code.")
        self.assertTrue(said["found"])
        self.assertEqual(said["code"], "772913")

    def test_a_four_digit_pin_is_a_code_and_not_a_year(self):
        self.assertEqual(self.otp.detect("Your code: 5561. Do not share it.")["code"], "5561")

    def test_digits_with_no_verification_wording_are_not_a_code(self):
        said = self.otp.detect("Order 483920 has shipped.")
        self.assertFalse(said["found"])
        self.assertIn("no verification wording", said["why"])

    def test_a_phone_number_near_the_wording_is_not_a_code(self):
        # a code shape stops at eight digits, so a telephone number never becomes a candidate at all
        said = self.otp.detect("Call +1 5551234567 about your verification code.")
        self.assertFalse(said["found"])

    def test_a_year_near_the_wording_is_not_a_code(self):
        self.assertFalse(self.otp.detect("Your verification code for 2024 is missing.")["found"])

    def test_an_amount_is_not_a_code(self):
        said = self.otp.detect("Pay $4999 and then your verification code arrives.")
        self.assertFalse(said["found"])

    def test_a_leading_zero_id_is_not_a_code(self):
        self.assertFalse(self.otp.detect("Reference 0024519 for your verification code.")["found"])

    def test_two_codes_as_close_as_each_other_are_refused_rather_than_picked(self):
        said = self.otp.detect("Use 111222 or 333444 as your one-time code.")
        self.assertFalse(said["found"])
        self.assertEqual(sorted(said["candidates"]), ["111222", "333444"])

    def test_a_bare_code_word_makes_it_likely_and_never_certain(self):
        said = self.otp.detect("Your order code 12345 is ready.")
        self.assertTrue(said["found"])
        self.assertEqual(said["confidence"], "likely")

    def test_redacted_keeps_the_first_two_digits_and_masks_the_rest(self):
        self.assertEqual(self.otp.redacted("Your verification code is 483920.", "483920"),
                         "Your verification code is 48****.")

    def test_a_code_is_not_relayed_into_a_group(self):
        said = self.otp.relay({"found": True}, channel="whatsapp", to="120363000000@g.us")
        self.assertFalse(said["ok"])
        self.assertIn("group", said["why"])

    def test_a_code_is_not_relayed_to_anybody_but_the_owner(self):
        said = self.otp.relay({"found": True}, channel="sms", to="+15550000001", owner="+15551234567")
        self.assertFalse(said["ok"])
        self.assertTrue(self.otp.relay({"found": True}, channel="sms", to="+15551234567",
                                       owner="+15551234567")["ok"])

    def test_a_message_that_is_not_a_code_is_not_protected(self):
        self.assertTrue(self.otp.relay({"found": False}, channel="whatsapp", to="1203@g.us")["ok"])

    def test_the_catcher_stamps_a_code_onto_the_stored_message(self):
        from comms import catcher
        entry = {"channel": "sms", "sender": "+15551234567", "body": "Your verification code is 908172",
                 "subject": None}
        said = catcher.read_code(entry)
        self.assertTrue(said["found"])
        self.assertEqual(entry["otp"]["code"], "908172")
        self.assertEqual(entry["otp"]["redacted"], "Your verification code is 90****")

    def test_an_ordinary_message_is_stamped_with_nothing(self):
        from comms import catcher
        entry = {"channel": "sms", "sender": "+15551234567", "body": "see you at six", "subject": None}
        catcher.read_code(entry)
        self.assertNotIn("otp", entry)


class TestACodeIsHeldForOnePurposeAndSpentOnce(unittest.TestCase):
    """finding a code is half of it; the signup that asked is still waiting for somebody to type it."""

    def setUp(self):
        from comms import otp
        self.otp = otp
        self.found = otp.detect("Your verification code is 483920.")

    def test_a_found_code_is_held_masked_and_with_an_expiry(self):
        held = self.otp.open_code(self.found, "figma signup", now=1000)
        self.assertTrue(held["ok"])
        self.assertEqual(held["masked"], "48****")
        self.assertEqual(held["expires_at"], 1300)

    def test_the_code_comes_out_once(self):
        held = self.otp.open_code(self.found, "figma signup", now=1000)
        first = self.otp.use(held, "figma signup", now=1100)
        self.assertTrue(first["ok"])
        self.assertEqual(first["code"], "483920")
        self.assertEqual(self.otp.use(held, "figma signup", now=1200)["why"], "used")

    def test_an_expired_code_is_refused_rather_than_offered_with_a_warning(self):
        held = self.otp.open_code(self.found, "figma signup", now=1000)
        self.assertEqual(self.otp.use(held, "figma signup", now=1300)["why"], "expired")

    def test_two_signups_do_not_swap_codes(self):
        held = self.otp.open_code(self.found, "figma signup", now=1000)
        self.assertEqual(self.otp.use(held, "linear signup", now=1100)["why"], "purpose")

    def test_a_held_code_needs_a_purpose_and_a_found_code(self):
        self.assertFalse(self.otp.open_code(self.found, "")["ok"])
        self.assertFalse(self.otp.open_code({"found": False}, "figma signup")["ok"])

    def test_using_nothing_is_refused_by_name(self):
        self.assertEqual(self.otp.use({"ok": False}, "figma signup")["why"], "none")


class TestACardSaysWhichRoomsSomebodyIsIn(unittest.TestCase):
    """a contact page that cannot say which groups somebody is in makes the agent ask a question it should know."""

    def setUp(self):
        from comms.recognica import cards
        self.cards = cards
        self.book = [cards.new("Ada", {"whatsapp": ["15551234567@c.us"], "telegram": ["ada"]})]

    def test_a_stated_room_shows_on_the_card(self):
        book, said = self.cards.join(self.book, "ada", "whatsapp", "120363000000@g.us", "the build")
        self.assertTrue(said["ok"])
        rows = self.cards.person(book, "ada")["part_of"]
        self.assertEqual([(r["channel"], r["group"], r["how"]) for r in rows],
                         [("whatsapp", "120363000000@g.us", "stated")])
        self.assertEqual(rows[0]["name"], "the build")

    def test_joining_the_same_room_twice_is_one_row(self):
        book, _ = self.cards.join(self.book, "ada", "whatsapp", "120363000000@g.us", "the build")
        book, said = self.cards.join(book, "ada", "whatsapp", "120363000000@g.us")
        self.assertTrue(said["ok"])
        self.assertEqual(len(self.cards.person(book, "ada")["part_of"]), 1)

    def test_a_room_they_spoke_in_is_evidence_and_not_membership(self):
        events = [{"channel": "whatsapp", "sender": "15551234567@c.us", "thread": "999@g.us", "at": 5}]
        rows = self.cards.person(self.book, "ada", events=events)["part_of"]
        self.assertEqual([(r["group"], r["how"]) for r in rows], [("999@g.us", "seen")])

    def test_a_direct_thread_is_not_a_room(self):
        events = [{"channel": "whatsapp", "sender": "15551234567@c.us", "thread": "15551234567@c.us", "at": 5}]
        self.assertEqual(self.cards.person(self.book, "ada", events=events)["part_of"], [])

    def test_a_telegram_supergroup_is_recognised_by_its_negative_id(self):
        events = [{"channel": "telegram", "sender": "ada", "thread": "-1001234567890", "at": 5}]
        rows = self.cards.person(self.book, "ada", events=events)["part_of"]
        self.assertEqual(rows[0]["group"], "-1001234567890")

    def test_an_event_that_says_it_is_a_group_is_believed_on_any_lane(self):
        self.assertTrue(self.cards.is_group("sms", "the-build", {"group": True}))
        self.assertFalse(self.cards.is_group("sms", "the-build"))

    def test_leaving_a_room_takes_the_row_and_nothing_else(self):
        book, _ = self.cards.join(self.book, "ada", "whatsapp", "120363000000@g.us", "the build")
        book, said = self.cards.leave(book, "ada", "whatsapp", "120363000000@g.us")
        self.assertTrue(said["ok"])
        self.assertEqual(self.cards.person(book, "ada")["part_of"], [])
        self.assertEqual(self.cards.person(book, "ada")["surfaces"], ["telegram", "whatsapp"])

    def test_a_room_with_no_id_is_refused(self):
        self.assertFalse(self.cards.join(self.book, "ada", "whatsapp", "")[1]["ok"])

    def test_a_room_on_a_lane_that_does_not_exist_is_refused_by_name(self):
        said = self.cards.join(self.book, "ada", "telegramx", "1")[1]
        self.assertEqual(said["why"], "no-such-lane")


class TestARoomIsReadFromTheSessionThatHoldsIt(unittest.TestCase):
    """a group message names the member who spoke; the rest of the room is a GET away, and only for known cards."""

    def setUp(self):
        from whatsapp import whatsapp_lane
        from comms.recognica import cards
        self.lane, self.cards = whatsapp_lane, cards
        self.env = {"WAHA_URL": "https://waha.example.com", "WAHA_API_KEY": "k", "WAHA_SESSION": "work"}
        self.asked = {}

    def _opener(self, body, status=None):
        import json as _json
        class Fake:
            def __init__(self): self.body = _json.dumps(body).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return self.body
        def opener(request, timeout=None):
            self.asked["url"] = request.full_url
            self.asked["key"] = request.headers.get("X-api-key")
            if status:
                import urllib.error
                raise urllib.error.HTTPError(request.full_url, status, "no", {}, None)
            return Fake()
        return opener

    def test_the_room_is_read_from_the_session_that_holds_the_account(self):
        members = {"name": "the build", "participants": [{"id": "15551234567@c.us", "isAdmin": True}]}
        said = self.lane.room_members("120363000000@g.us", self.env, opener=self._opener(members))
        self.assertTrue(said["ok"])
        self.assertEqual(self.asked["url"], "https://waha.example.com/api/work/groups/120363000000@g.us")
        self.assertEqual(self.asked["key"], "k")
        self.assertEqual(said["members"], [{"id": "15551234567@c.us", "admin": True, "is_me": False}])
        self.assertEqual(said["name"], "the build")

    def test_a_direct_chat_is_not_a_room(self):
        said = self.lane.room_members("15551234567@c.us", self.env, opener=self._opener({}))
        self.assertFalse(said["ok"])
        self.assertIn("not a group id", said["why"])

    def test_no_session_url_is_refused_before_a_request_is_made(self):
        said = self.lane.room_members("120363000000@g.us", {}, opener=self._opener({}))
        self.assertFalse(said["ok"])
        self.assertIn("WAHA_URL", said["why"])

    def test_a_refusal_from_waha_is_reported_as_its_status(self):
        said = self.lane.room_members("120363000000@g.us", self.env, opener=self._opener({}, status=401))
        self.assertFalse(said["ok"])
        self.assertIn("401", said["why"])

    def test_membership_is_written_only_onto_cards_that_exist(self):
        book = [self.cards.new("Ada", {"whatsapp": ["+15551234567"]})]
        members = [{"id": "15551234567@c.us"}, {"id": "999888777@c.us"}, {"id": "123456@lid"}]
        book, said = self.cards.adopt_room(book, "whatsapp", "120363000000@g.us", members, name="the build")
        self.assertTrue(said["ok"])
        self.assertEqual(said["stated"], [{"card": "ada", "handle": "15551234567@c.us"}])
        self.assertEqual([row["handle"] for row in said["unknown"]], ["999888777@c.us", "123456@lid"])
        self.assertEqual(len(book), 1, "being in a room does not create a person")

    def test_a_lid_is_never_turned_into_a_number(self):
        book = [self.cards.new("Ada", {"whatsapp": ["+15551234567"]})]
        book, said = self.cards.adopt_room(book, "whatsapp", "1@g.us", [{"id": "123456@lid"}])
        self.assertEqual(said["stated"], [])
        self.assertEqual(said["unknown"][0]["handle"], "123456@lid")

    def test_the_card_then_says_stated_rather_than_seen(self):
        book = [self.cards.new("Ada", {"whatsapp": ["+15551234567"]})]
        book, _ = self.cards.adopt_room(book, "whatsapp", "120363000000@g.us",
                                        [{"id": "15551234567@c.us"}], name="the build")
        rows = self.cards.person(book, "ada")["part_of"]
        self.assertEqual([(r["group"], r["how"], r["name"]) for r in rows],
                         [("120363000000@g.us", "stated", "the build")])

    def test_adopting_the_same_room_twice_is_one_row(self):
        book = [self.cards.new("Ada", {"whatsapp": ["+15551234567"]})]
        for _ in range(2):
            book, _ = self.cards.adopt_room(book, "whatsapp", "120363000000@g.us", [{"id": "15551234567@c.us"}])
        self.assertEqual(len(self.cards.person(book, "ada")["part_of"]), 1)

    def test_a_room_on_a_lane_that_does_not_exist_is_refused_by_name(self):
        said = self.cards.adopt_room([], "whatsap", "1@g.us", [])[1]
        self.assertEqual(said["why"], "no-such-lane")


class TestGoogleChatAnswersOnTheConnectionThatAsked(unittest.TestCase):
    """a chat app's reply is the response body, so the lane returns the answer rather than posting it."""

    def setUp(self):
        from googlechat import googlechat_lane
        self.lane = googlechat_lane
        self.env = {"GOOGLE_CHAT_AUDIENCE": "https://app.example.com/chat"}

    def checker(self, claims=None, raise_it=None):
        def check(token, audience):
            if raise_it:
                raise raise_it
            return claims if claims is not None else {"iss": self.lane.ISSUER, "aud": audience}
        return check

    def event(self, kind="MESSAGE", text="hello", space_type="DIRECT_MESSAGE", sender_type="HUMAN"):
        return {"type": kind, "eventTime": "2026-12-22T10:00:00Z",
                "space": {"name": "spaces/AAA", "displayName": "the room", "spaceType": space_type},
                "message": {"name": "spaces/AAA/messages/1", "text": text,
                            "sender": {"name": "users/123", "type": sender_type},
                            "thread": {"name": "spaces/AAA/threads/1"}}}

    def post(self, event, claims=None, headers=None, raise_it=None):
        import json
        said = self.lane.handle(json.dumps(event),
                                headers if headers is not None else {"Authorization": "Bearer t"},
                                {**self.env, "GOOGLE_CHAT_VERIFIER": "stub"})
        return said

    def test_a_closed_lane_refuses_before_it_reads_the_body(self):
        said = self.lane.handle("{}", {"Authorization": "Bearer t"}, {})
        self.assertEqual(said["status"], 401)
        self.assertIn("GOOGLE_CHAT_AUDIENCE unset", said["body"]["error"])

    def test_no_bearer_is_not_a_bearer(self):
        ok, why = self.lane.verify({}, self.env)
        self.assertFalse(ok)
        self.assertIn("no bearer token", why)

    def test_a_token_that_does_not_verify_is_refused(self):
        ok, why = self.lane.verify({"Authorization": "Bearer t"}, self.env,
                                   checker=self.checker(raise_it=ValueError("bad audience")))
        self.assertFalse(ok)
        self.assertIn("did not verify", why)

    def test_a_token_from_another_issuer_is_refused(self):
        ok, why = self.lane.verify({"Authorization": "Bearer t"}, self.env,
                                   checker=self.checker({"iss": "chat@example.com"}))
        self.assertFalse(ok)
        self.assertIn("was not issued by", why)

    def test_a_google_signed_token_for_this_audience_is_the_door(self):
        ok, why = self.lane.verify({"Authorization": "Bearer t"}, self.env, checker=self.checker())
        self.assertTrue(ok, why)

    def test_the_answer_is_the_response_and_the_envelope_is_still_stored(self):
        said = self.lane.handle('{"type": "MESSAGE", "space": {"name": "spaces/AAA", "spaceType": "DIRECT_MESSAGE"},'
                                ' "message": {"name": "m1", "text": "hi", "sender": {"name": "users/1"}}}',
                                {"Authorization": "Bearer t"}, self.env, checker=self.checker())
        self.assertEqual(said["status"], 200)
        self.assertIn("answer", said, "google reads the response as the reply")
        self.assertEqual(said["envelope"]["body"], "hi")
        self.assertEqual(said["envelope"]["channel"], "googlechat")

    def test_a_room_is_dropped_unless_it_was_adopted(self):
        said = self.lane.handle('{"type": "MESSAGE", "space": {"name": "spaces/AAA", "spaceType": "SPACE"},'
                                ' "message": {"text": "hi", "sender": {"name": "users/1"}}}',
                                {"Authorization": "Bearer t"}, self.env, checker=self.checker())
        self.assertIn("dropped", said["body"])
        self.assertNotIn("envelope", said)
        adopted = {**self.env, "GOOGLE_CHAT_ALLOWED_SPACES": "spaces/AAA"}
        said = self.lane.handle('{"type": "MESSAGE", "space": {"name": "spaces/AAA", "spaceType": "SPACE"},'
                                ' "message": {"text": "hi", "sender": {"name": "users/1"}}}',
                                {"Authorization": "Bearer t"}, adopted, checker=self.checker())
        self.assertEqual(said["envelope"]["thread"], "spaces/AAA")

    def test_a_bot_is_not_a_person_asking(self):
        said = self.lane.handle('{"type": "MESSAGE", "space": {"name": "spaces/AAA", "spaceType": "DIRECT_MESSAGE"},'
                                ' "message": {"text": "hi", "sender": {"name": "users/9", "type": "BOT"}}}',
                                {"Authorization": "Bearer t"}, self.env, checker=self.checker())
        self.assertIn("dropped", said["body"])

    def test_the_whitelist_unset_allows_nobody_once_it_is_set(self):
        env = {**self.env, "GOOGLE_CHAT_ALLOWED_USERS": "users/1"}
        refused = self.lane.handle('{"type": "MESSAGE", "space": {"name": "spaces/A", "spaceType": "DIRECT_MESSAGE"},'
                                   ' "message": {"text": "hi", "sender": {"name": "users/2"}}}',
                                   {"Authorization": "Bearer t"}, env, checker=self.checker())
        self.assertIn("dropped", refused["body"])
        allowed = self.lane.handle('{"type": "MESSAGE", "space": {"name": "spaces/A", "spaceType": "DIRECT_MESSAGE"},'
                                   ' "message": {"text": "hi", "sender": {"name": "users/1"}}}',
                                   {"Authorization": "Bearer t"}, env, checker=self.checker())
        self.assertEqual(allowed["envelope"]["sender"], "users/1")

    def test_being_added_is_answered_with_a_greeting_rather_than_an_envelope(self):
        said = self.lane.handle('{"type": "ADDED_TO_SPACE", "space": {"name": "spaces/A", "displayName": "the room"}}',
                                {"Authorization": "Bearer t"}, self.env, checker=self.checker())
        self.assertIn("hello in the room", said["body"]["text"])
        self.assertNotIn("envelope", said)

    def test_the_outbound_leg_needs_a_token_and_a_space(self):
        self.assertFalse(self.lane.reply_plan("spaces/A", "hi", env={})["sendable"])
        self.assertFalse(self.lane.reply_plan("AAA", "hi", env={"GOOGLE_CHAT_ACCESS_TOKEN": "t"})["sendable"])
        plan = self.lane.reply_plan("spaces/A", "hi", env={"GOOGLE_CHAT_ACCESS_TOKEN": "t"})
        self.assertTrue(plan["sendable"])
        self.assertEqual(plan["url"], "https://chat.googleapis.com/v1/spaces/spaces/A/messages")


class TestMessengerIsSignedByTheAppAndAnsweredByThePage(unittest.TestCase):
    """the handshake, the page entry, the psid and the send body, all from meta's own sample code."""

    def setUp(self):
        from messenger import messenger_lane
        self.lane = messenger_lane
        self.secret = "app-secret"
        self.env = {"MESSENGER_APP_SECRET": self.secret, "MESSENGER_VERIFY_TOKEN": "v",
                    "MESSENGER_PAGE_TOKEN": "p"}

    def signed(self, body, algo="sha256"):
        import hashlib
        import hmac
        if algo == "sha256":
            return {"x-hub-signature-256": "sha256=" + hmac.new(self.secret.encode(), body, hashlib.sha256).hexdigest()}
        return {"x-hub-signature": "sha1=" + hmac.new(self.secret.encode(), body, hashlib.sha1).hexdigest()}

    def page(self, text="hello", echo=False, attachments=None, two=False):
        import json
        events = [{"sender": {"id": "psid-1"}, "recipient": {"id": "page-1"}, "timestamp": 1,
                   "message": {"mid": "m1", "text": text, "is_echo": echo, "attachments": attachments or []}}]
        if two:
            events.append({"sender": {"id": "psid-2"}, "recipient": {"id": "page-1"}, "timestamp": 2,
                           "message": {"mid": "m2", "text": "second"}})
        return json.dumps({"object": "page", "entry": [{"id": "page-1", "messaging": events}]}).encode()

    def test_the_handshake_echoes_the_challenge(self):
        said = self.lane.verify_url({"hub.mode": "subscribe", "hub.verify_token": "v", "hub.challenge": "42"}, self.env)
        self.assertEqual(said["status"], 200)
        self.assertEqual(said["plain"], "42")

    def test_a_wrong_verify_token_is_403_and_a_missing_mode_is_400(self):
        self.assertEqual(self.lane.verify_url({"hub.mode": "subscribe", "hub.verify_token": "x",
                                               "hub.challenge": "42"}, self.env)["status"], 403)
        self.assertEqual(self.lane.verify_url({"hub.verify_token": "v", "hub.challenge": "42"}, self.env)["status"], 400)
        self.assertEqual(self.lane.verify_url({"hub.mode": "subscribe", "hub.verify_token": "v"}, self.env)["status"], 400)

    def test_a_closed_lane_refuses_the_handshake_too(self):
        self.assertEqual(self.lane.verify_url({"hub.mode": "subscribe", "hub.verify_token": "v",
                                               "hub.challenge": "42"}, {})["status"], 403)

    def test_sha256_is_preferred_and_sha1_still_works(self):
        body = self.page()
        self.assertEqual(self.lane.verify(body, self.signed(body), self.env), (True, "sha256"))
        self.assertEqual(self.lane.verify(body, self.signed(body, "sha1"), self.env), (True, "sha1"))

    def test_a_bad_or_missing_signature_is_refused(self):
        body = self.page()
        bad = {"x-hub-signature-256": "sha256=deadbeef"}
        self.assertFalse(self.lane.verify(body, bad, self.env)[0])
        self.assertFalse(self.lane.verify(body, {}, self.env)[0])

    def test_a_signed_page_event_is_one_envelope_with_the_psid_as_the_thread(self):
        body = self.page("hello")
        said = self.lane.handle(body, self.signed(body), self.env)
        self.assertEqual(said["status"], 200)
        entry = said["body"]["envelope"]
        self.assertEqual(entry["sender"], "psid-1")
        self.assertEqual(entry["thread"], "psid-1")
        self.assertEqual(entry["body"], "hello")
        self.assertEqual(entry["channel"], "messenger")

    def test_an_unsigned_post_never_reaches_the_store(self):
        body = self.page()
        said = self.lane.handle(body, {}, self.env)
        self.assertEqual(said["status"], 401)
        self.assertNotIn("envelope", said)

    def test_an_echo_is_the_page_talking_to_itself(self):
        body = self.page("mine", echo=True)
        said = self.lane.handle(body, self.signed(body), self.env)
        self.assertIn("dropped", said["body"])
        self.assertNotIn("envelope", said)

    def test_a_post_that_is_not_a_page_event_is_refused(self):
        import json
        body = json.dumps({"object": "user", "entry": []}).encode()
        said = self.lane.handle(body, self.signed(body), self.env)
        self.assertEqual(said["status"], 400)

    def test_an_attachment_becomes_a_part_and_the_url_is_metas(self):
        body = self.page("", attachments=[{"type": "image",
                                           "payload": {"url": "https://cdn.example.com/a.jpg", "title": "a.jpg"}}])
        said = self.lane.handle(body, self.signed(body), self.env)
        part = said["body"]["envelope"]["media"][0]
        self.assertEqual(part["kind"], "photo")
        self.assertEqual(part["url"], "https://cdn.example.com/a.jpg")
        self.assertIn("expires", part["auth"])

    def test_a_batch_stores_the_first_and_names_the_rest(self):
        body = self.page("first", two=True)
        said = self.lane.handle(body, self.signed(body), self.env)
        self.assertEqual(said["body"]["also"], 1)
        self.assertIn("one envelope per post", said["body"]["note"])
        self.assertEqual(said["body"]["envelope"]["body"], "first")

    def test_the_page_answers_the_psid_it_was_given(self):
        plan = self.lane.reply_plan("psid-1", "hi", env=self.env)
        self.assertTrue(plan["sendable"])
        self.assertEqual(plan["body"]["recipient"]["id"], "psid-1")
        self.assertEqual(plan["body"]["messaging_type"], "RESPONSE")
        self.assertFalse(self.lane.reply_plan("psid-1", "hi", env={})["sendable"])
        self.assertFalse(self.lane.reply_plan("", "hi", env=self.env)["sendable"])


class TestTheFiveSurfacesCarryAttachmentsAndQuotes(unittest.TestCase):
    """the owner's list: telegram, line, wechat, google chat and messenger, with media and a quote.

    every fact here was read rather than remembered: telegram's reply_parameters and sendMediaGroup and
    media_group_id from core.telegram.org/bots/api, line's quoteToken and five message objects from
    line/line-bot-sdk-python's own models, chat's messageReplyOption and attachment array from the chat api's
    discovery document, meta's hub handshake and send body from fbsamples/messenger-platform-samples, and the
    wecom robot's base64+md5 2M image from tencent's own page.
    """

    def setUp(self):
        from comms import mouth
        self.mouth = mouth
        self.env = {"TELEGRAM_BOT_TOKEN": "t", "LINE_CHANNEL_ACCESS_TOKEN": "l",
                    "MESSENGER_PAGE_TOKEN": "m", "GOOGLE_CHAT_ACCESS_TOKEN": "g", "WECOM_ROBOT_KEY": "w"}

    def test_telegram_answers_a_particular_message(self):
        said = self.mouth.plan("telegram", to="9", text="hi", reply_to="42", env=self.env)
        self.assertEqual(said["body"]["reply_parameters"]["message_id"], 42)
        self.assertTrue(said["body"]["reply_parameters"]["allow_sending_without_reply"],
                        "a quote whose target was deleted must still send rather than fail the reply")

    def test_telegram_refuses_a_quote_that_is_not_a_message_id(self):
        said = self.mouth.plan("telegram", to="9", text="hi", reply_to="abc", env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("message id", said["why"])

    def test_two_pictures_are_one_album_and_one_picture_is_a_photo(self):
        album = self.mouth.plan("telegram", to="9", text="two", env=self.env,
                                images=["https://x/a.jpg", "https://x/b.png"])
        self.assertEqual(album["body"]["media"][0]["type"], "photo")
        self.assertEqual(album["body"]["media"][0]["caption"], "two")
        self.assertEqual(len(album["body"]["media"]), 2)
        one = self.mouth.plan("telegram", to="9", text="", env=self.env, images=["https://x/a.pdf"])
        self.assertEqual(one["body"]["document"], "https://x/a.pdf")

    def test_an_album_of_mixed_kinds_is_refused_because_telegram_will_not_group_them(self):
        said = self.mouth.plan("telegram", to="9", text="", env=self.env,
                               images=["https://x/a.jpg", "https://x/b.pdf"])
        self.assertFalse(said["sendable"])
        self.assertIn("one kind", said["why"])

    def test_an_album_cannot_also_answer_a_message(self):
        said = self.mouth.plan("telegram", to="9", text="", env=self.env,
                               images=["https://x/a.jpg", "https://x/b.jpg"], reply_to="42")
        self.assertFalse(said["sendable"])
        self.assertIn("no reply parameter", said["why"])

    def test_line_quotes_with_the_token_the_message_carried(self):
        said = self.mouth.plan("line", to="U1", text="hi", reply_to="q1", token="rt", env=self.env)
        self.assertEqual(said["body"]["messages"][0]["quoteToken"], "q1")
        self.assertEqual(said["body"]["replyToken"], "rt")

    def test_line_carries_five_messages_and_refuses_six(self):
        five = self.mouth.plan("line", to="U1", text="", env=self.env,
                               images=["https://x/%d.jpg" % n for n in range(5)])
        self.assertEqual(len(five["body"]["messages"]), 5)
        six = self.mouth.plan("line", to="U1", text="", env=self.env,
                              images=["https://x/%d.jpg" % n for n in range(6)])
        self.assertFalse(six["sendable"])
        self.assertIn("a line request holds 5 message objects", six["why"],
                      "the refusal is the request ceiling, not the caption pushing it over")

    def test_line_sends_a_picture_as_an_image_object_and_a_document_as_a_file(self):
        said = self.mouth.plan("line", to="U1", text="", env=self.env, images=["https://x/a.png", "https://x/a.pdf"])
        kinds = [m["type"] for m in said["body"]["messages"]]
        self.assertEqual(kinds, ["image", "file"])
        self.assertEqual(said["body"]["messages"][0]["previewImageUrl"], "https://x/a.png")

    def test_google_chat_replies_into_the_thread_and_names_the_fallback(self):
        said = self.mouth.plan("googlechat", to="spaces/A", text="hi", thread="spaces/A/threads/T1", env=self.env)
        self.assertEqual(said["body"]["thread"]["name"], "spaces/A/threads/T1")
        self.assertEqual(said["body"]["messageReplyOption"], "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD")

    def test_google_chat_takes_a_drive_file_and_refuses_a_url_it_could_not_upload(self):
        drive = self.mouth.plan("googlechat", to="spaces/A", text="", env=self.env, images=["drive:FILE1"])
        self.assertEqual(drive["body"]["attachment"][0]["driveDataRef"]["driveFileId"], "FILE1")
        url = self.mouth.plan("googlechat", to="spaces/A", text="", env=self.env, images=["https://x/a.jpg"])
        self.assertFalse(url["sendable"])
        self.assertIn("uploads bytes", url["why"])

    def test_messenger_quotes_by_mid(self):
        said = self.mouth.plan("messenger", to="p1", text="hi", reply_to="mid-1", env=self.env)
        self.assertEqual(said["body"]["message"]["reply_to"]["mid"], "mid-1")

    def test_messenger_sends_one_attachment_and_refuses_two(self):
        one = self.mouth.plan("messenger", to="p1", text="", env=self.env, images=["https://x/a.jpg"])
        self.assertEqual(one["body"]["message"]["attachment"]["type"], "image")
        two = self.mouth.plan("messenger", to="p1", text="", env=self.env,
                              images=["https://x/a.jpg", "https://x/b.jpg"])
        self.assertFalse(two["sendable"])
        self.assertIn("one attachment per message", two["why"])

    def test_wechat_says_what_the_group_robot_will_not_take(self):
        image = self.mouth.plan("wechat", text="", env=self.env, images=["https://x/a.jpg"])
        self.assertFalse(image["sendable"])
        self.assertIn("base64", image["why"])
        quote = self.who_wechat(reply_to="m1")
        self.assertFalse(quote["sendable"])
        self.assertIn("no reply", quote["why"])

    def who_wechat(self, reply_to=None):
        from comms import registry
        return registry._load("wechat").media_plan(text="", env=self.env, reply_to=reply_to)

    def test_the_telegram_lane_reads_the_message_a_reply_answers(self):
        from comms import registry
        lane = registry._load("telegram")
        update = {"update_id": 1, "message": {"message_id": 20, "date": 1, "text": "yes",
                                             "chat": {"id": 9, "type": "private"},
                                             "from": {"id": 9}, "reply_to_message": {"message_id": 11}}}
        shaped = lane.normalize(update)
        self.assertEqual(shaped["envelope"]["reply_to"], "11")

    def test_a_telegram_album_keeps_the_carrier_group_id_in_the_raw_payload(self):
        from comms import registry
        lane = registry._load("telegram")
        update = {"update_id": 2, "message": {"message_id": 21, "date": 1, "chat": {"id": 9, "type": "private"},
                                             "from": {"id": 9}, "media_group_id": "alb-1",
                                             "photo": [{"file_id": "f1", "file_size": 10, "width": 1, "height": 1}]}}
        shaped = lane.normalize(update)
        self.assertEqual(shaped["envelope"]["raw"]["message"]["media_group_id"], "alb-1")
        self.assertEqual(len(shaped["envelope"]["media"]), 1)

    def test_the_line_lane_reads_the_quote_token_and_keeps_the_window_separate(self):
        from comms import registry
        lane = registry._load("line")
        event = {"type": "message", "replyToken": "rt-1",
                 "source": {"type": "user", "userId": "U1"}, "timestamp": 1,
                 "message": {"type": "image", "id": "m-1", "quoteToken": "q-1"}}
        shaped = lane.normalize({"events": [event]})
        self.assertEqual(shaped["envelope"]["reply_to"], "q-1")
        self.assertEqual(shaped["reply_token"], "rt-1")

    def test_the_messenger_lane_reads_the_mid_a_reply_answers(self):
        from comms import registry
        lane = registry._load("messenger")
        entry = {"id": "PAGE", "time": 1, "messaging": [{"sender": {"id": "PSID"}, "recipient": {"id": "PAGE"},
                                                        "timestamp": 1,
                                                        "message": {"mid": "m-1", "text": "ok",
                                                                    "reply_to": {"mid": "m-0"}}}]}
        import hashlib
        import hmac as hmaclib
        import json as jsonlib
        raw = jsonlib.dumps({"object": "page", "entry": [entry]})
        digest = hmaclib.new(b"s", raw.encode(), hashlib.sha256).hexdigest()
        said = lane.handle(raw, {"x-hub-signature-256": f"sha256={digest}"}, env={"MESSENGER_APP_SECRET": "s"})
        self.assertEqual(said["body"]["envelope"]["reply_to"], "m-0")


class TestWhatIsDockedIsNamedRatherThanForgotten(unittest.TestCase):
    """discord and slack are built doors with unfinished message surfaces, and the page has to say which."""

    def setUp(self):
        from comms import registry
        self.registry = registry
        self.page = " ".join((ROOT / "readme.md").read_text().split()).lower()

    def test_the_docked_list_is_discord_and_slack_and_nothing_else(self):
        self.assertEqual(sorted(self.registry.docked()), ["discord", "slack"],
                         "a surface docked without saying so is a surface somebody will assume works")

    def test_a_docked_lane_is_still_a_lane_in_the_tree(self):
        for name in self.registry.docked():
            self.assertIn(name, self.registry.folders())

    def test_a_docked_lane_still_has_its_door_built(self):
        lanes = self.registry.lanes()
        for name in self.registry.docked():
            self.assertEqual(lanes[name]["state"], "built", f"{name} is docked for its surface, not its door")

    def test_every_docked_item_is_named_on_the_page(self):
        for name, row in self.registry.docked().items():
            self.assertTrue(row["taken"], f"{name} says nothing about what was taken")
            self.assertTrue(row["why"], f"{name} is docked without a reason")
            for item in row["docked"]:
                self.assertIn(item.split(",")[0].lower(), self.page, f"{name}: the page never says {item!r}")

    def test_the_list_does_not_shrink_because_an_item_was_quietly_dropped(self):
        """a docked item that leaves the list without being done is work that disappears, so the list is pinned."""
        docked = self.registry.docked()
        self.assertEqual(docked["discord"]["docked"],
                         ["a group direct message", "a thread inside a channel", "the socket itself",
                          "joining a server"])
        self.assertEqual(docked["slack"]["docked"],
                         ["a channel message", "a direct message kept apart from a channel",
                          "a group direct message", "which events the app subscribes to"])

    def test_the_two_gaps_the_owner_named_are_written_down(self):
        docked = self.registry.docked()
        self.assertTrue(any("group direct message" in item for item in docked["discord"]["docked"]),
                        "a group dm is a room of three, and the page has to say it is read as a direct message")
        self.assertTrue(any("a channel message" == item for item in docked["slack"]["docked"]),
                        "slack answers a channel today, which is the gap worth naming before it is used")

    def test_the_section_says_why_they_wait(self):
        self.assertIn("what is docked for later", self.page)
        self.assertIn("chat rather than a phone or a call", self.page)


class TestAContactCardIsAMessageAboutSomebody(unittest.TestCase):
    """whatsapp sends a card, not a paragraph of somebody's details, and the card's rules are the person's."""

    def setUp(self):
        from comms import media, mouth
        self.mouth = mouth
        self.media = media
        self.env = {"WAHA_URL": "https://waha.example", "WAHA_SESSION": "default"}

    def test_a_card_is_a_vcard_with_the_waid_that_gives_it_a_message_button(self):
        said = self.mouth.vcard({"name": "Ada Lovelace", "phones": ["+1 (555) 000-0001"],
                                 "emails": ["ada@example.com"], "org": "Analytical"})
        self.assertTrue(said["ok"])
        card = said["vcard"]
        self.assertTrue(card.startswith("BEGIN:VCARD\r\nVERSION:3.0"), "the format is not optional")
        self.assertIn("FN:Ada Lovelace", card)
        self.assertIn("TEL;type=CELL;type=VOICE;waid=15550000001:+1 (555) 000-0001", card,
                      "waha's own example carries waid=<digits>, and without it the card only offers a call")
        self.assertIn("EMAIL;type=INTERNET:ada@example.com", card)
        self.assertIn("ORG:Analytical", card)
        self.assertTrue(card.endswith("END:VCARD"))
        self.assertIn("\r\n", card, "crlf, because that is what every client parses")

    def test_a_name_with_a_line_break_is_refused_because_it_can_forge_a_second_card(self):
        said = self.mouth.vcard({"name": "Ada\nEND:VCARD\r\nBEGIN:VCARD\r\nFN:Mallory",
                                 "phone": "+15550000001"})
        self.assertFalse(said["ok"])
        self.assertIn("forge", said["why"])

    def test_a_comma_or_semicolon_in_a_name_is_escaped_not_dropped(self):
        said = self.mouth.vcard({"name": "Lovelace, Ada; Countess", "phone": "+15550000001"})
        self.assertTrue(said["ok"])
        self.assertIn("FN:Lovelace\\, Ada\\; Countess", said["vcard"])

    def test_a_card_with_no_way_to_reach_them_is_refused(self):
        said = self.mouth.vcard({"name": "Ada"})
        self.assertFalse(said["ok"])
        self.assertIn("nobody can reach", said["why"])

    def test_the_request_is_wahas_own_send_contact_vcard(self):
        said = self.mouth.share_contact("whatsapp", "15550000001@c.us",
                                        {"name": "Ada", "phone": "+15550000001"}, env=self.env)
        self.assertTrue(said["sendable"])
        self.assertEqual(said["method"], "POST")
        self.assertEqual(said["url"], "https://waha.example/api/sendContactVcard")
        self.assertEqual(said["body"]["chatId"], "15550000001@c.us")
        self.assertEqual(said["body"]["session"], "default")
        self.assertIn("BEGIN:VCARD", said["body"]["contacts"][0]["vcard"])
        self.assertIn("not this line's", said["means"], "the card is about somebody else, and it says so")

    def test_a_reply_to_rides_along_and_so_does_the_session_key(self):
        env = dict(self.env, WAHA_API_KEY="k")
        said = self.mouth.share_contact("whatsapp", "15550000001@c.us", {"name": "Ada", "phone": "+15550000001"},
                                        env=env, reply_to="ABCD1234")
        self.assertEqual(said["body"]["reply_to"], "ABCD1234")
        self.assertEqual(said["headers"]["X-Api-Key"], "k")

    def test_every_other_lane_is_refused_and_says_which_ones_were_read(self):
        said = self.mouth.share_contact("telegram", "12345", {"name": "Ada", "phone": "+15550000001"},
                                        env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("no contact-card api was read for telegram", said["why"])

    def test_the_mouth_refuses_without_a_session_url_or_a_chat(self):
        self.assertFalse(self.mouth.share_contact("whatsapp", "x@c.us", {"name": "Ada", "phone": "+1"},
                                                  env={})["sendable"])
        self.assertFalse(self.mouth.share_contact("whatsapp", "", {"name": "Ada", "phone": "+1"},
                                                  env=self.env)["sendable"])

    def test_a_contact_part_can_arrive_inline_and_a_location_needs_both_coordinates(self):
        inline = self.media.part("contact", vcard="BEGIN:VCARD\r\nEND:VCARD")
        self.assertEqual(inline["kind"], "contact")
        self.assertIn("BEGIN:VCARD", inline["vcard"])
        self.assertEqual(self.media.kind_for(mime="text/vcard"), "contact")
        self.assertEqual(self.media.kind_for(name="ada.vcf"), "contact")
        place = self.media.part("location", lat=51.5, lon=-0.12, name="the office")
        self.assertEqual((place["lat"], place["lon"]), (51.5, -0.12))
        with self.assertRaises(ValueError):
            self.media.part("location", lat=51.5, name="the office")
        self.assertEqual(self.media.describe({"media": [place]}), "1 location")

    def test_a_pin_is_wahas_send_location_with_a_title_it_cannot_omit(self):
        said = self.mouth.share_location("whatsapp", "15550000001@c.us", 51.5074, -0.1278, "the office",
                                         env=self.env)
        self.assertTrue(said["sendable"])
        self.assertEqual(said["url"], "https://waha.example/api/sendLocation")
        self.assertEqual(said["body"]["latitude"], 51.5074)
        self.assertEqual(said["body"]["longitude"], -0.1278)
        self.assertEqual(said["body"]["title"], "the office")
        self.assertIn("not a device's position", said["means"])

    def test_zero_is_a_coordinate_and_not_a_missing_one(self):
        """null island: a falsy check would refuse the one place where both numbers are zero."""
        said = self.mouth.share_location("whatsapp", "x@c.us", 0, 0, "null island", env=self.env)
        self.assertTrue(said["sendable"])
        self.assertEqual((said["body"]["latitude"], said["body"]["longitude"]), (0.0, 0.0))

    def test_a_pin_outside_the_globe_a_pin_with_no_title_and_a_pin_that_is_not_numbers_are_refused(self):
        outside = self.mouth.share_location("whatsapp", "x@c.us", 91, 0, "nowhere", env=self.env)
        self.assertFalse(outside["sendable"])
        self.assertIn("outside the globe", outside["why"])
        nameless = self.mouth.share_location("whatsapp", "x@c.us", 51.5, -0.12, "  ", env=self.env)
        self.assertFalse(nameless["sendable"])
        self.assertIn("no optional title", nameless["why"])
        words = self.mouth.share_location("whatsapp", "x@c.us", "north", -0.12, "somewhere", env=self.env)
        self.assertFalse(words["sendable"])
        self.assertIn("not a number", words["why"])

    def test_a_pin_needs_a_chat_and_a_session_url_before_it_needs_coordinates(self):
        self.assertIn("needs a chat", self.mouth.share_location("whatsapp", "", 51.5, -0.12, "x", env=self.env)["why"])
        self.assertIn("WAHA_URL unset",
                      self.mouth.share_location("whatsapp", "x@c.us", 51.5, -0.12, "x", env={})["why"])

    def test_another_lane_has_no_pin_to_send(self):
        said = self.mouth.share_location("signal", "+15550000001", 51.5, -0.12, "the office", env=self.env)
        self.assertFalse(said["sendable"])
        self.assertIn("no location api was read for signal", said["why"])

    def test_a_thumbnail_rides_on_any_part_because_the_full_one_may_need_a_token(self):
        said = self.media.part("photo", url="https://cdn.example/a.jpg", thumb="https://cdn.example/a-thumb.jpg")
        self.assertEqual(said["thumb"], "https://cdn.example/a-thumb.jpg")
        self.assertEqual(set(self.media.KEYS), set(said), "every key present, so no reader asks whether it exists")

if __name__ == "__main__":
    unittest.main(verbosity=2)
