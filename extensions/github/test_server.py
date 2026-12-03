import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import server


class CacheTests(unittest.TestCase):
    def test_concurrent_requests_share_one_load(self):
        cache = server.Cache(120)
        started, release = threading.Event(), threading.Event()
        calls = []

        def load():
            calls.append(1)
            started.set()
            self.assertTrue(release.wait(2))
            return {"value": 7}

        with ThreadPoolExecutor(max_workers=8) as pool:
            first = pool.submit(cache.get, "same", load)
            self.assertTrue(started.wait(2))
            others = [pool.submit(cache.get, "same", load) for _ in range(7)]
            release.set()
            self.assertEqual(first.result(), {"value": 7})
            self.assertTrue(all(task.result() == {"value": 7} for task in others))
        self.assertEqual(len(calls), 1)

    def test_expiry_refresh_and_capacity(self):
        cache = server.Cache(120, 2)
        with patch.object(server.time, "monotonic", return_value=0):
            self.assertEqual(cache.get("a", lambda: 1), 1)
        with patch.object(server.time, "monotonic", return_value=119):
            self.assertEqual(cache.get("a", lambda: 2), 1)
            self.assertEqual(cache.get("a", lambda: 3, refresh=True), 3)
        with patch.object(server.time, "monotonic", return_value=240):
            self.assertEqual(cache.get("a", lambda: 4), 4)
            cache.get("b", lambda: 5)
            cache.get("c", lambda: 6)
        self.assertEqual(list(cache.values), ["b", "c"])

    def test_failed_load_can_be_retried(self):
        cache = server.Cache(120)
        with self.assertRaisesRegex(ValueError, "offline"):
            cache.get("a", lambda: (_ for _ in ()).throw(ValueError("offline")))
        self.assertEqual(cache.get("a", lambda: 42), 42)


class GitHubTests(unittest.TestCase):
    def setUp(self):
        self.cache_patch = patch.multiple(server, REPOSITORIES=server.Cache(600, 1), LISTS=server.Cache(120), DETAILS=server.Cache(120))
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)
        self.calls = []

    def gh(self, *args):
        self.calls.append(args)
        if args[1] != "graphql":
            return "example/desk\nexample/help\nexample/desk\n"
        return json.dumps({"data":{"search":{"nodes":[{"__typename":"Issue" if any("is:issue" in arg for arg in args) else "PullRequest", "number":7,"title":"Test","repository":{"nameWithOwner":"example/desk"},"updatedAt":"2026-12-01T12:00:00Z"}],"pageInfo":{"hasNextPage":False}}}})

    @patch.object(server, "gh")
    def test_switching_tabs_reuses_repositories_and_both_lists(self, gh):
        gh.side_effect = self.gh
        prs = server.items({"kind": "prs"})
        issues = server.items({"kind": "issues"})
        self.assertEqual(server.items({"kind": "prs"}), prs)
        self.assertEqual(server.items({"kind": "issues"}), issues)
        self.assertEqual(prs["repositories"], 2)
        self.assertEqual(len(self.calls), 3)
        server.items({"kind": "prs", "refresh": "1"})
        self.assertEqual(len(self.calls), 5)

    @patch.object(server, "gh")
    def test_filter_query_kind_and_limit_have_distinct_cache_keys(self, gh):
        gh.side_effect = self.gh
        for params in ({}, {"state": "closed"}, {"query": "label:bug"}, {"limit": "60"}, {"kind": "issues"}):
            server.items(params)
            server.items(params)
        self.assertEqual(len(self.calls), 6)
        query = next(call for call in self.calls if any("label:bug" in arg for arg in call))
        self.assertTrue(any(arg.startswith("q=") and "label:bug" in arg for arg in query))

    @patch.object(server, "gh")
    def test_search_drops_items_outside_accessible_repositories(self, gh):
        gh.side_effect = lambda *args: "example/desk\n" if args[1] != "graphql" else json.dumps({"data":{"search":{"nodes":[
            {"__typename":"PullRequest", "repository":{"nameWithOwner":"foreign/repo"}}], "pageInfo":{"hasNextPage":False}}}})
        self.assertEqual(server.items({"query": "repo:foreign/repo"})["items"], [])

    @patch.object(server, "gh")
    def test_details_are_cached_and_preserve_body_as_text(self, gh):
        gh.return_value = json.dumps({"title": "Example", "number": 7, "body": "<script>unsafe()</script>", "body_html": "<p>Description</p>", "state": "closed", "merged": True,
                                    "user": {"login": "tester"}, "updated_at": "2026-12-01", "head": {"ref": "fix"}, "base": {"ref": "main"}})
        params = {"kind": "prs", "repo": "example/desk", "number": "7"}
        result = server.detail(params)
        self.assertEqual(server.detail(params), result)
        self.assertEqual(gh.call_count, 1)
        self.assertEqual(result["state"], "merged")
        self.assertEqual(result["body"], "<script>unsafe()</script>")
        self.assertEqual(result["bodyHtml"], "<p>Description</p>")
        self.assertIn("Accept: application/vnd.github.full+json", gh.call_args.args)
        self.assertEqual(gh.call_args.args[-1], "repos/example/desk/pulls/7")

    @patch.object(server.subprocess, "run")
    @patch.object(server.sys, "platform", "darwin")
    def test_open_uses_system_browser_with_validated_issue_url(self, run):
        run.return_value.returncode = 0
        server.open_item({"kind": "issues", "repo": "example/desk", "number": 7})
        self.assertEqual(run.call_args.args[0], ["open", "https://github.com/example/desk/issues/7"])
        for params in ({"kind": "prs", "repo": "--help", "number": 7}, {"kind": "prs", "repo": "a/b?next=evil", "number": 7},
                       {"kind": "issues", "repo": "a/b", "number": "-1"}, {"kind": "prs", "repo": [], "number": 7}):
            with self.assertRaises(ValueError):
                server.open_item(params)
        self.assertEqual(run.call_count, 1)

    @patch.object(server.subprocess, "run")
    @patch.object(server.sys, "platform", "darwin")
    def test_description_links_only_open_web_urls(self, run):
        run.return_value.returncode = 0
        server.open_item({"url": "https://github.com/example/desk/releases"})
        self.assertEqual(run.call_args.args[0], ["open", "https://github.com/example/desk/releases"])
        for url in ("javascript:alert(1)", "file:///etc/passwd", "https://user:secret@example.com", "https://example.com\n--args", "--help", 5):
            with self.assertRaises(ValueError):
                server.open_item({"url": url})
        self.assertEqual(run.call_count, 1)

    def test_invalid_filters_are_rejected_before_network_access(self):
        for params in ({"kind": "other"}, {"state": "unknown"}, {"kind": "issues", "state": "merged"}):
            with self.assertRaises(ValueError):
                server.items(params)


if __name__ == "__main__":
    unittest.main()
