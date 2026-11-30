import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import fc2_monitor as m


class UpdateStatusChannelTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.deadline = self.now + 60
        self.available = {"status": "available", "next_retry_at": 0}
        self.limited = {"status": "access_limited", "next_retry_at": self.deadline}
        self.enterContext(patch.object(m, "now_ts", return_value=self.now))
        self.enterContext(patch.dict(m.SOURCE_RETRY_AT, {}, clear=True))
        self.enterContext(patch.dict(m.CHANNEL_RETRY_AT, {}, clear=True))
        cooldown_file = self.enterContext(patch.object(m, "SOURCE_COOLDOWN_FILE"))
        cooldown_file.read_text.return_value = "{}"
        self.crawl = {"last_discovery": {"checked_at": "recent", "sources": {
            "missav": {"status": "access_limited"}, "javdb": {"status": "ok"},
            "supjav": {"status": "checked"},
        }}}

    def update_status(self):
        return m.build_update_status([], self.crawl, {})

    def test_catalog_only(self):
        m.CHANNEL_RETRY_AT["missav"] = {"catalog": self.deadline, "ranking": self.deadline}
        update_status = self.update_status()
        self.assertEqual(update_status["sources"]["missav"], {
            "status": "retry_due", "next_retry_at": 0, "checked_at": "recent",
        })
        self.assertEqual(update_status["channels"]["missav"], {
            "search": self.available, "catalog": self.limited,
        })

    def test_all_expired(self):
        m.CHANNEL_RETRY_AT["missav"] = {"search": self.now - 1, "catalog": self.now}
        self.assertEqual(self.update_status()["channels"]["missav"],
                         {"search": self.available, "catalog": self.available})

    def test_both_limited(self):
        m.CHANNEL_RETRY_AT["missav"] = {"search": self.deadline + 10, "catalog": self.deadline}
        update_status = self.update_status()
        self.assertEqual(update_status["sources"]["missav"], {
            "status": "access_limited", "next_retry_at": self.deadline, "checked_at": "recent",
        })
        self.assertEqual(update_status["channels"]["missav"], {
            "search": dict(self.limited, next_retry_at=self.deadline + 10), "catalog": self.limited,
        })

    def test_source_deadline_applies_to_all_channels(self):
        m.SOURCE_RETRY_AT["missav"] = self.deadline
        m.CHANNEL_RETRY_AT["missav"] = {"search": self.deadline - 1, "catalog": self.deadline + 1}
        self.assertEqual(self.update_status()["channels"]["missav"], {
            "search": self.limited, "catalog": dict(self.limited, next_retry_at=self.deadline + 1),
        })

    def test_single_channel_sources(self):
        m.CHANNEL_RETRY_AT["supjav"] = {"category": self.deadline}
        channels = self.update_status()["channels"]
        self.assertEqual(channels["javdb"], {"search": self.available})
        self.assertEqual(channels["supjav"], {"category": self.limited})

    def test_existing_source_fields(self):
        self.assertEqual(
            self.update_status()["sources"],
            {
                "missav": {"status": "retry_due", "next_retry_at": 0, "checked_at": "recent"},
                "javdb": {"status": "ok", "next_retry_at": 0, "checked_at": "recent"},
                "supjav": {"status": "checked", "next_retry_at": 0, "checked_at": "recent"},
            },
        )


class ChannelTextTests(unittest.TestCase):
    available = {"status": "available", "next_retry_at": 0}
    limited = {"status": "access_limited", "next_retry_at": 1800000000}
    tokyo_time = "2027/1/15 17:00:00（日本時間）"

    def render(self, *channel_maps):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required to evaluate channelText from web/site.js")
        site = Path(m.__file__).with_name("web") / "site.js"
        script = """
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const functions = source.match(/^  function (?:retryDate|channelText)\\([^\\n]*\\n[\\s\\S]*?^  }/gm) || [];
const render = vm.runInNewContext(functions.join("\\n") + "\\nchannelText");
const channelMaps = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(channelMaps.map(render)));
"""
        result = subprocess.run(
            [node, "-e", script, str(site)], input=json.dumps(channel_maps), text=True,
            capture_output=True, env=dict(os.environ, TZ="UTC"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_catalog_only(self):
        self.assertEqual(self.render({"search": self.available, "catalog": self.limited}),
                         [f" · カタログ経路 停止中（再開目安 {self.tokyo_time}）"])

    def test_both_limited(self):
        self.assertEqual(self.render({"search": self.limited, "catalog": self.limited}),
                         [f" · 検索経路 停止中（再開目安 {self.tokyo_time}）"
                          f" · カタログ経路 停止中（再開目安 {self.tokyo_time}）"])

    def test_missing_channels(self):
        self.assertEqual(self.render(None), [""])

    def test_single_channel_sources(self):
        self.assertEqual(self.render({"search": self.limited},
                                     {"category": self.limited}), ["", ""])

    def test_available_channels(self):
        self.assertEqual(self.render({"search": self.available, "catalog": self.available}), [""])

    def test_invalid_channels(self):
        channels = (None, "invalid", [self.limited, self.limited],
                    {"catalog": self.limited, "search": None},
                    {"catalog": self.limited, "search": {"status": "access_limited", "next_retry_at": 0}},
                    {"catalog": self.limited, "search": {"status": "access_limited", "next_retry_at": 1e20}})
        self.assertEqual(self.render(*channels), [""] * len(channels))

    def test_unknown_channel_name(self):
        self.assertEqual(self.render({"search": self.available, "constructor": self.limited}),
                         [f" · constructor経路 停止中（再開目安 {self.tokyo_time}）"])
