import json
import unittest
from unittest import mock

from src import database as db
from src import podcast_client as pc
from src.youtube_client import SearchError
from tests.helpers import DbTestCase

FEED = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel>
  <title>Growth Talks</title>
  <link>https://growthtalks.example.org</link>
  <description><![CDATA[Weekly interviews on SaaS marketing. Sponsorship enquiries welcome.]]></description>
  <itunes:author>Jane Host</itunes:author>
  <itunes:owner><itunes:name>Jane Host</itunes:name><itunes:email>jane@growthtalks.org</itunes:email></itunes:owner>
  <item><title>Episode 1</title><itunes:email>episode@wrong.org</itunes:email><description>ep</description></item>
</channel>
</rss>"""


def result(cid, feed="https://feeds.example.org/%s.xml", episodes=120, country="USA"):
    return {
        "collectionId": cid,
        "collectionName": f"Show {cid}",
        "feedUrl": feed % cid if "%s" in feed else feed,
        "trackCount": episodes,
        "country": country,
        "collectionViewUrl": f"https://podcasts.apple.com/us/podcast/show/id{cid}?uo=4",
    }


class FakeHttp:
    """Serves scripted iTunes search responses and feeds; records every URL."""

    def __init__(self, searches, feeds):
        self.searches = searches  # {country: [result, ...]}
        self.feeds = feeds  # {feed_url: bytes or Exception}
        self.urls = []

    def __call__(self, url, max_bytes):
        self.urls.append(url)
        if url.startswith(pc.ITUNES_SEARCH_URL):
            country = url.split("country=")[1].split("&")[0]
            value = self.searches.get(country, [])
            if isinstance(value, Exception):
                raise value
            return json.dumps({"resultCount": len(value), "results": value}).encode()
        value = self.feeds[url]
        if isinstance(value, Exception):
            raise value
        return value


class FeedParsingTests(unittest.TestCase):
    def test_show_fields_and_owner_email_ignore_episodes(self):
        fields = pc.parse_feed_header(FEED)
        self.assertEqual(fields["title"], "Growth Talks")
        self.assertEqual(fields["owner_email"], "jane@growthtalks.org")
        self.assertEqual(fields["link"], "https://growthtalks.example.org")
        self.assertIn("SaaS marketing", fields["description"])

    def test_truncated_feed_keeps_what_was_read(self):
        fields = pc.parse_feed_header(FEED[:400])
        self.assertEqual(fields["title"], "Growth Talks")

    def test_garbage_is_not_an_error(self):
        self.assertEqual(pc.parse_feed_header(b"not xml at all")["title"], "")

    def test_only_http_feeds_are_fetched(self):
        get = mock.Mock()
        self.assertIsNone(pc.fetch_feed_header("file:///etc/passwd", get=get))
        get.assert_not_called()

    def test_unreachable_feed_gives_none(self):
        self.assertIsNone(pc.fetch_feed_header("https://x.org/f", get=mock.Mock(side_effect=OSError("down"))))

    def test_search_url(self):
        url = pc.search_url("b2b marketing", "GB", limit=999)
        self.assertIn("media=podcast", url)
        self.assertIn("country=GB", url)
        self.assertIn("limit=200", url)  # Apple's maximum


class LeadBuildingTests(DbTestCase):
    def test_lead_from_owner_email(self):
        lead = pc.podcast_to_lead(result(7), pc.parse_feed_header(FEED), region_hint="us")
        self.assertEqual(lead["channel_id"], "itunes:7")
        self.assertEqual(lead["email"], "jane@growthtalks.org")
        self.assertEqual(lead["source"], "podcast")
        self.assertEqual(lead["country"], "US")
        self.assertEqual(lead["has_monetization"], 1)  # "sponsorship"
        self.assertEqual(lead["profile_url"], "https://podcasts.apple.com/us/podcast/show/id7")
        self.assertEqual(lead["subscriber_count"], 0)
        # 120 episodes (50) + US (25) + intent (50) + email (10)
        self.assertEqual(lead["lead_score"], 135)
        self.assertEqual(lead["priority"], "A")

    def test_no_contact_means_no_lead(self):
        feed = {"title": "Quiet", "description": "Just a show.", "link": "", "owner_email": ""}
        self.assertIsNone(pc.podcast_to_lead(result(8), feed))

    def test_placeholder_owner_email_falls_back_to_description(self):
        feed = {"description": "Write to hello@realshow.org", "owner_email": "noreply@host.com", "link": ""}
        self.assertEqual(pc.podcast_to_lead(result(9), feed)["email"], "hello@realshow.org")


class FetchPodcastLeadsTests(DbTestCase):
    def _run(self, http, **kw):
        kw.setdefault("region_codes", ["US", "GB"])
        return pc.fetch_podcast_leads("saas", get=http, sleep=lambda s: None, **kw)

    def test_saves_contactable_shows_skips_known_and_writes_pitches(self):
        db.insert_lead({"channel_id": "itunes:1", "channel_name": "Old", "email": "a@b.org"})
        quiet = b"<rss><channel><title>Q</title><description>No contact</description></channel></rss>"
        http = FakeHttp(
            {"US": [result(1), result(2), result(3)], "GB": [result(2), result(4, episodes=3)]},
            {
                "https://feeds.example.org/2.xml": FEED,
                "https://feeds.example.org/3.xml": quiet,
                "https://feeds.example.org/4.xml": FEED,
            },
        )
        leads = self._run(http, min_episodes=10)
        self.assertEqual([lead["channel_id"] for lead in leads], ["itunes:2"])
        self.assertTrue(leads[0]["pitch_draft"])
        self.assertIn("show", leads[0]["pitch_draft"])  # podcast wording, not "channel"
        self.assertEqual(db.get_lead("itunes:2")["source"], "podcast")
        fetched = [u for u in http.urls if not u.startswith(pc.ITUNES_SEARCH_URL)]
        self.assertNotIn("https://feeds.example.org/1.xml", fetched)  # known show: feed never fetched
        self.assertNotIn("https://feeds.example.org/4.xml", fetched)  # too few episodes

    def test_stops_at_max_results(self):
        http = FakeHttp({"US": [result(i) for i in range(10)]}, {f"https://feeds.example.org/{i}.xml": FEED for i in range(10)})
        self.assertEqual(len(self._run(http, region_codes=["US"], max_results=3)), 3)

    def test_rate_limit_keeps_saved_leads(self):
        import urllib.error

        limited = urllib.error.HTTPError(pc.ITUNES_SEARCH_URL, 403, "Forbidden", {}, None)
        http = FakeHttp({"US": [result(2)], "GB": limited}, {"https://feeds.example.org/2.xml": FEED})
        with self.assertRaises(SearchError) as ctx:
            self._run(http)
        self.assertIn("rate-limiting", str(ctx.exception))
        self.assertEqual([lead["channel_id"] for lead in ctx.exception.leads], ["itunes:2"])

    def test_searches_are_paced(self):
        pauses = []
        http = FakeHttp({"US": [], "GB": []}, {})
        pc.fetch_podcast_leads("saas", region_codes=["US", "GB"], get=http, sleep=pauses.append)
        self.assertGreaterEqual(len(pauses), 1)
        self.assertTrue(all(0 < p <= pc.SEARCH_PAUSE_SECONDS for p in pauses))


if __name__ == "__main__":
    unittest.main()
