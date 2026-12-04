"""Offline tests for spe_watermark.py: a scripted fake transport stands in for the SPE API.

    cd <skill>/scripts && python3 -m unittest test_spe_watermark -v
"""
import argparse, contextlib, io, json, os, sys, tempfile, time, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spe_watermark as w  # noqa: E402

WM = "https://wm.example/"   # what the fake transport hands back for a burned image
BURN, PUB = "/api/v1/ai-image/watermark", "/api/v1/ai-image/watermark/publish-to-ozon"
STORE, PRESET, WAREHOUSE = 41, 13, 1020005038361470


def item(offer, primary=1, gallery=3, status="price_sent", stock=100):
    """A product as SPE's /products/info returns it: a main image plus a gallery."""
    n = abs(hash(offer)) % 10 ** 6
    return {
        "offer_id": offer, "sku": str(6000000000 + n),
        "primary_image": ["https://ir/p-%s-%d.jpg" % (offer, i) for i in range(primary)],
        "images": ["https://ir/g-%s-%d.jpg" % (offer, i) for i in range(gallery)],
        "statuses": {"status": status},
        "stocks": {"stocks": [{"source": "fbs", "present": stock}] if stock is not None else []},
    }


def stamp_ago(seconds):
    """A journal timestamp from `seconds` ago, in the format the runner writes."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


def rehosted(p):
    """What the card looks like after Ozon took new images: different hosts, same count."""
    return dict(p, primary_image=["https://ir-21.ozone/new-p.jpg"], images=["https://ir-21.ozone/new-%d.jpg" % i for i in range(len(p["images"]))])


class FakeTransport:
    def __init__(self, products):
        self.products = products
        self.calls = []
        self.burn_fail = set()
        self.publish_error = None      # raised by publish-to-ozon
        self.every_error = None        # raised by every call (e.g. a 401)

    def calls_to(self, path):
        """Request bodies of the calls to exactly this path (query string ignored)."""
        return [body for method, p, body in self.calls if p.split("?")[0] == path]

    def call(self, method, path, body=None, timeout=60.0):
        self.calls.append((method, path, body))
        if self.every_error is not None:
            raise self.every_error
        if method == "POST" and path.startswith("/api/v1/ozon/products/info"):
            return [self.products[o] for o in body if o in self.products]
        if method == "GET" and path.startswith("/api/v1/ozon/products?"):
            return {"items": [{"offer_id": o, "product_id": 1} for o in self.products], "lastId": ""}
        if path == BURN:
            return {"success": True, "results": [
                {"original": u, "watermarked": WM + u, "success": u not in self.burn_fail,
                 "error": None if u not in self.burn_fail else "download timeout"} for u in body["imageUrls"]]}
        if path == PUB:
            if self.publish_error is not None:
                raise self.publish_error
            return {"success": True, "data": {"success": True, "productId": 1, "total": len(body["images"]),
                                              "uploaded": len(body["images"]), "results": [], "error": None}}
        if method == "PUT" and path.startswith("/api/v1/ozon/products/stocks"):
            return {"result": [{"offer_id": x["offer_id"], "updated": True, "errors": []} for x in body]}
        raise AssertionError("unexpected call %s %s" % (method, path))


class RunnerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self, products):
        self.t = FakeTransport(products)
        self.quiet()  # the runner prints progress; tests only look at state and calls
        return w.Runner(self.t, self.state_dir, STORE, PRESET, WAREHOUSE, sleep=lambda s: None)

    def quiet(self):
        self.out = io.StringIO()
        self._ctx = contextlib.redirect_stdout(self.out)
        self._ctx.__enter__()
        self.addCleanup(self._ctx.__exit__, None, None, None)

    def seed(self, offer, **steps):
        """Write a SKU's journal entry directly: seed("A", wm={...}, stock={...})."""
        state_path = os.path.join(self.state_dir, "state.json")
        state = json.load(open(state_path)) if os.path.exists(state_path) else {}
        state[offer] = dict(steps)
        json.dump(state, open(state_path, "w"))

    def published(self, offer, p):
        originals = p["primary_image"] + p["images"]
        ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
        return {"wm": {"status": "published", "at": ago, "pushed": len(originals), "watermarked": [WM + u for u in originals]},
                "meta": {"sku": p["sku"], "images_before": originals, "n_primary": len(p["primary_image"]), "n_gallery": len(p["images"])}}


class ImageList(unittest.TestCase):
    def test_main_image_first_then_gallery(self):
        p = item("A", primary=1, gallery=3)
        urls, n_prim, n_gal = w.image_list(p)
        self.assertEqual(urls, p["primary_image"] + p["images"])
        self.assertEqual((n_prim, n_gal), (1, 3))

    def test_single_image_card_is_just_the_main_image(self):
        p = item("A", primary=1, gallery=0)
        self.assertEqual(w.image_list(p)[0], p["primary_image"])

    def test_blanks_and_duplicates_are_dropped_keeping_first_position(self):
        p = {"primary_image": ["https://ir/a.jpg", ""], "images": ["https://ir/a.jpg", "https://ir/b.jpg", None]}
        self.assertEqual(w.image_list(p)[0], ["https://ir/a.jpg", "https://ir/b.jpg"])


class Run(RunnerCase):
    def test_burns_every_image_main_first_and_publishes_in_that_order(self):
        p = item("A", primary=1, gallery=3)
        r = self.runner({"A": p})
        self.assertEqual(r.run(["A"]), 0)
        order = [path.split("?")[0] for method, path, body in self.t.calls]
        self.assertEqual(order, ["/api/v1/ozon/products/info", BURN, PUB])
        expected = p["primary_image"] + p["images"]
        self.assertEqual(self.t.calls_to(BURN)[0], {"imageUrls": expected, "presetId": PRESET})
        self.assertEqual(self.t.calls_to(PUB)[0], {"storeId": STORE, "sku": p["sku"], "images": [WM + u for u in expected]})
        self.assertEqual(r.state["A"]["wm"]["status"], "published")
        self.assertEqual(r.state["A"]["meta"]["images_before"], expected)

    def test_a_published_sku_is_never_touched_again(self):
        p = item("A")
        r = self.runner({"A": rehosted(p)})
        self.seed("A", **{k: v for k, v in self.published("A", p).items() if k != "stock"})
        r.state = r.load_state()
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(self.t.calls, [])

    def test_skip_list_marks_a_sku_done_without_any_call(self):
        r = self.runner({"A": item("A")})
        self.assertEqual(r.run(["A"], skip=["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "skipped_already")
        self.assertEqual(self.t.calls, [])

    def test_partial_burn_failure_never_publishes(self):
        p = item("A", gallery=3)
        r = self.runner({"A": p})
        self.t.burn_fail = {p["images"][2]}
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(self.t.calls_to(PUB), [])
        self.assertEqual(r.state["A"]["wm"]["status"], "failed")

    def test_more_than_fifteen_images_never_gets_burned(self):
        """The publish endpoint stops at 15 images and a publish replaces the whole card,
        so sending fewer would delete pictures: refuse before burning anything."""
        p = item("A", primary=1, gallery=15)
        r = self.runner({"A": p})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(self.t.calls_to(BURN), [])
        self.assertEqual(r.state["A"]["wm"]["status"], "failed")
        self.assertIn("15", r.state["A"]["wm"]["detail"])

    def test_lost_publish_answer_is_unknown_not_failed(self):
        r = self.runner({"A": item("A")})
        self.t.publish_error = w.ApiError(0, "URLError", "POST", PUB)
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "unknown")

    def test_dangling_publish_is_marked_unknown_and_not_republished(self):
        p = item("A")
        r = self.runner({"A": p})
        self.seed("A", wm={"status": "publish_started", "watermarked": [WM + u for u in p["images"]]},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "unknown")
        self.assertEqual(self.t.calls_to(BURN), [])
        self.assertEqual(self.t.calls_to(PUB), [])

    def test_retry_lost_redoes_a_failed_sku_while_the_card_still_has_its_originals(self):
        p = item("A")
        r = self.runner({"A": p})
        ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1200))
        self.seed("A", wm={"status": "failed", "at": ago, "detail": "gateway timeout"},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        self.assertEqual(r.run(["A"], retry_lost=True), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")
        self.assertEqual(len(self.t.calls_to(PUB)), 1)

    def test_retry_lost_leaves_the_sku_alone_once_the_card_has_changed(self):
        p = item("A")
        r = self.runner({"A": rehosted(p)})
        ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1200))
        self.seed("A", wm={"status": "failed", "at": ago}, meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1200))
        self.assertEqual(r.run(["A"], retry_lost=True), 0)
        self.assertEqual(r.state["A"]["wm"], {"status": "failed", "at": ago})   # kept exactly as it was
        self.assertEqual(self.t.calls_to(BURN), [])
        self.assertEqual(self.t.calls_to(PUB), [])

    def test_retry_lost_waits_ten_minutes_because_ozon_may_still_be_processing(self):
        p = item("A")
        r = self.runner({"A": p})
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.seed("A", wm={"status": "failed", "at": now}, meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        self.assertEqual(r.run(["A"], retry_lost=True), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "failed")
        self.assertEqual(self.t.calls, [])

    def test_drafts_are_skipped_unless_asked_for(self):
        r = self.runner({"A": item("A", status="new"), "B": item("B", status="new")})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "skipped_draft")
        self.assertEqual(self.t.calls_to(BURN), [])
        self.assertEqual(r.run(["B"], include_drafts=True), 0)
        self.assertEqual(r.state["B"]["wm"]["status"], "published")

    def test_include_drafts_picks_up_skipped_drafts_without_a_reset(self):
        """A run that skipped the drafts leaves them as skipped_draft; once the user agrees,
        --include-drafts must take them instead of treating them as finished."""
        r = self.runner({"A": item("A", status="new")})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "skipped_draft")
        self.assertEqual(r.run(["A"], include_drafts=True), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")

    def test_stops_after_consecutive_failures(self):
        offers = ["A%d" % i for i in range(6)]
        r = self.runner({o: item(o) for o in offers})
        self.t.publish_error = w.ApiError(500, {"error": "Ozon API 调用失败: boom"}, "POST", PUB)
        self.assertEqual(r.run(offers, max_streak=3), w.EXIT_STREAK)
        self.assertEqual(len(self.t.calls_to(PUB)), 3)

    def test_invalid_token_stops_the_run_at_once(self):
        offers = ["A", "B"]
        r = self.runner({o: item(o) for o in offers})
        self.t.every_error = w.ApiError(401, {"error": "unauthorized"}, "POST", PUB)
        self.assertEqual(r.run(offers), w.EXIT_TOKEN)
        self.assertEqual(len(self.t.calls), 1)

    def test_limit_processes_only_that_many_unfinished_skus(self):
        offers = ["A", "B", "C"]
        r = self.runner({o: item(o) for o in offers})
        self.assertEqual(r.run(offers, limit=2), 0)
        self.assertEqual(sorted(o for o, st in r.state.items() if st["wm"]["status"] == "published"), ["A", "B"])


class JournalDetail(RunnerCase):
    def test_the_original_image_list_is_journalled(self):
        """state.json holds the only copy of the originals; the journal is its backup."""
        p = item("A")
        r = self.runner({"A": p})
        r.run(["A"])
        lines = [json.loads(x) for x in open(os.path.join(self.state_dir, "run.jsonl"))]
        orig = [x for x in lines if x["step"] == "originals"]
        self.assertEqual(len(orig), 1)
        self.assertEqual(orig[0]["images_before"], p["primary_image"] + p["images"])

    def test_the_publish_started_line_carries_what_was_pushed(self):
        p = item("A")
        r = self.runner({"A": p})
        r.run(["A"])
        lines = [json.loads(x) for x in open(os.path.join(self.state_dir, "run.jsonl"))]
        started = [x for x in lines if x["step"] == "wm" and x["status"] == "publish_started"]
        self.assertEqual(started[0]["pushed"], 4)
        self.assertEqual(len(started[0]["watermarked"]), 4)

    def test_a_dangling_publish_keeps_its_own_timestamp_and_what_was_pushed(self):
        """The 10-minute wait must count from the real attempt, not from the later bookkeeping."""
        p = item("A")
        r = self.runner({"A": p})
        t0 = stamp_ago(900)
        self.seed("A", wm={"status": "publish_started", "at": t0, "pushed": 4, "watermarked": [WM + str(i) for i in range(4)]},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        r.run(["A"])
        wm = r.state["A"]["wm"]
        self.assertEqual((wm["status"], wm["at"], wm["pushed"]), ("unknown", t0, 4))


class DraftsGoOnSaleLater(RunnerCase):
    def test_a_draft_that_went_on_sale_later_is_picked_up_by_an_ordinary_run(self):
        """skipped_draft is re-checked on every run: sellers finish their drafts eventually."""
        r = self.runner({"A": item("A", status="new")})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "skipped_draft")
        r.t.products["A"] = item("A", status="price_sent")
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")

    def test_a_draft_that_is_still_a_draft_stays_skipped(self):
        r = self.runner({"A": item("A", status="new")})
        r.run(["A"])
        calls = len(r.t.calls)
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "skipped_draft")
        self.assertEqual(len(r.t.calls) - calls, 1)            # one look at the card, nothing else


class StockAgain(RunnerCase):
    def setUp(self):
        super().setUp()
        self.p = item("A", stock=0)
        self.r = self.runner({"A": self.p})
        self.r.state["A"] = {"wm": {"status": "published", "at": stamp_ago(3600)},
                             "stock": {"status": "done", "at": stamp_ago(86400)}}
        self.r.save_state()

    def test_stock_is_judged_once_per_work_dir_by_default(self):
        self.assertEqual(self.r.stock(["A"]), 0)
        self.assertEqual(self.r.state["A"]["stock"]["at"], stamp_ago(86400))
        self.assertEqual(self.t.calls_to("/api/v1/ozon/products/stocks"), [])

    def test_again_rejudges_every_sku(self):
        """Sold out since yesterday: --again looks at the live stock once more."""
        self.assertEqual(self.r.stock(["A"], again=True), 0)
        self.assertEqual(len(self.t.calls_to("/api/v1/ozon/products/stocks")), 1)
        self.assertEqual(self.r.state["A"]["stock"]["status"], "done")

    def test_again_still_holds_back_skus_without_a_clean_watermark(self):
        self.r.state["A"]["wm"] = {"status": "unknown", "at": stamp_ago(3600)}
        self.r.save_state()
        self.assertEqual(self.r.stock(["A"], again=True), 0)
        self.assertEqual(self.r.state["A"]["stock"]["status"], "held")
        self.assertEqual(self.t.calls_to("/api/v1/ozon/products/stocks"), [])


class StaleBurn(RunnerCase):
    def seeded(self, live):
        p = item("A", gallery=3)
        r = self.runner({"A": live})
        self.seed("A", wm={"status": "burned", "at": stamp_ago(30 * 3600), "watermarked": [WM + "stale%d" % i for i in range(4)]},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        return p, r

    def test_a_burn_left_unpublished_for_a_day_is_done_again(self):
        """SPE keeps burned images for one day: resuming with yesterday's links would push dead ones."""
        p, r = self.seeded(item("A", gallery=3))
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(len(self.t.calls_to(BURN)), 1)
        self.assertEqual(self.t.calls_to(BURN)[0]["imageUrls"], p["primary_image"] + p["images"])
        self.assertEqual(r.state["A"]["wm"]["status"], "published")
        self.assertNotIn("stale", str(self.t.calls_to(PUB)))

    def test_a_stale_burn_is_not_redone_when_the_card_has_changed_since(self):
        p, r = self.seeded(rehosted(item("A", gallery=3)))
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "unknown")
        self.assertEqual(self.t.calls_to(BURN), [])
        self.assertEqual(self.t.calls_to(PUB), [])


class SkipRemembered(RunnerCase):
    def test_the_skip_list_is_remembered_across_runs(self):
        """Forgetting --skip on the resume would publish SKUs that were deliberately left alone."""
        r = self.runner({o: item(o) for o in "AB"})
        self.assertEqual(r.run(["A"], skip=["B"]), 0)      # B was never reached
        self.assertNotIn("B", r.state)
        calls_before = len(self.t.calls)
        self.assertEqual(r.run(["B"]), 0)
        self.assertEqual(r.state["B"]["wm"]["status"], "skipped_already")
        self.assertEqual(len(self.t.calls), calls_before)


class Report(RunnerCase):
    def test_lists_every_sku_that_is_not_cleanly_finished(self):
        r = self.runner({})
        ago = stamp_ago(3600)
        self.seed("A", wm={"status": "published", "at": ago})
        self.seed("B", wm={"status": "burned", "at": ago})
        self.seed("C", wm=None)
        self.seed("D", wm={"status": "failed", "at": ago, "detail": "boom"}, stock={"status": "held"})
        self.seed("E", wm={"status": "published", "at": ago}, reburn={"status": "failed"})
        r.state = r.load_state()
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(r.report(), 0)
        listed = [line.split(" ", 1)[1].strip().split(" ")[0]                 # strip the timestamp prefix
                  for line in self.out.getvalue().splitlines() if " | wm " in line]
        self.assertEqual(listed, ["B", "C", "D", "E"])


class KeptUnknowns(RunnerCase):
    def test_unknowns_that_are_kept_on_purpose_do_not_trip_the_failure_streak(self):
        """With --retry-lost a SKU whose card already changed is left alone on purpose. Five of
        those in a row are not five failures: nothing was attempted."""
        offers = ["A%d" % i for i in range(6)]
        r = self.runner({o: rehosted(item(o)) for o in offers})
        for o in offers:
            p = item(o)
            self.seed(o, wm={"status": "unknown", "at": stamp_ago(1200), "detail": "no definite answer"},
                       meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        self.assertEqual(r.run(offers, retry_lost=True, max_streak=3), 0)
        self.assertEqual(self.t.calls_to(BURN), [])
        kept = r.state["A0"]["wm"]
        self.assertEqual((kept["status"], kept["detail"]), ("unknown", "no definite answer"))   # original evidence survives


class BaselineGuard(RunnerCase):
    """products.json is the card as it was at inventory time, before anything was published."""

    def runner_with_baseline(self, live, at_inventory):
        """live: the cards as they are now; at_inventory: the same cards as they were at inventory."""
        r = self.runner(live)
        json.dump(list(at_inventory.values()), open(os.path.join(self.state_dir, "products.json"), "w"))
        return r

    def test_a_never_started_sku_whose_card_changed_since_inventory_is_not_burned(self):
        """A journal can roll back in a power cut. A card that no longer matches the inventory
        snapshot may already carry the watermark, and burning that again cannot be undone."""
        p = item("A")
        r = self.runner_with_baseline({"A": rehosted(p)}, {"A": p})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "unknown")
        self.assertIn("inventory", r.state["A"]["wm"]["detail"])
        self.assertEqual(self.t.calls_to(BURN), [])

    def test_a_card_that_still_matches_the_inventory_is_processed(self):
        p = item("A")
        r = self.runner_with_baseline({"A": p}, {"A": p})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")

    def test_without_a_baseline_the_run_goes_ahead(self):
        r = self.runner({"A": item("A")})
        self.assertEqual(r.run(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")


class StockHeldUntilWatermarked(RunnerCase):
    def seed_wm(self, r, offer, status):
        r.state[offer] = {"wm": {"status": status, "at": stamp_ago(3600)}} if status else {}
        r.save_state()

    def test_skus_without_a_clean_watermark_are_held(self):
        for status in (None, "burned", "publish_started", "error"):
            with self.subTest(status=status):
                r = self.runner({"A": item("A", stock=0)})
                self.seed_wm(r, "A", status)
                self.assertEqual(r.stock(["A"]), 0)
                self.assertEqual(r.state["A"]["stock"]["status"], "held")
                self.assertEqual(self.t.calls_to("/api/v1/ozon/products/stocks"), [])

    def test_skus_that_need_no_watermark_get_stock(self):
        for status in ("published", "skipped_already", "no_images"):
            with self.subTest(status=status):
                r = self.runner({"A": item("A", stock=0)})
                self.seed_wm(r, "A", status)
                self.assertEqual(r.stock(["A"]), 0)
                self.assertEqual(r.state["A"]["stock"]["status"], "done")


class SingleInstance(RunnerCase):
    def test_a_second_run_on_the_same_work_dir_refuses_to_start(self):
        """Two instances on one journal double-publish: the lock makes the second one back off."""
        first = self.runner({"A": item("A")})
        second = w.Runner(self.t, self.state_dir, STORE, PRESET, WAREHOUSE, sleep=lambda s: None)
        with first.locked():
            self.assertEqual(second.run(["A"]), w.EXIT_BUSY)
        self.assertEqual(self.t.calls, [])
        self.assertEqual(second.run(["A"]), 0)        # the lock died with the block
        self.assertEqual(second.state["A"]["wm"]["status"], "published")


class Reburn(RunnerCase):
    def test_burns_the_saved_originals_never_the_watermarked_copies_on_the_card(self):
        p = item("A", gallery=3)
        r = self.runner({"A": rehosted(p)})
        self.seed("A", **{k: v for k, v in self.published("A", p).items() if k != "stock"})
        r.state = r.load_state()
        self.assertEqual(r.reburn(["A"]), 0)
        originals = p["primary_image"] + p["images"]
        self.assertEqual(self.t.calls_to(BURN)[0]["imageUrls"], originals)
        self.assertEqual(self.t.calls_to(PUB)[0]["images"], [WM + u for u in originals])
        self.assertEqual(r.state["A"]["wm"]["status"], "published")

    def test_reburn_reports_failure_through_its_exit_code(self):
        p = item("A", gallery=3)
        r = self.runner({"A": rehosted(p)})
        self.seed("A", **{k: v for k, v in self.published("A", p).items() if k != "stock"})
        r.state = r.load_state()
        self.t.publish_error = w.ApiError(500, {"error": "Ozon API 调用失败: boom"}, "POST", PUB)
        self.assertEqual(r.reburn(["A"]), w.EXIT_FAILED)

    def test_refuses_a_sku_that_was_never_published(self):
        r = self.runner({})
        self.assertEqual(r.reburn(["A"]), 0)
        self.assertEqual(self.t.calls, [])


class Stock(RunnerCase):
    def test_sets_only_zero_stock_products_that_are_on_sale_one_request_each(self):
        r = self.runner({"A": item("A", stock=0), "B": item("B", stock=100),
                         "C": item("C", status="new", stock=0), "D": item("D", stock=None)})
        for o in "ABCD":                      # stock only follows a finished watermark
            r.state[o] = {"wm": {"status": "published", "at": stamp_ago(3600)}}
        r.save_state()
        self.assertEqual(r.stock(["A", "B", "C", "D"]), 0)
        puts = self.t.calls_to("/api/v1/ozon/products/stocks")
        self.assertEqual(puts, [[{"offer_id": "A", "stock": 100, "warehouse_id": WAREHOUSE}],
                                [{"offer_id": "D", "stock": 100, "warehouse_id": WAREHOUSE}]])
        self.assertEqual({o: r.state[o]["stock"]["status"] for o in "ABCD"},
                         {"A": "done", "B": "not_needed", "C": "not_eligible", "D": "done"})


class StockHeldBack(RunnerCase):
    def setUp(self):
        super().setUp()
        ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
        self.p = item("A", stock=0)
        self.r = self.runner({"A": self.p})
        self.seed("A", wm={"status": "failed", "at": ago}, meta={"sku": self.p["sku"], "images_before": []})
        self.r.state = self.r.load_state()

    def test_a_sku_whose_watermark_failed_is_held_back(self):
        self.assertEqual(self.r.stock(["A"]), 0)
        self.assertEqual(self.t.calls_to("/api/v1/ozon/products/stocks"), [])
        self.assertEqual(self.r.state["A"]["stock"]["status"], "held")

    def test_stock_is_set_anyway_when_asked_to(self):
        self.assertEqual(self.r.stock(["A"], anyway=True), 0)
        self.assertEqual(len(self.t.calls_to("/api/v1/ozon/products/stocks")), 1)
        self.assertEqual(self.r.state["A"]["stock"]["status"], "done")

    def test_a_held_sku_is_picked_up_by_a_later_stock_pass_once_published(self):
        self.assertEqual(self.r.stock(["A"]), 0)
        self.assertEqual(self.r.state["A"]["stock"]["status"], "held")
        self.r.state["A"]["wm"] = {"status": "published", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))}
        self.r.save_state()
        self.assertEqual(self.r.stock(["A"]), 0)
        self.assertEqual(self.r.state["A"]["stock"]["status"], "done")
        self.assertEqual(len(self.t.calls_to("/api/v1/ozon/products/stocks")), 1)


class StockReconcile(RunnerCase):
    def seeded(self, live_stock, previous):
        p = item("A", stock=live_stock)
        r = self.runner({"A": p})
        self.seed("A", wm={"status": "published", "at": stamp_ago(3600)}, meta={"sku": p["sku"], "images_before": []},
                   stock={"status": previous, "at": stamp_ago(3600)})
        r.state = r.load_state()
        return r

    def test_a_stock_update_whose_answer_was_lost_is_tried_again(self):
        r = self.seeded(live_stock=0, previous="unknown")
        self.assertEqual(r.stock(["A"]), 0)
        self.assertEqual(len(self.t.calls_to("/api/v1/ozon/products/stocks")), 1)
        self.assertEqual(r.state["A"]["stock"]["status"], "done")

    def test_a_stock_update_that_landed_despite_the_lost_answer_is_not_repeated(self):
        r = self.seeded(live_stock=100, previous="unknown")
        self.assertEqual(r.stock(["A"]), 0)
        self.assertEqual(self.t.calls_to("/api/v1/ozon/products/stocks"), [])
        self.assertEqual(r.state["A"]["stock"]["status"], "done")

    def test_a_failed_stock_update_gets_another_chance(self):
        r = self.seeded(live_stock=0, previous="failed")
        self.assertEqual(r.stock(["A"]), 0)
        self.assertEqual(r.state["A"]["stock"]["status"], "done")


class Confirm(RunnerCase):
    def seeded(self, live, status=None):
        p = item("A", gallery=3)
        if status:
            live = dict(live, statuses={"status": status})
        r = self.runner({"A": live})
        self.seed("A", wm={"status": "unknown", "at": stamp_ago(1200), "pushed": 4},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        return r

    def test_records_a_lost_answer_that_visibly_landed_as_published(self):
        r = self.seeded(rehosted(item("A", gallery=3)))
        self.assertEqual(r.confirm(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")
        self.assertEqual(r.state["A"]["wm"]["pushed"], 4)
        self.assertTrue(r.verify()[0]["ok"])

    def test_refuses_while_the_card_still_shows_the_originals(self):
        r = self.seeded(item("A", gallery=3))
        self.assertEqual(r.confirm(["A"]), w.EXIT_FAILED)
        self.assertEqual(r.state["A"]["wm"]["status"], "unknown")

    def test_refuses_while_the_card_is_still_processing(self):
        r = self.seeded(rehosted(item("A", gallery=3)), status="moderated")
        self.assertEqual(r.confirm(["A"]), w.EXIT_FAILED)
        self.assertEqual(r.state["A"]["wm"]["status"], "unknown")


class ResetUnskips(RunnerCase):
    def test_reset_also_takes_a_sku_out_of_the_remembered_skip_list(self):
        r = self.runner({o: item(o) for o in "AB"})
        self.assertEqual(r.run(["A"], skip=["B"]), 0)
        r.reset(["B"])
        self.assertEqual(r.run(["B"]), 0)
        self.assertEqual(r.state["B"]["wm"]["status"], "published")


def cli(work, stub, *argv):
    """Run the real command line against a stubbed transport; -> (exit code, captured output)."""
    token = work.rstrip("/") + ".token"          # a sibling of the work dir, which may not exist yet
    open(token, "w").write("not-a-real-token")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
            mock.patch.object(w, "HttpTransport", return_value=stub):
        try:
            code = w.main(["--store-id", "41", "--preset-id", "13", "--token-file", token,
                           "--work-dir", work, "--base-url", "http://127.0.0.1:9", "--sleep", "0", *argv])
        except SystemExit as e:                     # a usage error ends the process with its code
            code = e.code
    return code, out.getvalue()


class CliVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = os.path.join(self.tmp.name, "work")
        os.makedirs(self.work)

    def test_verify_without_only_checks_the_whole_journal(self):
        """A missing --only used to reach the runner as an empty list, so `verify` reported
        '0 checked, 0 bad' for a store with a short card."""
        p = item("P", gallery=3)
        short = dict(rehosted(p), images=rehosted(p)["images"][:2])
        json.dump({"P": {"wm": {"status": "published", "at": stamp_ago(3600), "pushed": 4},
                         "meta": {"sku": p["sku"], "images_before": p["primary_image"] + p["images"]}}},
                  open(os.path.join(self.work, "state.json"), "w"))
        stub = FakeTransport({"P": short})
        code, out = cli(self.work, stub, "verify")
        self.assertEqual(code, 0)
        self.assertEqual(len(stub.calls), 1)
        self.assertIn('"ok": false', out)
        self.assertIn("1 checked", out)


class CliTokenExpired(unittest.TestCase):
    def test_401_comes_back_as_exit_code_3_for_every_command(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = os.path.join(tmp.name, "work")
        os.makedirs(work)
        json.dump({"A": {"wm": {"status": "unknown", "at": stamp_ago(1200)},
                         "meta": {"sku": "6000000001", "images_before": ["https://ir/a-0.jpg"]}}},
                  open(os.path.join(work, "state.json"), "w"))
        for argv in (("inventory",), ("verify",), ("confirm", "--only", "A")):
            with self.subTest(argv=argv):
                stub = FakeTransport({})
                stub.every_error = w.ApiError(401, {"error": "unauthorized"}, "POST", "/x")
                code, out = cli(work, stub, *argv)
                self.assertEqual(code, w.EXIT_TOKEN)
                self.assertIn("token", out)

    def test_a_missing_token_file_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as caught:
            w.read_token("/nonexistent/path/to/token")
        self.assertEqual(caught.exception.code, w.EXIT_USAGE)


class StockNeedsAList(unittest.TestCase):
    def test_stock_without_inventory_or_only_is_a_usage_error_not_a_traceback(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = os.path.join(tmp.name, "work")
        os.makedirs(work)
        code, out = cli(work, FakeTransport({}), "stock", "--warehouse-id", str(WAREHOUSE))
        self.assertEqual(code, w.EXIT_USAGE)
        self.assertIn("inventory", out)
        self.assertNotIn("Traceback", out)


class InventorySummary(unittest.TestCase):
    def test_inventory_reports_the_total_number_of_pictures(self):
        stub = FakeTransport({"A": item("A", primary=1, gallery=3), "B": item("B", primary=1, gallery=1)})
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        runner = w.Runner(stub, tmp.name, STORE, PRESET, WAREHOUSE, sleep=lambda s: None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = w.cmd_inventory(runner, argparse.Namespace())
        self.assertEqual(code, 0)
        self.assertIn("2 products", out.getvalue())
        self.assertIn("6 images", out.getvalue())


class DocumentedWorkflow(unittest.TestCase):
    """The whole flow, typed the way SKILL.md writes it, through the real command line."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = os.path.join(self.tmp.name, "work")        # does not exist yet: a fresh journal
        self.a, self.b = item("A", stock=0), item("B", stock=100)
        self.d, self.s = item("D", status="new", stock=0), item("S")
        self.stub = FakeTransport({p["offer_id"]: p for p in (self.a, self.b, self.d, self.s)})

    def cli(self, *argv):
        return cli(self.work, self.stub, *argv)

    def state(self):
        path = os.path.join(self.work, "state.json")
        if not os.path.exists(path):               # a refused first run writes nothing at all
            return {}
        with open(path) as f:
            return json.load(f)

    def test_from_inventory_to_stock(self):
        code, out = self.cli("inventory")
        self.assertEqual((code, os.path.exists(os.path.join(self.work, "products.json"))), (0, True))
        self.assertIn("4 products", out)

        code, out = self.cli("run", "--only", "A", "--stop-after-burn")          # no --new on an empty journal
        self.assertEqual(code, w.EXIT_USAGE)
        self.assertNotIn("A", self.state())

        code, out = self.cli("run", "--new", "--only", "A", "--stop-after-burn")
        self.assertEqual((code, self.state()["A"]["wm"]["status"]), (0, "burned"))
        self.assertIn(WM, out)                                                   # the hosted picture to look at
        self.assertEqual(self.stub.calls_to(PUB), [])                            # nothing published yet

        code, out = self.cli("run", "--only", "A")
        self.assertEqual((code, self.state()["A"]["wm"]["status"]), (0, "published"))
        self.stub.products["A"] = rehosted(self.a)                                # Ozon has processed the card

        code, out = self.cli("verify", "--all")
        self.assertEqual(code, 0)
        self.assertIn('"ok": true', out)
        self.assertIn('"main_image"', out)

        code, out = self.cli("run", "-v", "--skip", "S")
        self.assertEqual(code, 0)
        st = self.state()
        self.assertEqual([st[o]["wm"]["status"] for o in "ABDS"],
                         ["published", "published", "skipped_draft", "skipped_already"])
        self.assertEqual(self.stub.calls_to(BURN)[1]["imageUrls"], self.b["primary_image"] + self.b["images"])
        self.assertTrue(os.path.exists(os.path.join(self.work, "skip.json")))
        self.stub.products["B"] = rehosted(self.b)

        code, out = self.cli("report")
        self.assertEqual((code, " | wm " in out), (0, False))                    # nothing left over

        calls = len(self.stub.calls)
        code, out = self.cli("run", "--retry-lost")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.stub.calls), calls + 1)                        # only the draft was looked at

        code, out = self.cli("confirm", "--only", "A")
        self.assertEqual(code, w.EXIT_FAILED)                                    # A was never in doubt

        burns = len(self.stub.calls_to(BURN))
        code, out = self.cli("reburn", "--only", "A")
        self.assertEqual((code, len(self.stub.calls_to(BURN))), (0, burns + 1))

        code, out = self.cli("--warehouse-id", str(WAREHOUSE), "stock")
        self.assertEqual(code, 0)
        self.assertEqual({o: self.state()[o]["stock"]["status"] for o in "ABDS"},
                         {"A": "done", "B": "not_needed", "D": "held", "S": "not_needed"})

        code, out = self.cli("verify")
        self.assertEqual(code, 0)
        self.assertIn("4 checked", out)

        code, out = self.cli("reset", "--only", "D")
        self.assertEqual((code, "D" in self.state()), (0, False))

        self.stub.products["D"] = item("D", status="price_sent", stock=0)        # the seller finished the draft
        code, out = self.cli("run")
        self.assertEqual((code, self.state()["D"]["wm"]["status"]), (0, "published"))

        code, out = self.cli("--warehouse-id", str(WAREHOUSE), "stock")
        self.assertEqual(self.state()["D"]["stock"]["status"], "done")
        self.assertEqual(self.state()["S"]["wm"]["status"], "skipped_already")  # the skip list survived


class FreshJournalGuard(unittest.TestCase):
    def test_a_run_on_an_empty_work_dir_needs_an_explicit_new(self):
        """Wrong store or preset id, or a deleted journal: an empty dir would treat a watermarked
        store as untouched and burn the watermarked pictures a second time."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        token = os.path.join(tmp.name, "token")
        open(token, "w").write("not-a-real-token")
        work = os.path.join(tmp.name, "work")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = w.main(["--store-id", "41", "--preset-id", "13", "--token-file", token,
                           "--work-dir", work, "--base-url", "http://127.0.0.1:9", "run"])
        self.assertEqual(code, w.EXIT_USAGE)
        self.assertFalse(os.path.exists(os.path.join(work, "run.jsonl")))
        self.assertIn("--new", out.getvalue())


class Verify(RunnerCase):
    def test_flags_cards_that_are_short_or_still_unchanged(self):
        p, q = item("P", gallery=3), item("Q", gallery=3)
        short = dict(rehosted(p), images=rehosted(p)["images"][:2])
        r = self.runner({"P": short, "Q": rehosted(q), "U": item("U")})
        for o, prod in (("P", p), ("Q", q), ("U", item("U"))):
            self.seed(o, **{k: v for k, v in self.published(o, prod).items() if k != "stock"})
        r.state = r.load_state()
        rows = {row["offer"]: row for row in r.verify()}
        self.assertFalse(rows["P"]["ok"])            # pushed 4, card shows 3
        self.assertTrue(rows["Q"]["ok"])
        self.assertFalse(rows["U"]["ok"])            # published, but the card still has the originals


class ConfirmAfterFailure(RunnerCase):
    def test_a_failed_publish_whose_card_changed_can_also_be_confirmed(self):
        p = item("A", gallery=3)
        r = self.runner({"A": rehosted(p)})
        self.seed("A", wm={"status": "failed", "at": stamp_ago(1200), "detail": "gateway timeout", "pushed": 4},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        self.assertEqual(r.confirm(["A"]), 0)
        self.assertEqual(r.state["A"]["wm"]["status"], "published")


class VerifyShowsTheMainImage(RunnerCase):
    def test_each_row_carries_the_link_of_the_main_image_now_on_the_card(self):
        """Looking at the main picture is how a single watermark is told from a double one."""
        p = item("A", gallery=3)
        live = rehosted(p)
        r = self.runner({"A": live})
        self.seed("A", wm={"status": "published", "at": stamp_ago(3600), "pushed": 4},
                   meta={"sku": p["sku"], "images_before": p["primary_image"] + p["images"]})
        r.state = r.load_state()
        self.assertEqual(r.verify()[0]["main_image"], live["primary_image"][0])


class Reset(RunnerCase):
    def test_clears_the_history_so_the_next_run_starts_from_the_current_card(self):
        p = item("A")
        r = self.runner({"A": rehosted(p)})
        self.seed("A", **{k: v for k, v in self.published("A", p).items() if k != "stock"})
        r.state = r.load_state()
        r.reset(["A"])
        self.assertEqual(r.load_state(), {})


if __name__ == "__main__":
    unittest.main()
