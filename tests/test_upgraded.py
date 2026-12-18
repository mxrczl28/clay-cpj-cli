"""Offline regression tests for upgraded Find Leads."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from clay_cpl import runs
from clay_cpl.cli import build_parser, _load_identifiers
from clay_cpl.exceptions import ClayAPIError
from clay_cpl.models import SearchFilters
from clay_cpl.search import CompanySearch, PeopleSearch
from clay_cpl.search.dsl import query
from clay_cpl.tables.records import RecordFetcher


def preview(rows, estimate=0, coverage="complete"):
    return {"rows": rows, "rowCount": len(rows), "totalCount": estimate, "previewCoverage": coverage}


class QueryTests(unittest.TestCase):
    def test_company(self):
        q = query("companies", dict(country_names=["Germany"], location_headquarters_only=True,
                  location_states_include=["Bavaria"], location_cities_exclude=["Munich"],
                  sizes=["200", "501-1,000"], industries=["A, B"], limit=500), 300)
        self.assertIn('locations.any(is_headquarters = true and country_name in ("Germany") and state_or_province in ("Bavaria"))', q)
        self.assertIn('not locations.any(is_headquarters = true and (city in ("Munich")))', q)
        self.assertIn('company_size in ("201-500", "501-1,000")', q)
        self.assertIn('industry in ("A, B")', q)
        self.assertTrue(q.endswith(" limit 300"))

    def test_current_employer(self):
        filters = SearchFilters(company_identifier=["https://www.example.org/x"], job_title_keywords=['VP "Sales"'],
                                country_names=["Germany"], limit_per_company=2, company_sizes=["200"])
        inputs = PeopleSearch(None).build_inputs([], filters, None)
        q = query("people", inputs, limit=520)
        self.assertIn('location_country in ("Germany")', q)
        self.assertIn('experiences.any(is_current = true and company.domain in ("example.org")', q)
        self.assertIn(r'job_title is_similar_to ("VP \"Sales\"")', q)
        self.assertIn('company.company_size in ("201-500")', q)
        self.assertTrue(q.endswith(" limit 2 by clay_company_id limit 520"))
        for mode, op in (("exact", "in"), ("contain", "contains")):
            self.assertIn(f"job_title {op} ", query("people", dict(inputs, job_title_mode=mode)))

    def test_unsupported(self):
        for inputs in [dict(job_functions=["Sales"]), dict(unknown=False), dict(limit=-1),
                       dict(company_identifier=["a.com"], include_past_experiences=True),
                       dict(job_title_keywords="a"), dict(limit_per_company="2")]:
            with self.subTest(inputs=inputs), self.assertRaises(ClayAPIError):
                query("people", inputs)
        with self.assertRaises(ClayAPIError):
            query("companies", {"has_resolved_domain": False})

    def test_domain_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "firms.csv"
            args = build_parser()[0].parse_args(["people", "search", "--domains-file", str(f)])
            f.write_text("name,domain\nExample,domain.example\n")
            self.assertEqual(_load_identifiers(args, "people"), ["domain.example"])
            f.write_text("domain\n")
            with self.assertRaisesRegex(SystemExit, "empty company list"):
                args.func(args)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(workspace_id=123)
        self.search = PeopleSearch(self.client)
        self.f = SearchFilters(company_identifier=["example.org"])

    def test_preview_count(self):
        self.client.post.side_effect = [
            preview([{"id": 8, "name": "A"}]), preview([], 5), preview([{"id": 7}], 401, "partial"),
            preview([{"id": 1}], 0, "partial"), {},
        ]
        result = self.search.search(filters=self.f, mode="preview", limit=1)
        self.assertEqual(result.records[0].profile_id, "8")
        self.assertEqual(result.total_count, 1)
        self.assertEqual(self.search.count([], self.f), 0)
        self.assertEqual(self.search.count([], self.f), 401)
        self.assertEqual(self.search.count([], self.f), 1)
        with self.assertRaises((ClayAPIError, KeyError)):
            self.search.count([], self.f)

    def test_partial_auto_is_not_a_complete_export(self):
        row = dict(id=17, latest_experience_title="Volunteer",
                   matched_experiences=[["Acme", "Director", "", "2025-03", "", True]])
        self.client.post.return_value = preview([row], 40, "partial")
        with self.assertRaisesRegex(ClayAPIError, "Partial preview"):
            self.search.search(filters=self.f, limit=50)
        self.assertEqual(self.client.post.call_count, 1)
        result = self.search.search(filters=self.f, mode="preview", limit=50)
        self.assertEqual(result.total_count, 40)
        self.assertEqual(result.records[0].job_title, "Director")
        self.assertEqual(result.records[0].company_name, "Acme")
        self.assertEqual(len(self.search.search(filters=self.f, limit=1).records), 1)
        self.client.post.return_value = preview([row], 0)
        self.assertEqual(len(self.search.search(filters=self.f, limit=50).records), 1)

    def test_company_source(self):
        r = CompanySearch(None)._parse_source(dict(name="Acme", size="201-500", industry="Automotive",
            primary_location={"country": "Germany", "city": "Berlin"}, clay_metadata={"clay_company_id": 45}))
        self.assertEqual((r.size, r.country, r.industries, r.clay_company_id), ("201-500", "Germany", "Automotive", "45"))

    def test_table(self):
        for added in (1, 2):
            with self.subTest(added=added), tempfile.TemporaryDirectory() as d, patch.object(runs, "RUNS_DIR", Path(d)):
                client = Mock(workspace_id=123)
                source = dict(name="A", clay_metadata={"clay_profile_id": 17},
                              social_urls={"linkedin": "url"}, structured_location={"country": "Germany"},
                              matched_experience={"company": {"name": "Acme", "domain": "example.org"}, "title": "VP"})
                client.post.side_effect = [
                    preview([{"id": 17}], 3, "partial"),
                    dict(tableId="t", viewId="v", workbookId="w", sourceId="s"),
                    {"results": [{"id": "r", "cells": {"f_people_search": {"externalContent": {"fullValue": source}}}}]},
                ]
                client.get.side_effect = [
                    {"runs": [{"status": "SUCCESS", "numberOfRowsAdded": added}]},
                    {"table": {"fields": [{"id": "f_people_search"}, {"id": "f_li", "typeSettings": {"formulaText": "social_urls.linkedin"}}]}},
                    {"results": ["r"]},
                ]
                def run():
                    return PeopleSearch(client).search(filters=self.f, mode="full", cleanup=True, limit=501, on_progress=lambda m: None)
                if added == 2:
                    with self.assertRaises(ClayAPIError):
                        run()
                    client.delete.assert_not_called()
                    continue
                rec = run().records[0]
                self.assertEqual((rec.company_domain, rec.job_title, rec.linkedin_url), ("example.org", "VP", "url"))
                self.assertEqual(client.post.call_args_list[1][0][0], "workspaces/123/search-dsl/send-to-table")
                self.assertEqual(client.delete.call_count, 2)

    def test_detach(self):
        self.client.post.side_effect = [preview([{"id": 1}]), dict(tableId="t", viewId="v", workbookId="w", sourceId="s")]
        with tempfile.TemporaryDirectory() as d, patch.object(runs, "RUNS_DIR", Path(d)):
            r = self.search.search(filters=self.f, mode="full", detach=True, on_progress=lambda m: None)
            self.assertEqual(r.run_status, "pending")
            self.assertTrue(Path(r.manifest_path).exists())
            self.client.delete.assert_not_called()

    def test_incomplete_batch(self):
        self.client.post.return_value = {"results": [{"id": "a"}]}
        with self.assertRaises(ClayAPIError):
            RecordFetcher(self.client).bulk_fetch("t", ["a", "b"], "f_people_search")
