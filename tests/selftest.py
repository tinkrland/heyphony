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
        self.assertEqual(testapple.LANES["email-only"]["state"], "this branch")
        self.assertIn("address", testapple.LANES["email-only"]["why"])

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
            self.assertIsInstance(row["monthly"], int)
            self.assertGreater(row["monthly"], 0)
            self.assertIn(row["currency"], ("EUR", "USD"))
            self.assertTrue(row["docs"].startswith("https://"))

    def test_cheapest_first(self):
        prices = [row["monthly"] for row in testapple.hosts()]
        self.assertEqual(prices, sorted(prices))

    def test_not_one_price_is_verified(self):
        for row in testapple.hosts():
            self.assertFalse(row["verified"], f"{row['host']} claims a price nobody read off the vendor page")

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
        self.assertIn("assume-apple-will-not-notice", said["refused"])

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
