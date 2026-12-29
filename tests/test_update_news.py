import sys
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from update_news import (
    SameSiteRedirectHandler,
    clean_summary,
    merge_items,
    normalize_url,
    parse_feed,
    parse_date,
)


class UpdateNewsTests(unittest.TestCase):
    def test_atom_feed_maps_publisher_metadata_without_inventing_dates(self):
        feed = b"""<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Delhi High Court on maintenance</title>
            <link href="https://example.test/story?utm_source=feed"/>
            <published>2026-12-20T08:30:00+05:30</published>
            <summary>Decision concerning family maintenance.</summary>
          </entry>
        </feed>"""

        [item] = parse_feed(feed, "LiveLaw", "publisher")

        self.assertEqual(item["url"], "https://example.test/story")
        self.assertEqual(item["court"], "Delhi High Court")
        self.assertEqual(item["date"], "2026-12-20")
        self.assertEqual(item["judgment_date"], "")
        self.assertEqual(item["category"], "Family law")
        self.assertEqual(item["summary_type"], "publisher feed excerpt")

    def test_atom_self_links_are_not_mistaken_for_article_links(self):
        feed = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>Case update</title>
          <link rel="self" href="https://example.test/feed"/>
          <link rel="alternate" href="/case"/>
        </entry></feed>"""

        [item] = parse_feed(feed, "Verdictum", "publisher", "https://example.test/feed")

        self.assertEqual(item["url"], "https://example.test/case")
        self.assertEqual(item["summary_type"], "not provided")

    def test_rss_parser_strips_markup_and_truncates_long_feed_summaries(self):
        feed = (
            b"<rss><channel><item><title>Case update</title>"
            b"<link>https://example.test/case</link><description><![CDATA[<p>"
            + (b"Publisher summary. " * 50)
            + b"</p><script>hidden</script>]]></description></item></channel></rss>"
        )

        [item] = parse_feed(feed, "Verdictum", "publisher")

        self.assertLessEqual(len(item["summary"]), 450)
        self.assertNotIn("<p>", item["summary"])
        self.assertNotIn("hidden", item["summary"])
        self.assertTrue(item["summary"].endswith("..."))

    def test_merge_preserves_all_existing_items_and_adds_only_11_newest(self):
        existing = [
            {"url": "https://example.test/old-1", "title": "Old 1", "date": "2025-01-01"},
            {"url": "https://example.test/old-2", "title": "Old 2", "date": "2025-01-02"},
            {"url": "https://example.test/known?utm_medium=feed", "title": "Known old story"},
        ]
        incoming = [{"url": "https://example.test/known", "title": "Duplicate"}]
        start = date(2026, 1, 1)
        incoming.extend(
            {
                "url": f"https://example.test/new-{n}",
                "title": f"New {n}",
                "date": (start + timedelta(days=n)).isoformat(),
            }
            for n in range(15)
        )

        merged = merge_items(existing, incoming)

        self.assertEqual(len(merged), 14)
        self.assertEqual([item["title"] for item in merged[:11]], [f"New {n}" for n in range(14, 3, -1)])
        self.assertEqual(merged[-3:], existing)

    def test_dates_that_cannot_be_parsed_are_not_fabricated(self):
        self.assertEqual(parse_date("not a date"), "")
        self.assertEqual(clean_summary("  <p>Source &amp; excerpt</p>  "), "Source & excerpt")
        self.assertEqual(normalize_url("http://example.test/article"), "")
        self.assertEqual(normalize_url("https://user@example.test/article"), "")

    def test_feed_redirects_cannot_leave_the_source_domain(self):
        handler = SameSiteRedirectHandler("example.test")

        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(
                urllib.request.Request("https://example.test"),
                None,
                302,
                "Found",
                {},
                "https://169.254.169.254/latest/meta-data",
            )


if __name__ == "__main__":
    unittest.main()
