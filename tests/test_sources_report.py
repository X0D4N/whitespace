"""Tests for sources.fetch error mapping, novelty provider shaping and radar HTML."""

import io
import unittest
import urllib.error
from unittest.mock import patch

from whitespace import novelty, report, sources


def _http_error(code):
    return urllib.error.HTTPError("https://x.test", code, "err", {}, io.BytesIO(b""))


class TestFetch(unittest.TestCase):
    def test_success_decodes_body(self):
        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with patch("urllib.request.urlopen", return_value=Resp(b"hello")):
            self.assertEqual(sources.fetch("https://x.test"), "hello")

    def test_403_and_429_map_to_rate_limited(self):
        for code in (403, 429):
            with (
                patch("urllib.request.urlopen", side_effect=_http_error(code)),
                self.assertRaises(sources.RateLimited),
            ):
                sources.fetch("https://x.test")

    def test_other_http_error_maps_to_source_unavailable(self):
        with (
            patch("urllib.request.urlopen", side_effect=_http_error(404)),
            self.assertRaises(sources.SourceUnavailable),
        ):
            sources.fetch("https://x.test")

    def test_network_failure_maps_to_source_unavailable(self):
        with (
            patch("urllib.request.urlopen", side_effect=TimeoutError("slow")),
            self.assertRaises(sources.SourceUnavailable),
        ):
            sources.fetch("https://x.test")

    def test_fetch_json_parses(self):
        with patch.object(sources, "fetch", return_value='{"a": 1}'):
            self.assertEqual(sources.fetch_json("https://x.test"), {"a": 1})

    def test_fetch_json_non_json_maps_to_source_unavailable(self):
        """A bot-wall or rate-limit page is a dead source, not a crash."""
        with (
            patch.object(sources, "fetch", return_value="<html>blocked</html>"),
            self.assertRaises(sources.SourceUnavailable),
        ):
            sources.fetch_json("https://x.test")

    def test_oversized_body_is_refused(self):
        class Huge:
            def read(self, n=-1):
                return b"x" * (sources.MAX_BYTES + 1)

        with self.assertRaises(sources.SourceUnavailable):
            sources._read_body(Huge(), "https://x.test")

    def test_body_at_the_cap_is_read(self):
        class AtCap:
            def read(self, n=-1):
                return b"y" * sources.MAX_BYTES

        self.assertEqual(len(sources._read_body(AtCap(), "https://x.test")),
                         sources.MAX_BYTES)


class TestProviderShaping(unittest.TestCase):
    def test_github_maps_fields(self):
        payload = {"items": [{
            "full_name": "user/tool", "description": None,
            "html_url": "https://github.com/user/tool", "stargazers_count": 42,
        }]}
        with patch.object(novelty.sources, "fetch_json", return_value=payload):
            out = novelty._github("q")
        self.assertEqual(len(out), 1)
        item = out[0]
        self.assertEqual(item["source"], "github")
        self.assertEqual(item["name"], "user/tool")
        self.assertEqual(item["blurb"], "")  # missing description becomes empty
        self.assertEqual(item["meta"], "★ 42")

    def test_github_returns_empty_on_source_failure(self):
        for exc in (sources.SourceUnavailable("x"), sources.RateLimited("x")):
            with patch.object(novelty.sources, "fetch_json", side_effect=exc):
                self.assertEqual(novelty._github("q"), [])

    def test_hn_falls_back_to_item_url_when_missing(self):
        payload = {"hits": [{"title": "Show HN: thing", "url": None,
                             "objectID": "123", "points": 7}]}
        with patch.object(novelty.sources, "fetch_json", return_value=payload):
            out = novelty._hn("q")
        self.assertEqual(out[0]["url"], "https://news.ycombinator.com/item?id=123")
        self.assertEqual(out[0]["meta"], "7 points")
        self.assertEqual(out[0]["source"], "hackernews")

    def test_hn_returns_empty_on_source_failure(self):
        with patch.object(novelty.sources, "fetch_json",
                          side_effect=sources.SourceUnavailable("x")):
            self.assertEqual(novelty._hn("q"), [])


def _scan(themes, sources_map):
    return {"themes": themes, "sources": sources_map}


class TestRadarSection(unittest.TestCase):
    def test_no_scan_returns_placeholder(self):
        themes, src = report._radar_section(None)
        self.assertEqual(themes, "")
        self.assertIn("No scan yet", src)

    def test_html_is_escaped(self):
        scan = _scan(
            [{"theme": "<script>alert(1)</script>", "count": 2}],
            {"github": {"items": [{"name": "<b>x</b>", "url": "https://x.test",
                                   "blurb": "", "meta": "", "themes": []}],
                        "status": "ok"}},
        )
        themes, src = report._radar_section(scan)
        self.assertNotIn("<script>", themes)
        self.assertIn("&lt;script&gt;", themes)
        self.assertNotIn("<b>x</b>", src)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", src)

    def test_top_theme_bar_is_full_width(self):
        scan = _scan(
            [{"theme": "big", "count": 4}, {"theme": "small", "count": 2}],
            {},
        )
        themes, _ = report._radar_section(scan)
        self.assertIn("width:100%", themes)
        self.assertIn("width:50%", themes)

    def test_source_with_no_items_shows_unavailable_note(self):
        scan = _scan([], {"github": {"items": [], "status": "HTTP 503"}})
        _, src = report._radar_section(scan)
        self.assertIn("source unavailable this run", src)


if __name__ == "__main__":
    unittest.main()


class TestNpmProvider(unittest.TestCase):
    def test_npm_maps_fields(self):
        payload = {"objects": [{"package": {
            "name": "cool-pkg", "description": "does things",
            "version": "1.2.3", "keywords": ["agent", "lint"],
            "links": {"npm": "https://www.npmjs.com/package/cool-pkg"},
        }}]}
        with patch.object(novelty.sources, "fetch_json", return_value=payload):
            out = novelty._npm("q")
        self.assertEqual(len(out), 1)
        item = out[0]
        self.assertEqual(item["source"], "npm")
        self.assertEqual(item["name"], "cool-pkg")
        self.assertEqual(item["url"], "https://www.npmjs.com/package/cool-pkg")
        self.assertEqual(item["meta"], "v1.2.3")
        self.assertIn("agent lint", item["text"])

    def test_npm_url_falls_back_to_homepage(self):
        payload = {"objects": [{"package": {
            "name": "p", "links": {"homepage": "https://p.example"},
        }}]}
        with patch.object(novelty.sources, "fetch_json", return_value=payload):
            out = novelty._npm("q")
        self.assertEqual(out[0]["url"], "https://p.example")

    def test_npm_returns_empty_on_source_failure(self):
        for exc in (sources.SourceUnavailable("x"), sources.RateLimited("x")):
            with patch.object(novelty.sources, "fetch_json", side_effect=exc):
                self.assertEqual(novelty._npm("q"), [])
