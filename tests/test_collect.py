import tempfile
import unittest
from pathlib import Path
from unittest import mock

import collect
from src import database as db
from src.youtube_client import QuotaExceededError
from tests.helpers import DbTestCase, make_lead


class CollectCliTests(DbTestCase):
    def test_youtube_stops_cleanly_when_the_quota_runs_out(self):
        calls = []

        def fake_fetch(query, **kw):
            calls.append((query, kw))
            if len(calls) == 2:
                raise QuotaExceededError(leads=[make_lead("P1")])
            return [make_lead("A1")], None, False

        with mock.patch.object(collect, "fetch_leads", side_effect=fake_fetch):
            args = collect.build_parser().parse_args(["youtube", "--query", "a", "--query", "b", "--query", "c"])
            self.assertEqual(collect.collect_youtube(args), 2)
        self.assertEqual([q for q, _ in calls], ["a", "b"])  # stopped at the quota, "c" never searched
        self.assertTrue(calls[0][1]["contact_hint"])
        self.assertFalse(calls[0][1]["use_fallback"])

    def test_podcasts_respect_max_new(self):
        with mock.patch.object(collect, "fetch_podcast_leads", return_value=[make_lead("X")] * 3) as fetch:
            args = collect.build_parser().parse_args(["podcasts", "--all-niches", "--max-new", "5"])
            self.assertEqual(collect.collect_podcasts(args), 6)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args_list[1].kwargs["max_results"], 2)

    def test_queries_need_a_source(self):
        args = collect.build_parser().parse_args(["podcasts"])
        with self.assertRaises(SystemExit):
            collect._queries(args)

    def test_export_csv_is_formula_safe(self):
        db.insert_lead(make_lead("UC1", channel_name="=HYPERLINK(1)"))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "leads.csv"
            self.assertEqual(collect.export(str(target)), 1)
            text = target.read_text(encoding="utf-8")
        self.assertIn("'=HYPERLINK(1)", text)
        self.assertIn("source", text.splitlines()[0])


if __name__ == "__main__":
    unittest.main()
