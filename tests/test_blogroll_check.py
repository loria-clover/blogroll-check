import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import blogroll_check as bc

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>a</title><pubDate>Mon, 15 Dec 2026 10:00:00 +0800</pubDate></item>
<item><title>b</title><pubDate>Wed, 17 Dec 2026 09:30:00 +0800</pubDate></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>a</title><published>2026-12-10T08:00:00+08:00</published></entry>
<entry><title>b</title><updated>2026-12-16T08:00:00Z</updated></entry></feed>"""

HTML = b"""<html><head><link rel="alternate" type="application/rss+xml"
href="/feed.xml"></head><body>hi</body></html>"""


class TestLoad(unittest.TestCase):
    def _tmp(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".tmp", delete=False, encoding="utf-8")
        f.write(text); f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_gridea_links_json(self):
        p = self._tmp(json.dumps({"links": [
            {"name": "述尔", "url": "https://are.ink/", "avatar": "https://are.ink/a.png"}]}))
        links = bc.load_links(p)
        self.assertEqual([(l.name, l.avatar) for l in links], [("述尔", "https://are.ink/a.png")])

    def test_plain_text_and_opml(self):
        p = self._tmp("# comment\nhttps://a.example/\n\nhttps://b.example/\n")
        self.assertEqual(len(bc.load_links(p)), 2)
        p = self._tmp('<opml><body><outline title="A" htmlUrl="https://a.example/"/></body></opml>')
        self.assertEqual(bc.load_links(p)[0].name, "A")


class TestFeed(unittest.TestCase):
    def test_discover(self):
        self.assertEqual(bc.discover_feed(HTML, "https://x.example/blog/"),
                         "https://x.example/feed.xml")

    def test_latest_dates(self):
        self.assertEqual(bc.latest_feed_date(RSS).date().isoformat(), "2026-12-17")
        self.assertEqual(bc.latest_feed_date(ATOM).date().isoformat(), "2026-12-16")
        self.assertIsNone(bc.latest_feed_date(b"not xml"))


class TestCheck(unittest.TestCase):
    def _fetch(self, url, timeout=10.0):
        routes = {
            "https://ok.example/": (200, "https://ok.example/", HTML, "text/html"),
            "https://ok.example/feed.xml": (200, "https://ok.example/feed.xml", RSS, "application/rss+xml"),
            "https://ok.example/a.png": (200, "https://ok.example/a.png", b"png", "image/png"),
            "https://dead.example/": (404, "https://dead.example/", b"", ""),
        }
        return routes[url]

    def test_ok_link(self):
        now = datetime(2026, 12, 18, tzinfo=timezone.utc)
        with patch.object(bc, "fetch", self._fetch):
            r = bc.check_link(bc.Link("OK", "https://ok.example/", "https://ok.example/a.png"), now=now)
        self.assertTrue(r.ok)
        self.assertTrue(r.avatar_ok)
        self.assertEqual(r.latest_post, "2026-12-17")
        self.assertEqual(r.days_since_post, 1)
        self.assertEqual(r.problems, [])

    def test_dead_link_and_report(self):
        with patch.object(bc, "fetch", self._fetch):
            r = bc.check_link(bc.Link("Dead", "https://dead.example/"))
        self.assertFalse(r.ok)
        self.assertIn("404", r.problems[0])
        md = bc.render_markdown([r])
        self.assertIn("友链健康报告", md)
        self.assertIn("❌", md)


if __name__ == "__main__":
    unittest.main()
