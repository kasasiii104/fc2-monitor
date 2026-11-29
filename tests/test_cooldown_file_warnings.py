import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fc2_monitor as m


class CooldownFileWarningTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = 1800000000
        self.deadline = self.now + m.DISCOVERY_RETRY_SEC
        for name in ("CRAWL_FILE", "SOURCE_COOLDOWN_FILE", "FETCH_STATE_FILE"):
            self.enterContext(patch.object(m, name, root / getattr(m, name).name))
        self.enterContext(patch.dict(m.SOURCE_RETRY_AT, {}, clear=True))
        self.enterContext(patch.dict(m.CHANNEL_RETRY_AT, {}, clear=True))
        self.enterContext(patch.object(m, "now_ts", return_value=self.now))
        self.enterContext(patch.object(m, "guarded_get", side_effect=AssertionError("No live HTTP")))

    def load(self, payload):
        m.SOURCE_COOLDOWN_FILE.write_text(json.dumps(payload), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            retries = m.load_discovery_cooldowns({})
        return retries, output.getvalue().splitlines()

    def assert_channel_warning(self, lines):
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"[source cooldowns] warning: {m.SOURCE_COOLDOWN_FILE}: "), lines[0])
        self.assertIn("channel_retry_at", lines[0])

    def test_channel_list_warns_and_preserves_source_deadline(self):
        sources = {"javdb": self.deadline}
        retries, lines = self.load({"source_retry_at": sources, "channel_retry_at": []})
        self.assert_channel_warning(lines)
        self.assertEqual(retries, {"source_retry_at": sources, "channel_retry_at": {}})

    def test_per_source_list_warns_and_preserves_other_source(self):
        valid = {"supjav": {"category": self.deadline}}
        retries, lines = self.load({"source_retry_at": {}, "channel_retry_at": {"missav": [], **valid}})
        self.assert_channel_warning(lines)
        self.assertEqual(retries["channel_retry_at"], valid)

    def test_non_integer_deadline_warns_and_preserves_sibling(self):
        for bad in (str(self.deadline), "invalid", float(self.deadline), True, False, None):
            with self.subTest(deadline=bad):
                channels = {"missav": {"catalog": bad, "search": self.deadline}}
                retries, lines = self.load({"source_retry_at": {}, "channel_retry_at": channels})
                self.assert_channel_warning(lines)
                self.assertEqual(retries["channel_retry_at"], {"missav": {"search": self.deadline}})

    def test_legacy_file_is_quiet(self):
        sources = {"missav": self.deadline}
        retries, lines = self.load({"source_retry_at": sources})
        self.assertEqual(lines, [])
        self.assertEqual(retries, {"source_retry_at": sources, "channel_retry_at": {}})

    def test_valid_channel_deadlines_are_quiet(self):
        channels = {"missav": {"search": self.now, "catalog": self.deadline}}
        retries, lines = self.load({"source_retry_at": {}, "channel_retry_at": channels})
        self.assertEqual(lines, [])
        self.assertEqual(retries["channel_retry_at"], {"missav": {"catalog": self.deadline}})
