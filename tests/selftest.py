"""the ramp, pinned: four hosts, two bridges, one abandoned lane, and no number anywhere."""

import contextlib
import io
import json
import pathlib
import sys
import unittest

sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import testapple  # noqa: E402
import testapple_cli  # noqa: E402


class TestTheLaneIsAnAddressNotANumber(unittest.TestCase):
    def test_the_phone_number_lane_is_abandoned_and_says_why(self):
        lane = testapple.LANES["phone-number"]
        self.assertEqual(lane["state"], "abandoned")
        self.assertIn("esim", lane["why"])
        self.assertIn("iphone", lane["why"])

    def test_this_branch_is_the_email_only_lane(self):
        self.assertEqual(testapple.LANES["byo-apple-id"]["state"], "this branch")
        self.assertIn("address", testapple.LANES["byo-apple-id"]["why"])

    def test_no_host_pretends_to_hand_out_a_number(self):
        for row in testapple.hosts():
            self.assertNotIn("number", row["why"].lower().replace("phone-number", ""))
            self.assertNotIn("did", row["why"].split())

    def test_refused_names_the_two_ways_this_misreads(self):
        self.assertIn("a-number-you-do-not-own", testapple.REFUSED)
        self.assertIn("green-bubble", testapple.REFUSED)
        self.assertIn("esim", testapple.REFUSED["an-esim-lane"])

    def test_refused_says_apple_watches_this_shape(self):
        self.assertIn("consumer", testapple.REFUSED["assume-apple-will-not-notice"])

    def test_refused_says_no_bulk(self):
        self.assertIn("broadcast", testapple.REFUSED["bulk-from-consumer-accounts"])

    def test_one_apple_id_per_account_is_refused_by_name(self):
        self.assertIn("one messages database", testapple.REFUSED["one-apple-id-across-accounts"])


class TestTheMacsAreRealAndPriced(unittest.TestCase):
    def test_four_ramps_each_with_a_price_and_a_currency(self):
        rows = testapple.hosts()
        self.assertEqual(len(rows), 4)
        self.assertEqual(sorted(r["host"] for r in rows),
                         ["hostmyapple", "macduty", "macstadium", "scaleway"])
        for row in rows:
            # a read price is the vendor's own figure, so 59.99 is allowed and 60 would be a rounding of it
            self.assertIsInstance(row["monthly"], (int, float))
            self.assertNotIsInstance(row["monthly"], bool)
            self.assertGreater(row["monthly"], 0)
            self.assertIn(row["currency"], ("EUR", "USD"))
            self.assertTrue(row["docs"].startswith("https://"))

    def test_cheapest_first(self):
        prices = [row["monthly"] for row in testapple.hosts()]
        self.assertEqual(prices, sorted(prices))

    def test_a_price_is_verified_only_where_the_vendor_page_was_read(self):
        """three were read off the page on 2026-12-24 and one is not published at all, and the flags say which."""
        read = sorted(row["host"] for row in testapple.hosts() if row["verified"])
        self.assertEqual(read, ["hostmyapple", "macduty", "scaleway"])
        for row in testapple.hosts():
            if row["verified"]:
                self.assertTrue(row.get("read"), f"{row['host']} claims verification and names no date")
                self.assertTrue(str(row.get("read_from") or "").startswith("https://"),
                                f"{row['host']} claims verification and names no page")
                self.assertIn(str(row.get("saw") or "").strip() != "", (True,), f"{row['host']} read the page and quoted nothing")
            else:
                self.assertFalse(row.get("read"), f"{row['host']} names a date and claims not to have read the page")

    def test_a_row_the_vendor_does_not_publish_says_that_rather_than_looking_unread(self):
        """MacStadium's page routes every product to contact sales, which is not the same as a price nobody fetched.

        the distinction is worth a test because the two read identically in a table: one is work left undone, the
        other is a vendor that does not publish, and only one of them can be fixed by fetching the page again.
        """
        unpublished = [row for row in testapple.hosts() if row.get("published") is False]
        self.assertEqual([row["host"] for row in unpublished], ["macstadium"])
        for row in unpublished:
            self.assertFalse(row["verified"], f"{row['host']} is unpublished and claims to have been read")
            self.assertIn("contact sales", str(row.get("saw") or "").lower(),
                          "an unpublished row says what the page said instead of a figure")
            self.assertTrue(row.get("why"), "an unpublished row still has to explain where its number came from")

    def test_every_ramp_names_the_chip_it_rents(self):
        for row in testapple.hosts():
            self.assertIn(row["chip"], ("M1", "M4", "i7"))
            self.assertGreater(row["ram_gb"], 0)

    def test_an_unknown_host_is_refused_with_the_list(self):
        row, said = testapple.host("linode")
        self.assertIsNone(row)
        self.assertFalse(said["ok"])
        self.assertIn("scaleway", said["hosts"])


class TestHowManyFit(unittest.TestCase):
    def test_a_single_number_is_never_the_answer(self):
        said = testapple.accounts_fit(8)
        self.assertTrue(said["ok"])
        self.assertLess(said["min"], said["max"])
        self.assertIn("assumption", said)

    def test_eight_gigabytes_holds_the_owners_floor(self):
        said = testapple.accounts_fit(8)
        self.assertGreaterEqual(said["min"], 10)
        self.assertLessEqual(said["max"], 20)

    def test_sixteen_gigabytes_holds_more_than_eight(self):
        self.assertGreater(testapple.accounts_fit(16)["max"], testapple.accounts_fit(8)["max"])

    def test_more_memory_per_session_means_fewer_accounts(self):
        lean = testapple.accounts_fit(8, {"min": 200, "max": 300})
        fat = testapple.accounts_fit(8, {"min": 900, "max": 1200})
        self.assertGreater(lean["max"], fat["max"])

    def test_a_mac_with_no_memory_is_refused(self):
        self.assertFalse(testapple.accounts_fit(0)["ok"])
        self.assertFalse(testapple.accounts_fit("lots")["ok"])

    def test_the_honest_answer_is_the_lower_number(self):
        self.assertIn("lower number", testapple.accounts_fit(8)["means"])


class TestWhatItCostsEach(unittest.TestCase):
    def test_twelve_on_scaleway_is_six_twenty_five(self):
        said = testapple.cost_per_identity("scaleway", 12)
        self.assertTrue(said["ok"])
        self.assertEqual(said["per_identity"], 6.25)
        self.assertEqual(said["currency"], "EUR")

    def test_the_bill_is_split_not_invented(self):
        said = testapple.cost_per_identity("macstadium", 10)
        self.assertEqual(said["per_identity"], round(109 / 10, 2))
        self.assertEqual(said["monthly"], 109)

    def test_zero_accounts_is_refused(self):
        self.assertFalse(testapple.cost_per_identity("scaleway", 0)["ok"])

    def test_an_account_count_that_cannot_fit_is_flagged(self):
        said = testapple.cost_per_identity("scaleway", 40)
        self.assertTrue(said["ok"])
        self.assertFalse(said["fits"])

    def test_the_cost_names_what_it_leaves_out(self):
        self.assertIn("before any bridge", testapple.cost_per_identity("scaleway", 12)["means"])


class TestTheRampInOrder(unittest.TestCase):
    def test_plan_emits_one_seat_per_account_on_its_own_port(self):
        said = testapple.plan("scaleway", 12)
        self.assertTrue(said["ok"])
        ports = [seat["port"] for seat in said["accounts"]]
        self.assertEqual(ports[0], 1234)
        self.assertEqual(len(set(ports)), 12)
        self.assertEqual(ports, list(range(1234, 1246)))

    def test_no_two_seats_share_a_password(self):
        seats = testapple.plan("scaleway", 6)["accounts"]
        self.assertEqual(len({s["password"] for s in seats}), 6)

    def test_every_seat_is_a_byo_email_only_apple_id(self):
        for seat in testapple.plan("scaleway", 4)["accounts"]:
            self.assertIn("email only", seat["apple_id"])
            self.assertNotIn("@", seat["apple_id"], "a real apple id is never hardcoded here")

    def test_the_ramp_insists_on_a_dedicated_box(self):
        steps = testapple.plan("scaleway", 4)["steps"]
        self.assertIn("dedicated", steps[0])
        self.assertIn("virtual slice", steps[0])

    def test_the_ramp_turns_off_automatic_login(self):
        self.assertIn("automatic login", testapple.plan("scaleway", 4)["steps"][1])

    def test_the_ramp_grants_access_per_account(self):
        self.assertIn("full disk access", testapple.plan("scaleway", 4)["steps"][4])

    def test_the_ramp_ends_on_a_phone_that_is_not_ours(self):
        self.assertIn("real iphone", testapple.plan("scaleway", 4)["steps"][-1])

    def test_a_ramp_past_the_ceiling_is_refused_with_the_ceiling(self):
        said = testapple.plan("scaleway", 40)
        self.assertFalse(said["ok"])
        self.assertIn("will not fit", said["why"])
        self.assertGreater(said["ceiling"], 0)

    def test_an_unknown_bridge_is_refused_with_the_list(self):
        said = testapple.plan("scaleway", 2, bridge="imessage-kit")
        self.assertFalse(said["ok"])
        self.assertIn("bluebubbles", said["bridges"])

    def test_the_plan_carries_its_own_unverified_flag(self):
        self.assertFalse(testapple.plan("scaleway", 2)["verified"])

    def test_the_plan_repeats_the_three_limits(self):
        limits = " ".join(testapple.plan("scaleway", 2)["limits"])
        self.assertIn("address", limits)
        self.assertIn("sms", limits)


class TestTheBridges(unittest.TestCase):
    def test_both_bridges_are_open_source_and_need_no_number(self):
        rows = testapple.bridges()
        self.assertEqual(sorted(r["bridge"] for r in rows), ["airmessage", "bluebubbles"])
        for row in rows:
            self.assertEqual(row["kind"], "open source")
            self.assertFalse(row["needs_phone_number"])

    def test_every_bridge_names_its_needs(self):
        for row in testapple.bridges():
            self.assertIn("a mac that stays awake", row["needs"])

    def test_no_bridge_claims_verified(self):
        for row in testapple.bridges():
            self.assertFalse(row["verified"])

    def test_bluebubbles_is_the_adaptable_one(self):
        row = next(r for r in testapple.bridges() if r["bridge"] == "bluebubbles")
        self.assertIn("loop over ports", row["why"])


class TestTheCommand(unittest.TestCase):
    def run_cli(self, argv):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = testapple_cli.main(argv)
        return code, json.loads(buffer.getvalue())

    def test_a_bare_verb_names_the_ramps_and_the_lanes(self):
        code, said = self.run_cli([])
        self.assertEqual(code, 0)
        self.assertEqual(len(said["hosts"]), 4)
        self.assertIn("plan", said["verbs"])
        self.assertEqual(said["lanes"]["phone-number"]["state"], "abandoned")

    def test_hosts_one_by_name_and_unknown_by_name(self):
        code, said = self.run_cli(["hosts", "--host", "scaleway"])
        self.assertEqual((code, said["chip"]), (0, "M1"))
        code, said = self.run_cli(["hosts", "--host", "ovh"])
        self.assertEqual(code, 2)
        self.assertFalse(said["ok"])

    def test_plan_through_the_command(self):
        code, said = self.run_cli(["plan", "--host", "macduty", "--accounts", "10"])
        self.assertEqual(code, 0)
        self.assertEqual(len(said["accounts"]), 10)
        self.assertEqual(said["bridge"], "bluebubbles")

    def test_plan_that_cannot_fit_exits_two(self):
        code, said = self.run_cli(["plan", "--host", "scaleway", "--accounts", "99"])
        self.assertEqual(code, 2)
        self.assertIn("will not fit", said["why"])

    def test_lanes_and_refused_are_their_own_verbs(self):
        code, said = self.run_cli(["lanes"])
        self.assertEqual(code, 0)
        self.assertIn("phone-number", said["lanes"])
        code, said = self.run_cli(["refused"])
        self.assertIn("assume-apple-will-not-notice", said["refused"]["lane"])
        # the client refuses six things the lane never sees, and a verb that printed one half would lie by omission
        self.assertIn("delivered", said["refused"]["client"])
        self.assertIn("one-server-for-the-fleet", said["refused"]["client"])

    def test_explain_names_a_price_per_identity(self):
        self.assertIn("each", testapple.explain())
        self.assertIn("abandoned", testapple.explain())


class TestThePageSaysTheSame(unittest.TestCase):
    def page(self):
        return (ROOT / "readme.md").read_text(encoding="utf-8")

    def test_the_page_names_all_four_hosts(self):
        page = self.page().lower()
        for name in ("hostmyapple", "scaleway", "macstadium", "macduty"):
            self.assertIn(name, page)

    def test_the_page_names_both_bridges(self):
        page = self.page().lower()
        self.assertIn("bluebubbles", page)
        self.assertIn("airmessage", page)

    def test_the_page_says_the_esim_lane_is_abandoned(self):
        self.assertIn("abandoned", self.page().lower())

    def test_the_page_carries_the_cost_per_identity(self):
        self.assertIn("6.25", self.page())

    def test_the_page_does_not_claim_a_verified_price(self):
        self.assertIn("verified: false", self.page().lower())


class TestTheAddressIsTheWholeRequirement(unittest.TestCase):
    """a byo apple id needs a mac and an address. the esim and the handset belong to the other lane."""

    def setUp(self):
        import testapple
        self.ta = testapple

    def test_the_lane_names_only_what_it_actually_needs(self):
        lane = self.ta.lane("byo-apple-id")
        self.assertEqual(lane["state"], "this branch")
        self.assertEqual(lane["requires"], ["a mac", "an apple id", "an email address for that apple id"])

    def test_no_requirement_names_a_sim_an_esim_an_iphone_or_a_number(self):
        for need in self.ta.lane("byo-apple-id")["requires"]:
            for word in ("sim", "esim", "iphone", "phone", "number"):
                self.assertNotIn(word, need.lower(), f"{need} smuggles in {word}")

    def test_the_esim_lane_is_a_separate_fact_and_still_abandoned(self):
        self.assertEqual(self.ta.LANES["phone-number"]["state"], "abandoned")
        self.assertIn("esim", " ".join(self.ta.PHONE_NUMBER_LANE_NEEDS).lower())
        self.assertIn("iphone", " ".join(self.ta.PHONE_NUMBER_LANE_NEEDS).lower())

    def test_the_page_never_calls_this_a_fallback_or_the_next_best_thing(self):
        page = pathlib.Path("readme.md").read_text().lower()
        self.assertNotIn("next best thing", page)
        self.assertIn("not a consolation prize", page)
        self.assertIn("### an icloud address is the whole requirement", page)

    def test_the_old_spelling_still_answers(self):
        for alias in ("email-only", "email", "byo"):
            self.assertEqual(self.ta.lane(alias)["state"], "this branch", alias)
        self.assertIsNone(self.ta.lane("nonsense"))


def fake_bluebubbles(status=200, body='{"status":200,"message":"Message sent!","data":{"guid":"iMessage;-;abc"}}'):
    """the mac, as an opener: records the request and answers with what the client would."""
    seen = {}

    class Reply:
        def __init__(self):
            self.status = status
            self.body = body.encode()

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *said):
            return False

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data.decode()) if request.data else None
        return Reply()

    return opener, seen


class TestTheClientWasReadOffTheRoutes(unittest.TestCase):
    """bluebubbles was named as the bridge before anybody opened it, so these pin what the repo actually says."""

    def setUp(self):
        import bluebubbles
        self.bb = bluebubbles

    def fake(self, status=200, body='{"status":200,"message":"Message sent!","data":{"guid":"iMessage;-;abc"}}'):
        return fake_bluebubbles(status, body)

    def test_the_password_goes_in_the_query_because_the_middleware_reads_it_there(self):
        self.assertEqual(self.bb.AUTH_PARAM, "password")
        self.assertEqual(self.bb.AUTH_PARAMS, ("guid", "password", "token"))
        self.assertIn("password=pw", self.bb.url("http://mac:1234", "/message/text", "pw"))

    def test_the_routes_are_the_ones_the_repo_declares(self):
        self.assertEqual(self.bb.API_ROOT, "/api/v1")
        self.assertEqual(self.bb.SEND_PATH, "/message/text")
        self.assertEqual(self.bb.PING_PATH, "/ping")
        self.assertEqual(self.bb.QUERY_PATH, "/message/query")
        self.assertEqual(self.bb.NEW_CHAT_PATH, "/chat/new")

    def test_a_send_carries_a_temp_guid_because_apple_script_demands_one(self):
        opener, seen = self.fake()
        said = self.bb.send_text("http://mac:1234", "pw", "iMessage;-;+15551234567", "hi", opener=opener)
        self.assertTrue(said["sent"])
        self.assertTrue(seen["body"]["tempGuid"], "apple-script refuses a body with no tempGuid")
        self.assertEqual(seen["body"]["method"], "apple-script")
        self.assertEqual(seen["method"], "POST")
        self.assertIn("/api/v1/message/text?password=pw", seen["url"])

    def test_an_effect_switches_the_method_to_the_private_api_without_being_asked(self):
        opener, seen = self.fake()
        said = self.bb.send_text("http://mac:1234", "pw", "iMessage;-;+15551234567", "hi",
                                 effectId="com.apple.MobileSMS.expressivesend.impact", opener=opener)
        self.assertEqual(seen["body"]["method"], "private-api")
        self.assertEqual(said["method"], "private-api")

    def test_a_200_with_an_error_inside_is_not_a_sent_message(self):
        opener, _ = self.fake(body='{"status":200,"message":"Message Send Error","data":{"guid":"x","error":22}}')
        said = self.bb.send_text("http://mac:1234", "pw", "iMessage;-;+1", "hi", opener=opener)
        self.assertFalse(said["sent"])
        self.assertIn("inside a 200", said["why"])

    def test_a_missing_password_is_named_as_the_query_not_a_header(self):
        opener, _ = self.fake(status=401, body='{"status":401,"message":"Missing server password!"}')
        said = self.bb.ping("http://mac:1234", None, opener=opener)
        self.assertFalse(said["awake"])
        self.assertIn("query", said["why"])

    def test_a_throttled_address_is_not_retried(self):
        opener, _ = self.fake(status=429, body='{"status":429,"message":"Too many attempts"}')
        said = self.bb.ping("http://mac:1234", "pw", opener=opener)
        self.assertFalse(said["awake"])
        self.assertIn("longer", said["why"])

    def test_no_verb_ever_reports_delivered(self):
        opener, _ = self.fake()
        said = self.bb.send_text("http://mac:1234", "pw", "iMessage;-;+1", "hi", opener=opener)
        self.assertNotIn("delivered", json.dumps(said).replace("nothing here reports delivered", ""))

    def test_a_seat_is_a_server_and_a_fleet_is_a_loop(self):
        plan = testapple.plan("scaleway", 12)
        said = self.bb.fleet(plan["accounts"])
        self.assertEqual(said["count"], 12)
        self.assertEqual([row["port"] for row in said["seats"]], [seat["port"] for seat in plan["accounts"]])
        self.assertEqual(len({row["password"] for row in said["seats"]}), 12)

    def test_a_dead_seat_is_reported_as_asleep_not_as_sent(self):
        opener, _ = self.fake(status=401, body='{"status":401,"message":"no"}')
        plan = testapple.plan("scaleway", 3)
        said = self.bb.plan_check(plan["accounts"], opener=opener)
        self.assertEqual(len(said["asleep"]), 3)
        self.assertEqual(said["awake"], [])

    def test_the_refusals_name_the_claims_this_branch_will_not_make(self):
        for key in ("delivered", "one-server-for-the-fleet", "a-header-password",
                    "apple-script-without-a-temp-guid", "assume-the-private-api", "retry-through-a-throttle"):
            self.assertIn(key, self.bb.REFUSED)

    def test_the_source_is_a_commit_and_three_files_not_a_search_result(self):
        self.assertEqual(self.bb.SOURCE["commit"], "76d2b2e")
        self.assertTrue(self.bb.SOURCE["routes"].endswith("httpRoutes.ts"))
        self.assertTrue(self.bb.SOURCE["auth"].endswith("authMiddleware.ts"))


class TestTheAddressIsAnInboxYouAlreadyRun(unittest.TestCase):
    """the email lane mints mailboxes, and an apple id can be created with one, so identity and inbox are one."""

    def setUp(self):
        import testapple
        self.ta = testapple

    def test_one_address_per_seat_and_each_one_is_also_the_apple_id(self):
        said = self.ta.address_plan("carlyemail", 4, domain="agents.acme.dev")
        self.assertTrue(said["ok"])
        self.assertEqual([row["address"] for row in said["seats"]],
                         ["im01@agents.acme.dev", "im02@agents.acme.dev", "im03@agents.acme.dev",
                          "im04@agents.acme.dev"])
        for row in said["seats"]:
            self.assertEqual(row["apple_id"], row["address"])

    def test_no_two_seats_share_a_mailbox(self):
        seats = self.ta.address_plan("agentmail", 12)["seats"]
        self.assertEqual(len({row["address"] for row in seats}), 12)

    def test_every_source_names_where_it_was_read(self):
        for name, row in self.ta.ADDRESS_SOURCES.items():
            self.assertIn("source", row, name)
            self.assertIn("verified", row, name)
        self.assertIn("email_lane.py", self.ta.ADDRESS_SOURCES["carlyemail"]["source"])
        self.assertIn("email_lane.py", self.ta.ADDRESS_SOURCES["agentmail"]["source"])

    def test_the_icloud_row_is_the_one_nobody_has_done(self):
        self.assertFalse(self.ta.ADDRESS_SOURCES["icloud"]["verified"])
        self.assertTrue(self.ta.ADDRESS_SOURCES["carlyemail"]["verified"])

    def test_a_custom_domain_inbox_needs_a_domain(self):
        self.assertFalse(self.ta.address_plan("carlyemail", 2, domain="agents")["ok"])
        self.assertTrue(self.ta.address_plan("carlyemail", 2, domain="agents.example")["ok"])

    def test_an_unknown_source_is_refused_with_the_list(self):
        said = self.ta.address_plan("gmail", 2)
        self.assertFalse(said["ok"])
        self.assertIn("carlyemail", said["sources"])

    def test_two_factor_is_named_as_account_security_not_identity(self):
        fact = self.ta.APPLE_ACCOUNT_2FA
        self.assertIn("trusted phone number", fact["what"])
        self.assertIn("not the imessage identity", fact["not_the_identity"])
        self.assertIn("may still need one number once", fact["means"])

    def test_the_lane_points_at_the_address_source(self):
        lane = self.ta.lane("byo-apple-id")
        self.assertIn("email lane", lane["address_source"])
        self.assertIn("icloud", lane["address_source"])

    def test_the_refusals_cover_the_two_ways_this_goes_wrong(self):
        self.assertIn("one-address-two-identities", self.ta.REFUSED)
        self.assertIn("a-number-for-the-identity", self.ta.REFUSED)
        self.assertIn("an-icloud-address-only", self.ta.REFUSED)

    def test_the_command_prints_the_mailboxes(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = testapple_cli.main(["addresses", "--accounts", "3", "--domain", "a.example"])
        said = json.loads(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(len(said["seats"]), 3)
        self.assertEqual(said["two_factor"]["what"][:11], "apple id cr")

    def test_the_page_names_the_shared_address_and_the_wrinkle(self):
        page = pathlib.Path("readme.md").read_text()
        self.assertIn("the address can come from the email lane", page)
        self.assertIn("carlyemail", page)
        self.assertIn("apple's account security", page)


class TestTheTwoRoutesNobodyDrove(unittest.TestCase):
    """query and new chat were the two routes with no test, which is the same as two routes nobody drove."""

    def setUp(self):
        import bluebubbles as bb
        self.bb = bb

    def test_a_query_carries_the_paging_the_app_itself_sends(self):
        opener, seen = fake_bluebubbles(body='{"status":200,"data":[]}')
        said = self.bb.query_messages("http://mac:1234", "pw", limit=5, offset=10, opener=opener)
        self.assertTrue(said["ok"])
        self.assertEqual(seen["body"]["limit"], 5)
        self.assertEqual(seen["body"]["offset"], 10)
        self.assertEqual(seen["body"]["with"], ["chats", "handles"])
        self.assertIn("/api/v1/message/query?password=pw", seen["url"])

    def test_after_is_sent_only_when_it_is_asked_for(self):
        opener, seen = fake_bluebubbles(body='{"status":200,"data":[]}')
        self.bb.query_messages("http://mac:1234", "pw", opener=opener)
        self.assertNotIn("after", seen["body"], "an absent after must not be sent as null")
        self.bb.query_messages("http://mac:1234", "pw", after=99, opener=opener)
        self.assertEqual(seen["body"]["after"], 99)

    def test_a_query_returns_the_rows_and_says_whose_they_are(self):
        opener, _ = fake_bluebubbles(body='{"status":200,"data":[{"guid":"a"},{"guid":"b"}]}')
        said = self.bb.query_messages("http://mac:1234", "pw", opener=opener)
        self.assertEqual([row["guid"] for row in said["rows"]], ["a", "b"])
        self.assertIn("every seat", said["means"], "one mac's history is not the fleet's history")

    def test_a_new_chat_needs_an_address_and_does_not_call_the_mac_without_one(self):
        calls = []

        def opener(request, timeout=None):
            calls.append(request.full_url)
            raise AssertionError("the mac was called with no address")

        said = self.bb.new_chat("http://mac:1234", "pw", [], opener=opener)
        self.assertFalse(said["ok"])
        self.assertIn("at least one address", said["why"])
        self.assertEqual(calls, [])

    def test_a_new_chat_returns_the_guid_it_was_given(self):
        opener, seen = fake_bluebubbles(body='{"status":200,"data":{"guid":"iMessage;-;+15551234567"}}')
        said = self.bb.new_chat("http://mac:1234", "pw", ["+15551234567"], opener=opener)
        self.assertTrue(said["ok"])
        self.assertEqual(said["guid"], "iMessage;-;+15551234567")
        self.assertEqual(seen["body"], {"addresses": ["+15551234567"]})
        self.assertIn("/api/v1/chat/new?password=pw", seen["url"])

    def test_a_failed_new_chat_reports_no_guid(self):
        opener, _ = fake_bluebubbles(body='{"status":500,"message":"boom","data":{"error":1}}')
        said = self.bb.new_chat("http://mac:1234", "pw", ["+15551234567"], opener=opener)
        self.assertFalse(said["ok"])
        self.assertIsNone(said["guid"], "a guid from a failed chat is a chat that does not exist")


class TestNothingCanBeDroppedQuietly(unittest.TestCase):
    """the omni branch learned this the hard way: a test that walks a table cannot see an entry leave it."""

    def setUp(self):
        import bluebubbles as bb
        import testapple as ta
        self.ta, self.bb = ta, bb

    def test_the_four_ramps_are_four_and_the_page_says_four(self):
        self.assertEqual(sorted(self.ta.HOSTS),
                         ["hostmyapple", "macduty", "macstadium", "scaleway"])
        page = (ROOT / "readme.md").read_text(encoding="utf-8").lower()
        self.assertIn("the four ramps", page, "the heading counts the hosts, so a fifth would read as a fourth")

    def test_the_two_bridges_are_the_two_that_were_judged(self):
        self.assertEqual(sorted(self.ta.BRIDGES), ["airmessage", "bluebubbles"])

    def test_the_lane_and_its_aliases_name_only_lanes_that_exist(self):
        self.assertEqual(sorted(self.ta.LANES), ["byo-apple-id", "phone-number"])
        for old, new in self.ta.ALIASES.items():
            self.assertIn(new, self.ta.LANES, f"{old} points at {new}, which is not a lane")

    def test_the_address_sources_are_the_three_that_were_checked(self):
        self.assertEqual(sorted(self.ta.ADDRESS_SOURCES), ["agentmail", "carlyemail", "icloud"])

    def test_neither_half_can_lose_a_refusal(self):
        self.assertEqual(sorted(self.ta.REFUSED), [
            "a-number-for-the-identity", "a-number-you-do-not-own", "an-esim-lane", "an-icloud-address-only",
            "assume-apple-will-not-notice", "bulk-from-consumer-accounts", "green-bubble",
            "one-address-two-identities", "one-apple-id-across-accounts"])
        self.assertEqual(sorted(self.bb.REFUSED), [
            "a-header-password", "apple-script-without-a-temp-guid", "assume-the-private-api", "delivered",
            "one-server-for-the-fleet", "retry-through-a-throttle"])

    def test_the_source_commit_is_the_one_that_was_read(self):
        self.assertEqual(self.bb.SOURCE["repo"], "BlueBubblesApp/bluebubbles-server")
        self.assertEqual(self.bb.SOURCE["commit"], "76d2b2e")
        self.assertEqual(self.bb.AUTH_PARAMS, ("guid", "password", "token"))
        self.assertEqual(sorted(self.bb.METHODS), ["apple-script", "private-api"])


class TestThePageSaysWhatWasRead(unittest.TestCase):
    """the page used to say every price was a snippet; two are not, and a page that says the wrong thing is the bug."""

    def page(self):
        return (ROOT / "readme.md").read_text(encoding="utf-8")

    def test_the_page_names_the_three_that_were_read_and_the_one_that_is_not_published(self):
        """the page's job is to say which figure is a fact, which is a placeholder, and why the two differ."""
        page = " ".join(self.page().split())
        self.assertIn("three rows were read off the vendor's own page", page)
        for named in ("HostMyApple", "Scaleway", "MacDuty"):
            self.assertIn(named, page)
        self.assertIn("MacStadium publishes no price at all", page)
        self.assertIn("US$58 for an M1", page, "the corrected figure is on the page, not only in the dict")

    def test_the_page_no_longer_says_every_row_is_a_snippet(self):
        self.assertNotIn("every row is `verified: false`", self.page())

    def test_the_quoted_spec_line_carries_the_price_it_was_read_for(self):
        for row in testapple.hosts():
            if not row["verified"]:
                continue
            saw = str(row.get("saw") or "")
            self.assertIn("$" if row["currency"] == "USD" else "EUR", saw,
                          f"{row['host']} quotes a spec line that does not carry its own price")
            self.assertIn(str(int(row["monthly"])) if row["monthly"] == int(row["monthly"]) else f"{row['monthly']:.2f}",
                          saw.replace(",", ""), f"{row['host']} quotes a price that is not the one in the row")

    def test_a_read_row_cites_the_same_host_it_names_as_its_docs(self):
        for row in testapple.hosts():
            if not row["verified"]:
                continue
            self.assertIn(row["read_from"].split("/")[2].replace("www.", ""),
                          row["docs"].split("/")[2].replace("www.", ""),
                          f"{row['host']} was read off one site and points a reader at another")


if __name__ == "__main__":
    unittest.main(verbosity=2)
