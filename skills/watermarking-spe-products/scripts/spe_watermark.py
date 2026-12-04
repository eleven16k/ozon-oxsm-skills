#!/usr/bin/env python3
"""Watermark the products of one Ozon store through the SPE API, one SKU at a time.

    inventory   list the store's products straight from Ozon and save them
    run         per SKU: read the live card -> burn main image + gallery -> publish (resumable)
    reburn      burn the ORIGINALS again for cards that lost an image, and publish
    confirm     record a failed/lost publish as published once its card visibly changed
    stock       give SKUs that have no stock some (run it after the watermark pass)
    verify      re-read every card and compare it with what was pushed
    reset       forget SKUs so the next run starts from their current card
    report      summarise the journal without calling anything

`run` refuses to start on an empty work dir unless --new says this store was never watermarked
with this preset: a fresh journal cannot tell, and burning watermarked pictures twice cannot be undone.

Every step is journalled in <work-dir>/state.json and run.jsonl: an interrupted run resumes
without redoing finished SKUs, and a publish whose answer was lost is never repeated blindly.
Standard library only (python3 >= 3.8).
"""
import argparse, calendar, collections, contextlib, json, os, sys, time, urllib.error, urllib.request
try:
    import fcntl
except ImportError:  # Windows: then the lock simply never blocks
    fcntl = None

DEFAULT_BASE_URL = "https://api.oxsm.gz.cn"
WORK_ROOT = os.path.expanduser("~/.spe-watermark")
TOKEN_FILE_DEFAULT = os.path.join(WORK_ROOT, "token")
# the gateway answered instead of the backend, or nobody answered: a publish may still have landed
NO_ANSWER = (0, 502, 503, 504, 524)
WM_FINAL = ("published", "failed", "unknown", "skipped_already", "skipped_draft", "no_images", "gone")
LOST = ("failed", "unknown")
STOCK_FINAL = ("done", "failed", "unknown", "not_needed", "not_eligible")
MAX_IMAGES = 15          # publish-to-ozon refuses more
HOSTED_TTL = 20 * 3600   # SPE deletes burned images after a day (watermark.storage.ttl-days: 1)
WM_CLEAN = ("published", "skipped_already", "skipped_draft", "no_images", "gone")   # nothing left to do
WATERMARKED = ("published", "skipped_already", "no_images")   # pictures settled: stock may follow
RETRY_AFTER = 600        # seconds: an import that timed out can still finish on Ozon's side
PUBLISH_SETTLES = 600    # seconds after a publish during which the card may still be validating
EXIT_OK, EXIT_USAGE, EXIT_TOKEN, EXIT_STREAK, EXIT_BUSY, EXIT_FAILED = 0, 2, 3, 4, 5, 6
STAMP = "%Y-%m-%dT%H:%M:%SZ"


class ApiError(Exception):
    """status = 0 means no HTTP response at all (timeout, reset): the outcome is unknown."""

    def __init__(self, status, body, method, path):
        self.status, self.body = status, body
        super().__init__("%s %s -> %s %s" % (method, path, status, str(body)[:300]))


def now():
    return time.strftime(STAMP, time.gmtime())


def say(msg):
    print("%s %s" % (now(), msg), flush=True)


def err_text(body):
    if isinstance(body, dict):
        e = body.get("error")
        if isinstance(e, dict):
            e = e.get("message") or json.dumps(e, ensure_ascii=False)
        return str(e or body.get("message") or json.dumps(body, ensure_ascii=False))[:400]
    return str(body)[:400]


def seconds_since(stamp):
    try:
        return time.time() - calendar.timegm(time.strptime(stamp, STAMP))
    except (TypeError, ValueError):
        return float("inf")


def image_list(item):
    """Main image first, then the gallery, without blanks or repeats.

    On Ozon a card's pictures are primary_image (the main one) plus images (the rest). An import
    that carries only the gallery makes Ozon drop the current main image and promote gallery[0],
    so every publish here carries the whole list with the main image in front.
    """
    prim = [u for u in (item.get("primary_image") or []) if u]
    gal = [u for u in (item.get("images") or []) if u]
    out = []
    for u in prim + gal:
        if u not in out:
            out.append(u)
    return out, len(prim), len(gal)


def sku_of(item):
    return str(item.get("sku") or item.get("skuValue") or (item.get("sources") or [{}])[0].get("sku") or "")


def status_of(item):
    return (item.get("statuses") or {}).get("status") or ""


def stock_of(item):
    return sum(int(r.get("present") or 0) for r in (item.get("stocks") or {}).get("stocks") or [])


def classify_publish(outcome, pushed):
    """-> (status, detail) for one publish-to-ozon call.

    published  Ozon took every image
    failed     SPE or Ozon said no; nothing was submitted, or Ozon rejected the import
    unknown    the answer never arrived or SPE gave up polling: Ozon may or may not have it
    """
    if isinstance(outcome, ApiError):
        msg = err_text(outcome.body)
        if outcome.status in NO_ANSWER:
            return "unknown", "no definite answer (HTTP %s): %s" % (outcome.status, msg)
        if outcome.status == 500 and ("轮询超时" in msg or "被中断" in msg):
            return "unknown", msg
        return "failed", msg
    data = outcome.get("data") if isinstance(outcome, dict) else None
    if not isinstance(outcome, dict) or not outcome.get("success") or not data:
        return "failed", err_text(outcome)
    if int(data.get("uploaded") or 0) == pushed == int(data.get("total") or -1):
        return "published", None
    return "failed", data.get("error") or "Ozon accepted %s/%s images" % (data.get("uploaded"), pushed)


class HttpTransport:
    """One SPE request per call, no retries (the Runner decides when to repeat).

    Auth: X-API-Key when api_key is given (service key, recommended),
    otherwise Authorization: Bearer with the JWT from --token-file.
    """

    def __init__(self, token, base_url=DEFAULT_BASE_URL, api_key=None):
        self.token, self.base_url = token, base_url.rstrip("/")
        self.api_key = (api_key or "").strip()

    def call(self, method, path, body=None, timeout=60.0):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if self.api_key:
            req.add_header("X-API-Key", self.api_key)
        else:
            req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = raw.decode("utf-8", "replace")
            raise ApiError(e.code, parsed, method, path) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            raise ApiError(0, e.__class__.__name__, method, path) from None


class Runner:
    def __init__(self, transport, state_dir, store_id, preset_id, warehouse_id=None,
                 sleep=time.sleep, stock_target=100, log=say, pause=2.0):
        os.makedirs(state_dir, exist_ok=True)
        self.t, self.dir = transport, state_dir
        self.store_id, self.preset_id, self.warehouse_id = store_id, preset_id, warehouse_id
        self.stock_target, self.sleep, self.log, self.pause = stock_target, sleep, log, pause
        self.state_path = os.path.join(state_dir, "state.json")
        self.journal_path = os.path.join(state_dir, "run.jsonl")
        self.skip_path = os.path.join(state_dir, "skip.json")
        self._baseline = None
        self.state = self.load_state()

    # ---------- journal ----------
    def load_state(self):
        if os.path.exists(self.state_path):
            with open(self.state_path) as f:
                return json.load(f)
        return {}

    def save_state(self):
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)

    @contextlib.contextmanager
    def locked(self):
        """One instance per work dir: two of them would publish the same SKU twice. The lock is an
        OS file lock, so it goes away by itself when a run crashes or is killed."""
        os.makedirs(self.dir, exist_ok=True)
        handle = open(os.path.join(self.dir, ".lock"), "a+")
        try:
            if fcntl is not None:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    yield False
                    return
            yield True
        finally:
            handle.close()

    def _exclusive(self, work):
        with self.locked() as mine:
            if not mine:
                self.log("another instance is already working in %s: this one does nothing" % self.dir)
                return EXIT_BUSY
            return work()

    def journal(self, event):
        with open(self.journal_path, "a") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def step(self, offer, name, status, detail=None, at=None, **extra):
        """Record one step of one SKU in state.json and in the journal. `at` overrides the
        timestamp, so bookkeeping that catches up with an earlier attempt keeps its time."""
        rec = {"status": status, "at": at or now(), "detail": detail}
        rec.update(extra)
        self.state.setdefault(offer, {})[name] = rec
        self.save_state()
        self.journal({"at": rec["at"], "offer": offer, "step": name, **rec})
        return rec

    # ---------- SPE calls ----------
    def live_info(self, offer):
        """Fresh card straight from Ozon; None if the offer is no longer there."""
        last = None
        for attempt in range(5):
            try:
                items = self.t.call("POST", "/api/v1/ozon/products/info?storeId=%d" % self.store_id,
                                    body=[offer], timeout=90)
                return (items or [None])[0]
            except ApiError as e:
                if e.status == 401:
                    raise
                last = e
                self.sleep(4 * (attempt + 1))
        raise last

    def wait_price_sent(self, offer, max_s=300):
        """After a publish the card goes offer_validated -> moderated -> price_sent (~90 s), and
        Ozon only accepts stock once it is price_sent again."""
        t0 = time.time()
        while True:
            item = self.live_info(offer)
            if not item or status_of(item) == "price_sent" or time.time() - t0 > max_s:
                return item
            self.sleep(15)

    def burn(self, urls):
        """Hosted watermarked URLs, same order as the input. Raises RuntimeError if any image fails:
        a card must never be published with fewer pictures than it had."""
        last = None
        for attempt in range(3):
            try:
                r = self.t.call("POST", "/api/v1/ai-image/watermark", timeout=600,
                                body={"imageUrls": urls, "presetId": self.preset_id})
            except ApiError as e:
                if e.status == 401:
                    raise
                last = "HTTP %s %s" % (e.status, err_text(e.body))
            else:
                results = r.get("results") or []
                if len(results) == len(urls) and all(x.get("success") for x in results):
                    return [x["watermarked"] for x in results]
                failed = ["#%s %s" % (i, (x.get("error") or "")[:120])
                          for i, x in enumerate(results) if not x.get("success")]
                last = ("burn failed for %d/%d images: %s" % (len(failed), len(urls), "; ".join(failed)[:300])
                        if results else "empty burn response")
            self.log("      burn attempt %d/3 not clean: %s" % (attempt + 1, last))
            self.sleep(5 * (attempt + 1))
        raise RuntimeError(last)

    def publish(self, sku, urls):
        try:
            r = self.t.call("POST", "/api/v1/ai-image/watermark/publish-to-ozon", timeout=540,
                            body={"storeId": self.store_id, "sku": sku, "images": urls})
        except ApiError as e:
            if e.status == 401:
                raise
            return classify_publish(e, len(urls))
        return classify_publish(r, len(urls))

    def set_stock(self, offer):
        try:
            r = self.t.call("PUT", "/api/v1/ozon/products/stocks?storeId=%d" % self.store_id, timeout=60,
                            body=[{"offer_id": offer, "stock": self.stock_target, "warehouse_id": self.warehouse_id}])
        except ApiError as e:
            if e.status in NO_ANSWER:
                return "unknown", err_text(e.body)
            return "failed", err_text(e.body)
        rows = (r or {}).get("result") or []
        row = next((x for x in rows if x.get("offer_id") == offer), rows[0] if rows else {})
        if row.get("updated") is True and not row.get("errors"):
            return "done", None
        return "failed", json.dumps(row, ensure_ascii=False)[:300]

    # ---------- discovery ----------
    def list_products(self):
        items, last_id, pages = [], None, 0
        while True:
            q = "/api/v1/ozon/products?storeId=%d&limit=100&visibility=ALL" % self.store_id
            q += "" if last_id is None else "&lastId=%s" % last_id
            r = self.t.call("GET", q, timeout=60)
            batch = (r or {}).get("items") or []
            items.extend(batch)
            nxt = (r or {}).get("lastId")
            if not batch or not nxt or str(nxt) == str(last_id) or pages > 50:
                return items
            last_id, pages = nxt, pages + 1
            self.sleep(0.5)

    def fetch_details(self, offers):
        out = []
        for i in range(0, len(offers), 100):
            out.extend(self.t.call("POST", "/api/v1/ozon/products/info?storeId=%d" % self.store_id,
                                   body=offers[i:i + 100], timeout=120) or [])
            self.sleep(0.5)
        return out

    def inventory(self):
        """-> the store's live products, newest field first; also saves them to products.json."""
        offers = [i.get("offer_id") for i in self.list_products() if i.get("offer_id")]
        products = [p for p in self.fetch_details(offers) if p and p.get("offer_id")]
        products.sort(key=lambda p: (status_of(p) != "price_sent", p.get("created_at") or "", p["offer_id"]))
        with open(os.path.join(self.dir, "products.json"), "w") as f:
            json.dump(products, f, ensure_ascii=False)
        return products

    # ---------- watermark ----------
    def baseline(self):
        """offer_id -> the card's pictures at inventory time (products.json), for SKUs this journal
        has not recorded yet. Empty when there was no inventory."""
        if self._baseline is None:
            self._baseline = {}
            try:
                with open(os.path.join(self.dir, "products.json")) as f:
                    self._baseline = {p["offer_id"]: image_list(p)[0] for p in json.load(f) if p and p.get("offer_id")}
            except (OSError, ValueError, KeyError, TypeError):
                self._baseline = {}
        return self._baseline

    def _retry_guard(self, offer, wm):
        """Decide whether a failed/unknown publish may be redone. Returns the record to keep, or
        None when the SKU is safe to start over from its original images."""
        meta = self.state[offer].get("meta") or {}
        if seconds_since(wm.get("at")) < RETRY_AFTER or not meta.get("images_before"):
            return wm
        item = self.live_info(offer)
        if item and set(image_list(item)[0]) != set(meta["images_before"]):
            # leave the record exactly as it was: its time and error text are the evidence
            self.log("      %s: earlier attempt reported %s, but the card has changed since. Kept as it is; "
                     "look at the card and use confirm or reburn" % (offer, wm["status"]))
            return wm
        if item and status_of(item) != "price_sent":
            return wm                      # Ozon is still working on the card: look again later
        self.log("      earlier attempt reported %s and the card is untouched: redoing it" % wm["status"])
        self.state[offer].pop("wm", None)
        self.save_state()
        return None

    def watermark_step(self, offer, skip=False, retry_lost=False, include_drafts=False, stop_after_burn=False):
        st = self.state.setdefault(offer, {})
        wm = st.get("wm") or {}
        if wm.get("status") == "publish_started":
            # a previous run died between "publishing" and a journaled answer: the outcome is unknowable here.
            # Keep that attempt's own time (the retry wait counts from it) and what it pushed.
            wm = self.step(offer, "wm", "unknown", "run interrupted while publish was in flight",
                           at=wm.get("at"), watermarked=wm.get("watermarked"), pushed=wm.get("pushed"))
        # skipped_draft is re-checked on every run: sellers finish their drafts sooner or later
        if wm.get("status") in WM_FINAL and wm["status"] != "skipped_draft" \
                and not (retry_lost and wm["status"] in LOST):
            return wm
        if skip:
            return self.step(offer, "wm", "skipped_already", "listed in --skip: already watermarked with this preset")
        if retry_lost and wm.get("status") in LOST:
            kept = self._retry_guard(offer, wm)
            if kept is not None:
                return kept
            wm = {}

        if wm.get("status") == "burned" and seconds_since(wm.get("at")) > HOSTED_TTL:
            # The hosted links are dead by now (SPE deletes them after a day). The card was never
            # published to, so start over from it, unless it changed in the meantime.
            item = self.live_info(offer)
            before = (st.get("meta") or {}).get("images_before") or []
            if item and before and set(image_list(item)[0]) != set(before):
                return self.step(offer, "wm", "unknown",
                                 "burned over a day ago and the card has changed since: not published",
                                 at=wm.get("at"), watermarked=wm.get("watermarked"),
                                 pushed=len(wm.get("watermarked") or []))
            self.log("      %s was burned over a day ago and never published: burning again" % offer)
            self.state[offer].pop("wm", None)
            self.save_state()
            wm = {}

        if wm.get("status") != "burned":
            item = self.live_info(offer)
            if not item or not item.get("offer_id"):
                return self.step(offer, "wm", "gone", "not returned by /products/info")
            # publishing re-sends the whole card, which turns a not-yet-on-sale offer into a live one
            if status_of(item) != "price_sent" and not include_drafts:
                return self.step(offer, "wm", "skipped_draft",
                                 "Ozon status is %r, not on sale (use --include-drafts to publish anyway)" % status_of(item))
            urls, n_prim, n_gal = image_list(item)
            known = (st.get("meta") or {}).get("images_before") or self.baseline().get(offer)
            if known and set(urls) != set(known):
                # the journal says this SKU was never published to, yet the card is not what it was at
                # inventory: the journal may have rolled back (power cut) or someone changed the pictures.
                # Burning watermarked pictures a second time cannot be undone, so look first.
                return self.step(offer, "wm", "unknown",
                                 "the card no longer shows the pictures recorded at inventory: not burned. "
                                 "Look at the card; if they are originals, re-run inventory")
            st["meta"] = {"sku": sku_of(item), "ozon_status": status_of(item), "images_before": urls,
                          "n_primary": n_prim, "n_gallery": n_gal, "created_at": item.get("created_at")}
            self.save_state()
            # state.json is the only copy of the originals: the journal is its backup
            self.journal({"at": now(), "offer": offer, "step": "originals", "sku": st["meta"]["sku"], "images_before": urls})
            if not urls:
                return self.step(offer, "wm", "no_images", "no main image and no gallery")
            if len(urls) > MAX_IMAGES:
                return self.step(offer, "wm", "failed",
                                 "%d images: publish-to-ozon takes at most %d and a publish replaces the whole card, "
                                 "so sending fewer would delete pictures. Ask the user which ones to drop." % (len(urls), MAX_IMAGES))
            t0 = time.time()
            try:
                hosted = self.burn(urls)
            except RuntimeError as e:
                return self.step(offer, "wm", "failed", str(e))
            wm = self.step(offer, "wm", "burned", None, watermarked=hosted, seconds=round(time.time() - t0, 1))

        if wm.get("status") != "burned":
            return wm
        if stop_after_burn:
            self.log("      hosted watermarked images, main image first (download %s and look before publishing):" % wm["watermarked"][0])
            for u in wm["watermarked"]:
                self.log("        %s" % u)
            return wm
        self.step(offer, "wm", "publish_started", None, watermarked=wm["watermarked"], pushed=len(wm["watermarked"]))
        t0 = time.time()
        status, detail = self.publish(st["meta"]["sku"], wm["watermarked"])
        extra = {"pushed": len(wm["watermarked"]), "watermarked": wm["watermarked"], "seconds": round(time.time() - t0, 1)}
        if status == "published":
            return self.step(offer, "wm", "published", None, **extra)
        return self.step(offer, "wm", status, detail, **extra)

    def run(self, offers, **options):
        return self._exclusive(lambda: self._run(offers, **options))

    def _run(self, offers, only=None, limit=0, stop_after_burn=False, skip=(), retry_lost=False,
             include_drafts=False, max_streak=5, verbose=False):
        remembered = self.skipped()
        skip = set(skip or ()) | remembered    # a resume must not lose SKUs that were left alone on purpose
        if skip != remembered:
            self.save_skipped(skip)

        def unfinished(offer):
            s = ((self.state.get(offer) or {}).get("wm") or {}).get("status")
            return s not in WM_FINAL or s == "skipped_draft" or (retry_lost and s in LOST)

        todo = [o for o in (offers if only is None else only) if unfinished(o)]
        if limit:
            todo = todo[:limit]
        streak = 0
        for i, offer in enumerate(todo, 1):
            t0 = time.time()
            before_at = ((self.state.get(offer) or {}).get("wm") or {}).get("at")
            try:
                wm = self.watermark_step(offer, offer in skip, retry_lost, include_drafts, stop_after_burn)
                # only a publish attempted just now counts against the streak; a SKU deliberately kept
                # as failed/unknown (card changed, or too recent to redo) is not a failure
                lost = wm.get("status") in LOST and wm.get("at") != before_at
                streak = streak + 1 if lost else 0
                note = (" (%s)" % str(wm.get("detail"))[:200]) if verbose and wm.get("detail") else ""
                meta = self.state[offer].get("meta") or {}
                self.log("[%d/%d] %s | images %s | %s%s | %.1fs" % (
                    i, len(todo), offer, meta.get("n_primary", 0) + meta.get("n_gallery", 0) or "-",
                    wm.get("status"), note, time.time() - t0))
            except ApiError as e:
                if e.status == 401:
                    self.log("401 from SPE: the token is no longer valid. State is saved; get a new token and re-run to resume.")
                    return EXIT_TOKEN
                self.step(offer, "error", "error", str(e))
                self.log("[%d/%d] %s ERROR %s" % (i, len(todo), offer, e))
                streak += 1
            if streak >= max_streak:
                self.log("%d SKUs in a row failed or lost their answer, stopping. State is saved; find the cause and re-run to resume." % streak)
                return EXIT_STREAK
            self.sleep(self.pause)
        return EXIT_OK

    def reburn(self, offers, max_streak=5):
        return self._exclusive(lambda: self._reburn(offers, max_streak))

    def _reburn(self, offers, max_streak=5):
        """Ozon skips an import whose image URLs equal the ones it already has, so a picture it
        dropped while fetching is only fetched again when the list carries new URLs. Burning the
        saved ORIGINALS (not the watermarked copies now on the card) keeps the watermark single."""
        streak, any_lost = 0, False
        for i, offer in enumerate(offers, 1):
            st = self.state.get(offer) or {}
            wm, meta = st.get("wm") or {}, st.get("meta") or {}
            if wm.get("status") != "published" or not meta.get("images_before"):
                self.log("%s skipped: no published image list to burn again" % offer)
                continue
            t0 = time.time()
            try:
                hosted = self.burn(meta["images_before"])
            except RuntimeError as e:
                self.step(offer, "reburn", "failed", "burn: %s" % e)
                streak += 1
                any_lost = True
            else:
                self.step(offer, "reburn", "publish_started", watermarked=hosted)
                try:
                    status, detail = self.publish(meta["sku"], hosted)
                except ApiError as e:
                    if e.status == 401:
                        self.log("401 from SPE: the token is no longer valid.")
                        return EXIT_TOKEN
                    raise
                self.step(offer, "reburn", status, detail, pushed=len(hosted), seconds=round(time.time() - t0, 1))
                if status == "published":
                    wm.update(watermarked=list(hosted), pushed=len(hosted), at=now())
                    self.save_state()
                else:
                    any_lost = True
                streak = streak + 1 if status in LOST else 0
                self.log("[%d/%d] %s | burned %d originals again -> %s %s | %.1fs" % (
                    i, len(offers), offer, len(hosted), status,
                    ("" if detail is None else str(detail)[:160]), time.time() - t0))
            if streak >= max_streak:
                self.log("%d reburns in a row failed, stopping. State is saved." % streak)
                return EXIT_STREAK
            self.sleep(self.pause)
        return EXIT_FAILED if any_lost else EXIT_OK

    # ---------- stock ----------
    def stock_step(self, offer, anyway=False, again=False):
        st = self.state.setdefault(offer, {})
        previous = (st.get("stock") or {}).get("status")
        # a SKU is judged once per work dir unless --again asks to look at the live stock once more;
        # failed and unknown always get another look: setting stock is idempotent, and a call whose
        # answer was lost may well have landed
        if previous in STOCK_FINAL and previous not in LOST and not again:
            return st["stock"]
        wm_status = (st.get("wm") or {}).get("status") or "not done yet"
        if wm_status not in WATERMARKED and not anyway:
            # stock makes a product buyable: keep it invisible until its pictures carry the watermark
            return self.step(offer, "stock", "held",
                             "watermark is %s: finish that first, or pass anyway=True" % wm_status)
        wm = st.get("wm") or {}
        item = self.wait_price_sent(offer) if seconds_since(wm.get("at")) < PUBLISH_SETTLES else self.live_info(offer)
        if not item or not item.get("offer_id"):
            return self.step(offer, "stock", "not_eligible", "not returned by /products/info")
        before = stock_of(item)
        if before > 0:
            if previous in LOST:
                return self.step(offer, "stock", "done",
                                 "an earlier attempt reported %s; the live stock is %d now" % (previous, before), before=0)
            return self.step(offer, "stock", "not_needed", None, before=before)
        if status_of(item) != "price_sent":
            return self.step(offer, "stock", "not_eligible",
                             "Ozon status is %r, stock needs price_sent" % status_of(item), before=before)
        status, detail = self.set_stock(offer)
        return self.step(offer, "stock", status, detail, before=before)

    def stock(self, offers, max_streak=5, anyway=False, again=False):
        if self.warehouse_id is None:
            self.log("no warehouse id: pass --warehouse-id (read it with GET /api/v1/ozon/products/warehouses?storeId=...)")
            return EXIT_USAGE
        return self._exclusive(lambda: self._stock(offers, max_streak, anyway, again))

    def _stock(self, offers, max_streak=5, anyway=False, again=False):
        streak = 0
        for i, offer in enumerate(offers, 1):
            try:
                rec = self.stock_step(offer, anyway, again)
                streak = streak + 1 if rec["status"] in ("failed", "unknown") else 0
                self.log("[%d/%d] %s | stock %s -> %s%s | %s" % (
                    i, len(offers), offer, rec.get("before"), self.stock_target if rec["status"] == "done" else "-",
                    rec["status"], (" (%s)" % str(rec["detail"])[:160]) if rec.get("detail") else ""))
            except ApiError as e:
                if e.status == 401:
                    self.log("401 from SPE: the token is no longer valid. State is saved.")
                    return EXIT_TOKEN
                self.step(offer, "error", "error", str(e))
                self.log("[%d/%d] %s ERROR %s" % (i, len(offers), offer, e))
                streak += 1
            if streak >= max_streak:
                self.log("%d stock updates in a row failed, stopping. State is saved." % streak)
                return EXIT_STREAK
            self.sleep(max(self.pause, 1.0))
        return EXIT_OK

    def confirm(self, offers):
        """A publish whose answer was lost may have landed after all. Once the card visibly carries
        new images and has settled, record it as published so verify, reburn and stock treat it like
        the others. Looking at the picture itself (one watermark, the same main image) is your job."""
        refused = 0
        for offer in offers:
            st = self.state.get(offer) or {}
            wm, meta = st.get("wm") or {}, st.get("meta") or {}
            if wm.get("status") not in LOST or not meta.get("images_before"):
                self.log("%s not confirmed: only SKUs whose publish failed or lost its answer can be" % offer)
                refused += 1
                continue
            item = self.live_info(offer)
            live = image_list(item)[0] if item else []
            if not item or status_of(item) != "price_sent":
                self.log("%s not confirmed: Ozon status is %r, the card may still be processing" % (offer, status_of(item)))
                refused += 1
            elif set(live) == set(meta["images_before"]):
                self.log("%s not confirmed: the card still shows the original images, so the publish did not land"
                         " (use run --retry-lost)" % offer)
                refused += 1
            else:
                rec = self.step(offer, "wm", "published", "confirmed from the card after the publish answer was lost",
                                at=wm.get("at"), pushed=wm.get("pushed") or len(live), watermarked=wm.get("watermarked"))
                self.log("%s confirmed as published: %d images on the card, %s were pushed" % (offer, len(live), rec["pushed"]))
        return EXIT_FAILED if refused else EXIT_OK

    # ---------- verification ----------
    def verify(self, offers=None):
        """-> one row per SKU: does the live card carry as many pictures as were pushed, and are
        they new ones? ok is None for SKUs that were not published."""
        rows = []
        for offer in (self.state if offers is None else offers):
            st = self.state.get(offer) or {}
            wm, meta = st.get("wm") or {}, st.get("meta") or {}
            try:
                item = self.live_info(offer)
            except ApiError as e:
                if e.status == 401:
                    raise                     # every SKU would fail the same way: stop here
                rows.append({"offer": offer, "wm": wm.get("status"), "error": str(e)[:200], "ok": False})
                continue
            if not item:
                rows.append({"offer": offer, "wm": wm.get("status"), "live": None, "ok": wm.get("status") == "published"})
                continue
            urls, _, _ = image_list(item)
            before, pushed = meta.get("images_before") or [], wm.get("pushed") or len(wm.get("watermarked") or [])
            row = {"offer": offer, "wm": wm.get("status"), "stock_status": (st.get("stock") or {}).get("status"),
                   "images_before": len(before), "images_pushed": pushed, "images_live": len(urls),
                   "images_changed": bool(before) and set(urls) != set(before),
                   "stock_live": stock_of(item), "ozon_status": status_of(item),
                   "main_image": urls[0] if urls else None}
            if wm.get("status") == "published":
                row["ok"] = row["images_changed"] and (not pushed or len(urls) == pushed)
                if row["ok"] and row["stock_status"] == "done" and row["stock_live"] != self.stock_target:
                    row["ok"] = False
            else:
                row["ok"] = None
            rows.append(row)
        with open(os.path.join(self.dir, "verify.json"), "w") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        return rows

    def report(self):
        """Print the tally and every SKU that is not cleanly finished. Makes no API call."""
        tally = lambda key: collections.Counter((st.get(key) or {}).get("status") for st in self.state.values())
        line = lambda c: ", ".join("%s=%d" % kv for kv in sorted(c.items(), key=lambda kv: str(kv[0])))
        self.log("watermark: %s" % line(tally("wm")))
        self.log("stock: %s" % line(tally("stock")))
        for offer, st in sorted(self.state.items()):
            w_, s_, rb = st.get("wm") or {}, st.get("stock") or {}, st.get("reburn") or {}
            unfinished = (w_.get("status") not in WM_CLEAN or s_.get("status") in ("failed", "unknown", "held")
                          or rb.get("status") not in (None, "published"))
            if unfinished:
                self.log("  %s | wm %s: %s | stock %s: %s | reburn %s" % (
                    offer, w_.get("status"), (w_.get("detail") or "")[:120],
                    s_.get("status"), (s_.get("detail") or "")[:120], rb.get("status")))
        return EXIT_OK

    def skipped(self):
        """offer_ids deliberately left alone (--skip), remembered in the work dir."""
        try:
            with open(self.skip_path) as f:
                return set(json.load(f))
        except (OSError, ValueError):
            return set()

    def save_skipped(self, offers):
        with open(self.skip_path, "w") as f:
            json.dump(sorted(offers), f)

    def reset(self, offers):
        """Forget SKUs entirely: journal entry and skip-list entry alike."""
        for offer in offers:
            if self.state.pop(offer, None) is not None:
                self.journal({"at": now(), "offer": offer, "step": "reset"})
        remaining = self.skipped() - set(offers)
        if remaining != self.skipped():
            self.save_skipped(remaining)
        self.save_state()


def usage(message):
    """Exit code 2: the command itself is wrong or incomplete. Nothing was attempted."""
    print("%s %s" % (now(), message), file=sys.stderr)
    raise SystemExit(EXIT_USAGE)


def read_token(path):
    if not os.path.exists(path):
        usage("no token at %s: pass --token-file or set SPE_TOKEN_FILE (see the skill for how to get one)" % path)
    with open(path) as f:
        token = f.read().strip()
    if not token:
        usage("token file %s is empty" % path)
    return token


def product_offers(work_dir):
    """The offer_ids of the last inventory, or a usage error when there was none."""
    path = os.path.join(work_dir, "products.json")
    if not os.path.exists(path):
        usage("no products.json in %s: run `inventory` first (or pass --only)" % work_dir)
    with open(path) as f:
        return [p["offer_id"] for p in json.load(f) if p and p.get("offer_id")]


def split(value):
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def cmd_inventory(r, args):
    products = r.inventory()
    print("%-36s %-11s %-11s %5s %6s  %s" % ("offer_id", "sku", "status", "imgs", "stock", "created"))
    for p in products:
        _, n_prim, n_gal = image_list(p)
        print("%-36s %-11s %-11s %5d %6d  %s" % (p["offer_id"], sku_of(p), status_of(p), n_prim + n_gal, stock_of(p), (p.get("created_at") or "")[:10]))
    drafts = [p["offer_id"] for p in products if status_of(p) != "price_sent"]
    over = [p["offer_id"] for p in products if len(image_list(p)[0]) > MAX_IMAGES]
    say("%d products | %d images | %d with no stock | %d without any image | %d not on sale (run skips them): %s | %d over %d images (run refuses them): %s" % (
        len(products), sum(len(image_list(p)[0]) for p in products), sum(1 for p in products if stock_of(p) == 0),
        sum(1 for p in products if not image_list(p)[0]), len(drafts), ", ".join(drafts[:20]),
        len(over), MAX_IMAGES, ", ".join(over[:20])))
    return EXIT_OK


def cmd_report(r, args):
    return r.report()


def cmd_verify(r, args):
    rows = r.verify(split(args.only) or None)      # without --only: every SKU in the journal
    bad = [x for x in rows if x["ok"] is False]
    for x in rows if args.all else bad:
        say(json.dumps(x, ensure_ascii=False))
    say("%d checked | not confirmed or mismatched: %d | short of images: %d | still unchanged: %d" % (
        len(rows), len(bad), sum(1 for x in bad if x.get("images_changed") and x.get("images_pushed") and x["images_live"] != x["images_pushed"]),
        sum(1 for x in bad if x.get("images_changed") is False)))
    return EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=os.environ.get("SPE_BASE_URL", DEFAULT_BASE_URL))
    ap.add_argument("--token-file", default=os.environ.get("SPE_TOKEN_FILE", TOKEN_FILE_DEFAULT))
    ap.add_argument("--work-dir", help="default: %s/store-<id>-preset-<id>" % WORK_ROOT)
    ap.add_argument("--store-id", type=int, default=os.environ.get("SPE_STORE_ID"))
    ap.add_argument("--preset-id", type=int, default=os.environ.get("SPE_PRESET_ID"))
    ap.add_argument("--warehouse-id", type=int, default=os.environ.get("SPE_WAREHOUSE_ID"))
    ap.add_argument("--sleep", type=float, default=2.0, help="pause between SKUs, seconds")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_, only=False):
        p = sub.add_parser(name, help=help_)
        if only:
            p.add_argument("--only", required=True, help="comma-separated offer_ids")
        return p

    add("inventory", "list the store's live products (read-only)")
    p = add("run", "watermark SKUs one at a time")
    p.add_argument("--only", help="comma-separated offer_ids (default: every product from inventory)")
    p.add_argument("--limit", type=int, default=0, help="at most N unfinished SKUs")
    p.add_argument("--stop-after-burn", action="store_true", help="burn and print the hosted images, publish nothing")
    p.add_argument("--skip", help="offer_ids already watermarked with this preset")
    p.add_argument("--retry-lost", action="store_true", help="also redo failed/unknown SKUs whose card is provably untouched")
    p.add_argument("--include-drafts", action="store_true", help="publish SKUs that are not on sale yet")
    p.add_argument("--max-streak", type=int, default=5, help="stop after N failures in a row")
    p.add_argument("--new", action="store_true",
                   help="required the first time: confirms this store was not already watermarked with this preset")
    p.add_argument("-v", "--verbose", action="store_true")
    add("reburn", "burn the saved originals again for published SKUs and publish", only=True)
    p = add("stock", "set stock for SKUs that have none")
    p.add_argument("--only")
    p.add_argument("--target", type=int, default=100)
    p.add_argument("--anyway", action="store_true", help="also give stock to SKUs whose watermark failed")
    p.add_argument("--again", action="store_true", help="look at the live stock of every SKU again, even judged ones")
    p = add("verify", "re-read the cards and compare with what was pushed (read-only)")
    p.add_argument("--only")
    p.add_argument("--all", action="store_true", help="print every row, not only the problematic ones")
    add("confirm", "record SKUs whose publish failed or lost its answer but whose card visibly changed, as published", only=True)
    add("reset", "forget SKUs so the next run starts from their current card", only=True)
    add("report", "summarise the journal (offline)")
    args = ap.parse_args(argv)

    offline = args.cmd == "report"
    if not offline and (args.store_id is None or args.preset_id is None):
        ap.error("--store-id and --preset-id are required (or SPE_STORE_ID / SPE_PRESET_ID)")
    store, preset = int(args.store_id or 0), int(args.preset_id or 0)
    work_dir = args.work_dir or os.path.join(WORK_ROOT, "store-%d-preset-%d" % (store, preset))
    # Service key (SPE_API_KEY) takes precedence and needs no token file.
    api_key = (os.environ.get("SPE_API_KEY") or "").strip()
    token = "" if offline or api_key else read_token(args.token_file)
    runner = Runner(HttpTransport(token, args.base_url, api_key=api_key) if not offline else None,
                    work_dir, store, preset,
                    warehouse_id=args.warehouse_id, pause=args.sleep,
                    stock_target=getattr(args, "target", 100))
    say("work dir: %s" % work_dir)

    try:
        return dispatch(args, runner, work_dir, preset)
    except ApiError as e:
        if e.status == 401:
            say("401 from SPE: the token is no longer valid. Nothing else was changed; "
                "get a new token and run the same command again.")
            return EXIT_TOKEN
        raise


def dispatch(args, runner, work_dir, preset):
    if args.cmd == "inventory":
        return cmd_inventory(runner, args)
    if args.cmd == "report":
        return cmd_report(runner, args)
    if args.cmd == "run":
        if not os.path.exists(runner.journal_path) and not args.new:
            # an empty journal cannot tell a untouched store from one watermarked by an earlier run
            # whose work dir is gone; burning the latter a second time cannot be undone
            say("no journal in %s. If this store was already watermarked with this preset (an earlier run on "
                "another machine, or a deleted work dir), a fresh run would burn the watermarked pictures a "
                "second time. Check the verification table first, then pass --new to start." % work_dir)
            return EXIT_USAGE
        offers = split(args.only) or product_offers(work_dir)
        if not os.path.exists(runner.journal_path):
            say("new journal; preset %d must stay unchanged until this run is finished" % preset)
        return runner.run(offers, limit=args.limit, stop_after_burn=args.stop_after_burn, skip=split(args.skip),
                          retry_lost=args.retry_lost, include_drafts=args.include_drafts,
                          max_streak=args.max_streak, verbose=args.verbose)
    if args.cmd == "reburn":
        return runner.reburn(split(args.only), max_streak=5)
    if args.cmd == "stock":
        offers = split(args.only) or product_offers(work_dir)
        return runner.stock(offers, anyway=args.anyway, again=args.again)
    if args.cmd == "verify":
        return cmd_verify(runner, args)
    if args.cmd == "confirm":
        return runner.confirm(split(args.only))
    if args.cmd == "reset":
        runner.reset(split(args.only))
        return EXIT_OK
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
