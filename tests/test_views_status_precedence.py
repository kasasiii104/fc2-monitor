import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup

import fc2_monitor as m


CATEGORY_URLS = [m.SUPJAV_URL] + [f"{m.SUPJAV_URL.rstrip('/')}/page/{page}" for page in (2, 3)]
DETAIL_URLS = [f"https://supjav.com/ja/{number}.html" for number in range(8000001, 8000005)]


class ViewsStatusPrecedenceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        now = 1800000000
        self.deadline = now + m.DISCOVERY_RETRY_SEC
        for name in ("CRAWL_FILE", "SOURCE_COOLDOWN_FILE", "FETCH_STATE_FILE"):
            self.enterContext(patch.object(m, name, root / getattr(m, name).name))
        self.enterContext(patch.dict(m.SOURCE_RETRY_AT, {}, clear=True))
        self.enterContext(patch.dict(m.CHANNEL_RETRY_AT, {}, clear=True))
        self.enterContext(patch.object(m, "now_ts", return_value=now))
        self.enterContext(patch.object(m, "run_deadline_reached", return_value=False))
        self.enterContext(patch.object(m, "VIEW_FETCH_LIMIT", len(DETAIL_URLS)))
        self.enterContext(patch.object(m, "guarded_get", side_effect=AssertionError("No live HTTP")))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def check_refresh(self, detail_results, expected_urls, status, *, cooldown=False, updated=0, failed=0):
        if cooldown:
            m.CHANNEL_RETRY_AT["supjav"] = {"category": self.deadline}
        pages = dict.fromkeys(CATEGORY_URLS, {"ok": True, "status": 200, "soup": BeautifulSoup("", "html.parser")})
        items = []
        for index, result in enumerate(detail_results):
            code = f"FC2-PPV-{8000001 + index}"
            url = DETAIL_URLS[index]
            items.append({"code": code, "sources": {"Supjav": url}})
            if result == "run_deadline":
                pages[url] = {"ok": False, "status": 0, "error": result}
            elif result == 200:
                soup = BeautifulSoup(f"<article>{code} <span>12 views</span></article>", "html.parser")
                pages[url] = {"ok": True, "status": 200, "soup": soup}
            else:
                pages[url] = {"ok": False, "status": result}

        with patch.object(m, "fetch_page", side_effect=lambda url, purpose: pages[url]) as fetch:
            m.fill_missing_views(items)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], expected_urls)
        stats = m.load_json(m.FETCH_STATE_FILE, {})[m.VIEW_STATS_KEY]
        self.assertEqual(stats["status"], status)
        self.assertEqual(stats["updated"], updated)
        self.assertEqual(stats["failed"], failed)
        self.assertEqual(stats["next_retry_at"], self.deadline if cooldown else 0)

    def test_category_cooldown_three_detail_failures(self):
        self.check_refresh([500, 500, 500, 200], DETAIL_URLS[:3], "fetch_failed", cooldown=True, failed=3)

    def test_category_cooldown_mixed_details(self):
        self.check_refresh([200, 500], DETAIL_URLS[:2], "partial", cooldown=True, updated=1, failed=1)

    def test_category_cooldown_detail_success(self):
        self.check_refresh([200], DETAIL_URLS[:1], "access_limited", cooldown=True, updated=1)

    def test_first_detail_run_deadline(self):
        self.check_refresh(["run_deadline", 200], CATEGORY_URLS + DETAIL_URLS[:1], "run_deadline")

    def test_category_cooldown_first_detail_run_deadline(self):
        self.check_refresh(["run_deadline", 200], DETAIL_URLS[:1], "run_deadline", cooldown=True)

    def test_detail_failures_without_cooldown(self):
        self.check_refresh([500, 500, 500, 200], CATEGORY_URLS + DETAIL_URLS[:3], "fetch_failed", failed=3)

    def test_detail_success_without_cooldown(self):
        self.check_refresh([200], CATEGORY_URLS + DETAIL_URLS[:1], "ok", updated=1)

    def test_failure_precedes_run_deadline(self):
        self.check_refresh([500, "run_deadline", 200], DETAIL_URLS[:2], "fetch_failed", cooldown=True, failed=1)

    def test_category_run_deadline_survives_detail_cooldown_skip(self):
        m.CHANNEL_RETRY_AT["supjav"] = {"detail": self.deadline}
        item = {"code": "FC2-PPV-8000001", "sources": {"Supjav": DETAIL_URLS[0]}}
        with patch.object(m, "fetch_page", return_value={"error": "run_deadline"}) as fetch:
            m.fill_missing_views([item])
        fetch.assert_called_once_with(CATEGORY_URLS[0], purpose="supjav")
        stats = m.load_json(m.FETCH_STATE_FILE, {})[m.VIEW_STATS_KEY]
        self.assertEqual(stats["status"], "run_deadline")
        self.assertEqual(stats["next_retry_at"], self.deadline)
