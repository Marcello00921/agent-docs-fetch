"""Immediate HTML redirects, served entirely on loopback."""
import collections
import json
import pathlib
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

import docs_fetch as df
from tests.test_docs_fetch import H


def refresh(target):
    return '<meta http-equiv="refresh" content="0; url=%s">' % target


class Site(H):
    def do_GET(self):
        self.server.hits[self.path] += 1
        if self.path == "/robots.txt":
            return self.send(200, "User-agent: *\nDisallow: /docs/private\n", "text/plain")
        if self.path == "/docs/llms.txt" and self.server.index:
            return self.send(200, self.server.index, "text/plain")
        if self.path in self.server.pages:
            return self.send(200, self.server.pages[self.path])
        self.send(404, "not found", "text/plain")


class MetaRefresh(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        cls.base = "http://127.0.0.1:%d/docs/" % cls.site.server_port
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.site.shutdown()
        cls.site.server_close()

    def setUp(self):
        self.site.hits = collections.Counter()
        self.site.index = ""
        self.site.pages = {
            "/docs/": '<main>Start <a href="old.html">old</a></main>',
            "/docs/old.html": refresh("new.html") + '<h1>Redirecting</h1><a href="new.html">Click here</a>',
            "/docs/new.html": '<main>The moved text. <a href="extra">extra</a></main>',
        }

    def fetch(self, *args):
        with tempfile.TemporaryDirectory() as dest:
            rc = df.main(["--url", self.base, "--out", dest, *args])
            self.assertEqual(rc, 0)
            index = json.loads(pathlib.Path(dest, "index.json").read_text(encoding="utf-8"))
            text = pathlib.Path(dest, "all.md").read_text(encoding="utf-8")
            return {i["url"][len(self.base):]: i for i in index}, text

    def test_stub_at_last_depth_is_replaced(self):
        index, text = self.fetch("--depth", "1")
        self.assertNotIn("Click here", text)
        self.assertEqual(text.count("The moved text."), 1)
        self.assertEqual(index["old.html"]["status"], "redirect")
        self.assertNotIn("file", index["old.html"])
        self.assertEqual(index["new.html"]["depth"], 1)
        self.assertNotIn("extra", index)

    def test_negative_control_without_redirect_detection(self):
        with mock.patch.object(df, "_redirect_notice", return_value=False):
            _, text = self.fetch("--depth", "1")
        self.assertIn("Click here", text)
        self.assertNotIn("The moved text.", text)

    def test_index_follows_only_refreshes_even_at_page_cap(self):
        self.site.index = "[old](old.html)\n[alias](alias)\n"
        self.site.pages["/docs/alias"] = refresh("middle")
        self.site.pages["/docs/middle"] = '<meta content="0; URL=\'new.html#top\'" HTTP-EQUIV=Refresh>'
        index, text = self.fetch("--max-pages", "3")
        self.assertEqual(text.count("The moved text."), 1)
        self.assertEqual(self.site.hits["/docs/new.html"], 1)
        self.assertEqual(index["new.html"]["depth"], 0)
        self.assertEqual(index["middle"]["status"], "redirect")
        self.assertNotIn("extra", index)

    def test_target_only_and_base_href(self):
        self.site.pages["/docs/old.html"] = (
            '<base href="sub/">' + refresh("new.html") + '<a href="other">Click here</a>')
        page = df.Fetcher().page(self.base + "old.html")
        self.assertEqual(page["links"], [self.base + "sub/new.html"])

    def test_generated_notice_with_fallback_link(self):
        self.site.pages["/docs/old.html"] = (
            '<title>Redirecting&hellip;</title>' + refresh("new.html") + '<h1>Redirecting&hellip;</h1>'
            '<a href="new.html">Click here if you are not redirected.</a>')
        page = df.Fetcher().page(self.base + "old.html")
        self.assertEqual(page["status"], "redirect")

    def test_keep_real_text_delays_and_commented_tags(self):
        for html in (refresh("new.html") + "<main><p>Use git status.</p></main>",
                     '<meta http-equiv="refresh" content="300; url=new.html">',
                     '<meta http-equiv="refresh" content="300">',
                     "<!-- " + refresh("new.html") + " -->",
                     "<script>var example = '" + refresh("new.html") + "';</script>"):
            with self.subTest(html=html):
                self.site.pages["/docs/old.html"] = html
                self.assertEqual(df.Fetcher().page(self.base + "old.html")["status"], "ok")

    def test_loop_scope_and_robots(self):
        self.site.index = "[a](a)\n[out](out)\n[blocked](blocked)\n"
        self.site.pages.update({"/docs/a": refresh("b"), "/docs/b": refresh("a"),
                                "/docs/out": refresh("/elsewhere"), "/docs/blocked": refresh("private")})
        index, _ = self.fetch()
        self.assertEqual(index["b"]["status"], "redirect")
        self.assertEqual(self.site.hits["/docs/a"], 1)
        self.assertEqual(self.site.hits["/docs/b"], 1)
        self.assertEqual(index["private"]["status"], "robots")
        self.assertNotIn("/docs/private", self.site.hits)
        self.assertNotIn("/elsewhere", self.site.hits)

    def test_chain_is_bounded(self):
        self.site.index = "[first](0)\n"
        limit = df.MAX_REFRESH_HOPS
        self.site.pages.update({"/docs/%d" % i: refresh(str(i + 1)) for i in range(limit + 2)})
        index, _ = self.fetch()
        self.assertIn(str(limit), index)
        self.assertNotIn(str(limit + 1), index)
