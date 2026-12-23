"""Regression tests from Alano's 2026-12-23 review of blogroll-check.

Synthetic fixtures only: no live requests. The first three cases are
Alano's; the empty-feed case was added while applying his patch.
"""
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import blogroll_check as bc

HTML = b'<html><link rel="alternate" type="application/rss+xml" href="/feed.xml"></html>'
RSS = (b'<rss version="2.0"><channel><title>Demo</title>'
       b'<pubDate>Wed, 23 Dec 2026 10:00:00 +0000</pubDate>'
       b'<item><title>Old</title>'
       b'<pubDate>Tue, 15 Dec 2026 10:00:00 +0000</pubDate></item>'
       b'</channel></rss>')
BASE = 'https://fixture.example/'


class TestAlanoReview(unittest.TestCase):
    def test_channel_date_does_not_mask_old_article(self):
        self.assertEqual(bc.latest_feed_date(RSS).date().isoformat(), '2026-12-15')

    def test_html_200_is_not_a_valid_feed(self):
        def fetch(url, timeout=10):
            return (200, url, HTML if url == BASE else b'<html>login page</html>', 'text/html')
        with patch.object(bc, 'fetch', fetch):
            r = bc.check_link(bc.Link('fixture', BASE))
        self.assertEqual(r.feed_url, '')
        self.assertTrue(any('RSS' in problem for problem in r.problems))

    def test_html_200_is_not_a_valid_avatar(self):
        def fetch(url, timeout=10):
            if url == BASE:
                return 200, url, HTML, 'text/html'
            if url.endswith('avatar.png'):
                return 200, url, b'<html>not an image</html>', 'text/html'
            return 200, url, RSS, 'application/rss+xml'
        with patch.object(bc, 'fetch', fetch):
            r = bc.check_link(bc.Link('fixture', BASE, BASE + 'avatar.png'),
                              now=datetime(2026, 12, 23, tzinfo=timezone.utc))
        self.assertFalse(r.avatar_ok)

    def test_empty_valid_feed_is_not_refetched(self):
        calls = []

        def fetch(url, timeout=10):
            calls.append(url)
            if url == BASE:
                return 200, url, b'<html>hi</html>', 'text/html'
            if url.endswith('/feed.xml'):
                return (200, url,
                        b'<rss version="2.0"><channel><title>t</title></channel></rss>',
                        'application/rss+xml')
            return 404, url, b'', ''
        with patch.object(bc, 'fetch', fetch):
            r = bc.check_link(bc.Link('fixture', BASE))
        self.assertEqual(r.feed_url, BASE + 'feed.xml')
        self.assertEqual(r.latest_post, '')
        self.assertEqual(calls.count(BASE + 'feed.xml'), 1)


if __name__ == '__main__':
    unittest.main()
