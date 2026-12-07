import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import fc2_monitor as m


ARTICLE_EKYC_KEY = "fc2_market_ekyc_blocked_at"
SAMPLE_EKYC_KEY = "fc2_sample_ekyc_blocked_at"
SAMPLE_URL = "https://adult.contents.fc2.com/api/v2/videos/8000001/sample"
EKYC_URL = "https://redirect.fc2.com/ekyc_auth?token=private"
SAMPLE_LANES = (
    (m.enrich_fc2_sample_assets, None),
    (m.refresh_fc2_previews, m.PREVIEW_REFRESH_STATS_KEY),
    (m.run_thumbnail_backfill, m.THUMB_BACKFILL_STATS_KEY),
)


def item(num="8000001", **fields):
    return {"code": f"FC2-PPV-{num}", "code_num": num, **fields}


def response(status=200, url=SAMPLE_URL, **headers):
    return Mock(status_code=status, url=url, headers=headers)


class FC2SampleAccessTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "fetch_state.json"
        self.now = 1_800_000_000
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.multiple(m, FETCH_STATE_FILE=self.path, now_ts=lambda: self.now,
                                         _FC2_STOPPED_THIS_RUN=False, _RUN_STARTED=None))

    def save(self, state):
        m.save_json(self.path, state)

    def load(self):
        return m.load_json(self.path, {})

    def assert_stats(self, key, processed, stopped_by):
        if key is not None:
            stats = self.load()[key]
            self.assertEqual(stats["processed"], processed)
            self.assertEqual(stats["stopped_by"], stopped_by)

    def test_final_ekyc_url_is_identified_before_json_or_status_handling(self):
        for status in (200, 403):
            with self.subTest(status=status):
                res = response(status, EKYC_URL)
                with patch.object(m.requests, "get", return_value=res):
                    self.assertEqual(m.fetch_fc2_sample_assets("8000001"),
                                     {"outcome": "blocked", "reason": "eKYC"})
                res.json.assert_not_called()
        self.assertIn("[FC2 sample] FC2-PPV-8000001 blocked_by=eKYC", self.output.getvalue())
        self.assertNotIn("token=private", self.output.getvalue())

    def test_redirect_to_other_fc2_redirect_path_does_not_report_ekyc(self):
        other = "https://redirect.fc2.com/other?next=/ekyc_auth"
        for res in (response(302, Location=other), response(url=other)):
            with self.subTest(status=res.status_code), patch.object(m.requests, "get", return_value=res) as get:
                self.assertIsNone(m.fetch_fc2_sample_assets("8000001"))
                get.assert_called_once()
        self.assertNotIn("blocked_by=eKYC", self.output.getvalue())

    def test_guard_only_retains_ekyc_classification(self):
        with patch.object(m.requests, "get", return_value=response(302, Location=EKYC_URL)) as get:
            with self.assertRaises(m.HostNotAllowed) as caught:
                m.guarded_get(SAMPLE_URL, m.PURPOSE_FC2_OFFICIAL, headers={}, timeout=1)
            get.assert_called_once()
        self.assertTrue(caught.exception.fc2_ekyc)
        self.assertEqual(caught.exception.host, "redirect.fc2.com")
        for value in ("https://", "/ekyc_auth", "private"):
            self.assertNotIn(value, repr(vars(caught.exception)) + self.output.getvalue())

    def test_active_article_ekyc_allows_each_sample_lane(self):
        for lane, stats_key in SAMPLE_LANES:
            with self.subTest(lane=lane.__name__):
                self.save({ARTICLE_EKYC_KEY: self.now})
                row = item()
                res = response()
                res.json.return_value = {"poster": "https://storage1.contents.fc2.com/poster.jpg"}
                with patch.object(m.requests, "get", return_value=res) as get:
                    lane([row])
                    get.assert_called_once()
                self.assertEqual(row["thumb_source"], "FC2公式")
                self.assertEqual(self.load()[ARTICLE_EKYC_KEY], self.now)
                self.assertTrue(m.fc2_market_blocked(self.load(), self.now))
                self.assert_stats(stats_key, 1, "")

    def test_sample_ekyc_stops_each_lane_without_consuming_an_attempt(self):
        for lane, stats_key in SAMPLE_LANES:
            with self.subTest(lane=lane.__name__):
                rows = [item("8000002"), item()]
                original = [row.copy() for row in rows]
                attempts = {rows[0]["code"]: self.now - m.FAIL_SKIP_SEC}
                self.save({m.THUMB_BACKFILL_ATTEMPTS_KEY: attempts})
                res = response(302, Location=EKYC_URL)

                def redirect(*args, **kwargs):
                    self.now += 1
                    return res

                with patch.object(m.requests, "get", side_effect=redirect) as get:
                    with patch.object(m, "apply_fc2_sample_result") as apply:
                        lane(rows)
                        self.assert_stats(stats_key, 0, "eKYC")
                        lane(rows)
                        self.assert_stats(stats_key, 0, "eKYC")
                        apply.assert_not_called()
                    get.assert_called_once()
                state = self.load()
                self.assertEqual(state[SAMPLE_EKYC_KEY], self.now)
                self.assertEqual(state[m.THUMB_BACKFILL_ATTEMPTS_KEY], attempts)
                self.assertNotIn(ARTICLE_EKYC_KEY, state)
                self.assertFalse(m.fc2_market_blocked(state, self.now))
                self.assertEqual(rows, original)
        self.assertIn("[FC2 sample] tried=0 updated=0 rejected=0", self.output.getvalue())

    def test_sample_ekyc_expires_at_fail_skip_boundary(self):
        state = {SAMPLE_EKYC_KEY: self.now}
        self.assertTrue(m.fc2_sample_blocked(state, self.now + m.FAIL_SKIP_SEC - 1))
        self.assertFalse(m.fc2_sample_blocked(state, self.now + m.FAIL_SKIP_SEC))

    def test_parsed_json_clears_expired_sample_ekyc_in_each_lane(self):
        for lane, stats_key in SAMPLE_LANES:
            for data in ({}, [], {"path": "https://storage1.contents.fc2.com/sample.mp4"},
                         {"path": "https://example.com/disallowed.mp4"}):
                with self.subTest(lane=lane.__name__, data=data):
                    self.save({SAMPLE_EKYC_KEY: self.now - m.FAIL_SKIP_SEC, ARTICLE_EKYC_KEY: self.now})
                    res = response()
                    res.json.return_value = data
                    with patch.object(m.requests, "get", return_value=res) as get:
                        lane([item()])
                        get.assert_called_once()
                    state = self.load()
                    self.assertNotIn(SAMPLE_EKYC_KEY, state)
                    self.assertEqual(state[ARTICLE_EKYC_KEY], self.now)
                    self.assert_stats(stats_key, 1, "")

    def test_non_json_or_non_200_leaves_expired_sample_record(self):
        bad_json = response()
        bad_json.json.side_effect = ValueError("invalid JSON")
        for res in (bad_json, response(503), response(302, Location="https://redirect.fc2.com/other")):
            with self.subTest(status=res.status_code):
                blocked_at = self.now - m.FAIL_SKIP_SEC
                self.save({SAMPLE_EKYC_KEY: blocked_at})
                with patch.object(m.requests, "get", return_value=res):
                    m.run_thumbnail_backfill([item()])
                self.assertEqual(self.load()[SAMPLE_EKYC_KEY], blocked_at)
                self.assert_stats(m.THUMB_BACKFILL_STATS_KEY, 1, "")

    def test_http_host_stops_all_sample_lanes_and_remains_shared(self):
        for lane, stats_key in SAMPLE_LANES:
            for status in (403, 429):
                with self.subTest(lane=lane.__name__, status=status), patch.object(m, "_FC2_STOPPED_THIS_RUN", False):
                    self.save({})
                    rows = [item("8000002"), item()]
                    res = response(status, **{"Retry-After": "90"})
                    with patch.object(m.requests, "get", return_value=res) as get:
                        lane(rows)
                        self.assert_stats(stats_key, 0, "host_stop")
                        lane(rows)
                        get.assert_called_once()
                    self.assert_stats(stats_key, 0, "host_stop")
                    state = self.load()
                    self.assertNotIn(SAMPLE_EKYC_KEY, state)
                    self.assertFalse(state.get(m.THUMB_BACKFILL_ATTEMPTS_KEY))
                    self.assertEqual(rows, [item("8000002"), item()])
                    self.assertEqual(state["fc2_market_host_stop"]["status"], status)
                    self.assertTrue(m.fc2_sample_blocked({}, self.now + 90))
                    with patch.object(m, "_FC2_STOPPED_THIS_RUN", False):
                        self.assertTrue(m.fc2_market_blocked(state, self.now + 89))
                        self.assertTrue(m.fc2_sample_blocked(state, self.now + 89))
                        self.assertFalse(m.fc2_sample_blocked(state, self.now + 90))
                        with patch.object(m.requests, "get") as get:
                            lane(rows)
                            get.assert_not_called()
                        self.assert_stats(stats_key, 0, "host_stop")

    def test_stats_report_deadline_before_or_inside_sample_fetch(self):
        for lane, stats_key in SAMPLE_LANES[1:]:
            for stop_stage in (lane.__name__, "FC2 sample"):
                with self.subTest(lane=lane.__name__, stop_stage=stop_stage):
                    with patch.object(m, "run_deadline_reached", side_effect=lambda stage, carried: stage == stop_stage), \
                         patch.object(m.requests, "get") as get:
                        row = item()
                        lane([row])
                        get.assert_not_called()
                    self.assertEqual(row, item())
                    self.assert_stats(stats_key, 0, "deadline")

    def test_sample_ekyc_round_trips_in_sharded_fetch_state(self):
        state = {ARTICLE_EKYC_KEY: self.now, "attempts": {"one": 1, "two": 2}}
        with patch.object(m, "FETCH_STATE_SHARD_MIN_ENTRIES", 2):
            self.save(state)
            with patch.object(m.requests, "get", return_value=response(302, Location=EKYC_URL)):
                m.enrich_fc2_sample_assets([item()])
            manifest = json.loads(self.path.read_text())
            self.assertEqual(manifest["format"], m.FETCH_STATE_SHARD_FORMAT)
            self.assertEqual(manifest["key_order"], [*state, SAMPLE_EKYC_KEY])
            self.assertEqual(manifest["inline"][SAMPLE_EKYC_KEY], self.now)
            self.assertEqual(self.load(), {**state, SAMPLE_EKYC_KEY: self.now})
            self.now += m.FAIL_SKIP_SEC
            res = response()
            res.json.return_value = {}
            with patch.object(m.requests, "get", return_value=res):
                m.enrich_fc2_sample_assets([item()])
            self.assertEqual(self.load(), state)
            self.assertNotIn(SAMPLE_EKYC_KEY, json.loads(self.path.read_text())["key_order"])

    def test_thumbnail_backfill_prioritizes_fourhoi_and_preserves_legacy_order(self):
        fourhoi = "https://fourhoi.com/poster.jpg"
        newest = "2026-12-04 12:00:00"
        older = "2026-12-01 12:00:00"
        rows = [
            item("8000008", first_seen=older, thumb="https://notfourhoi.com/older.jpg"),
            item("8000006", first_seen=newest, thumb="https://cdn.fourhoi.com/new.jpg"),
            item("8000002", first_seen=older, thumb=fourhoi),
            item("8000009", thumb=fourhoi),
            item("8000005", first_seen=newest, thumb=fourhoi),
            item("8000007", first_seen=older, thumb="https://fourhoi.com.example.com/poster.jpg"),
            item("8000001", first_seen=newest, thumb="https://example.com/new.jpg"),
            item("8000010", first_seen=newest, thumb=fourhoi, thumb_source="FC2公式"),
            item("8000011", first_seen=newest, thumb=fourhoi,
                 fc2_sample_checked_at=self.now, fc2_sample_retry_at=self.now + 60),
        ]
        attempts = {
            "FC2-PPV-8000006": self.now - m.FAIL_SKIP_SEC,
            "FC2-PPV-8000008": self.now - m.FAIL_SKIP_SEC,
        }
        unusual_thumbs = [
            item("8000012", first_seen=older, thumb=None),
            item("8000013", thumb=""),
            item("8000014", first_seen=newest, thumb="http://[invalid"),
        ]
        cases = (
            (6, rows, 7, ["8000006", "8000005", "8000002", "8000009", "8000007", "8000001"]),
            (2, rows, 7, ["8000006", "8000005"]),
            (10, rows + unusual_thumbs, 10,
             ["8000006", "8000005", "8000002", "8000009", "8000013", "8000012",
              "8000007", "8000014", "8000001", "8000008"]),
        )
        for limit, candidates, candidates_before, expected_order in cases:
            with self.subTest(limit=limit), \
                 patch.object(m, "THUMB_BACKFILL_LIMIT", limit), \
                 patch.object(m, "fetch_fc2_sample_assets", return_value=None) as fetch:
                self.save({m.THUMB_BACKFILL_ATTEMPTS_KEY: attempts})
                m.run_thumbnail_backfill([row.copy() for row in candidates])
                self.assertEqual([call.args[0] for call in fetch.call_args_list], expected_order)
                stats = self.load()[m.THUMB_BACKFILL_STATS_KEY]
                self.assertEqual(stats["fourhoi_candidates"], 4)
                self.assertEqual(stats["candidates_before"], candidates_before)
                self.assertEqual(stats["cooldown_skipped"], 1)
                self.assert_stats(m.THUMB_BACKFILL_STATS_KEY, limit, "")

    def test_thumbnail_backfill_treats_non_string_first_seen_as_unknown(self):
        fourhoi = "https://fourhoi.com/poster.jpg"
        rows = [
            item("8000002", first_seen=1733011200, thumb=fourhoi),
            item("8000001", first_seen="2026-12-04", thumb=fourhoi),
        ]
        mixed_dates = [
            item("8000003", first_seen=None, thumb=fourhoi),
            item("8000004", first_seen=1733011200.5, thumb=fourhoi),
            item("8000005", first_seen="", thumb=fourhoi),
            item("8000006", first_seen={"date": "2026-12-05"}, thumb=fourhoi),
        ]
        cases = (
            (rows, ["8000001", "8000002"]),
            (rows + mixed_dates, ["8000001", "8000006", "8000005", "8000004", "8000003", "8000002"]),
        )
        for candidates, expected_order in cases:
            with self.subTest(candidates=len(candidates)), \
                 patch.object(m, "THUMB_BACKFILL_LIMIT", len(candidates)), \
                 patch.object(m, "fetch_fc2_sample_assets", return_value=None) as fetch:
                self.save({m.THUMB_BACKFILL_ATTEMPTS_KEY: {rows[0]["code"]: self.now - m.FAIL_SKIP_SEC}})
                m.run_thumbnail_backfill([row.copy() for row in candidates])
                self.assertEqual([call.args[0] for call in fetch.call_args_list], expected_order)
                self.assert_stats(m.THUMB_BACKFILL_STATS_KEY, len(candidates), "")
                self.assertEqual(self.load()[m.THUMB_BACKFILL_STATS_KEY]["fourhoi_candidates"], len(candidates))

    def test_preview_refresh_still_processes_older_rows_first(self):
        rows = [item("8000003", first_seen="2026-12-04", thumb="https://fourhoi.com/new.jpg"),
                item("8000001", first_seen="2026-12-01", thumb="https://example.com/older.jpg"),
                item("8000002", thumb="https://fourhoi.com/unknown.jpg")]
        with patch.object(m, "PREVIEW_REFRESH_LIMIT", 3), \
             patch.object(m, "fetch_fc2_sample_assets", return_value=None) as fetch:
            m.refresh_fc2_previews(rows)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], ["8000002", "8000001", "8000003"])
        self.assert_stats(m.PREVIEW_REFRESH_STATS_KEY, 3, "")
