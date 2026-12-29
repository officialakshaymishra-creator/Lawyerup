import sys
import unittest
import urllib.error
import urllib.request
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

    def test_merge_deduplicates_urls_and_retains_only_latest_hundred(self):
        existing = [
            {"url": "https://example.test/story?utm_medium=feed", "title": "Old copy", "date": "2026-01-01"}
        ] + [
            {"url": f"https://example.test/{n}", "title": str(n), "date": f"2026-01-{(n % 28) + 1:02}"}
            for n in range(110)
        ]
        incoming = [
            {"url": "https://example.test/story", "title": "Fresh copy", "date": "2026-12-28"}
        ]

        merged = merge_items(existing, incoming)

        self.assertEqual(len(merged), 100)
        self.assertEqual(merged[0]["title"], "Fresh copy")
        self.assertEqual(len({item["url"] for item in merged}), 100)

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
