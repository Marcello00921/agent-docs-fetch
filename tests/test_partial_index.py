"""Indexed runs report missing in-scope links and follow them when --depth is set."""
import contextlib
import io
import json
import pathlib
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import docs_fetch as df
from tests.test_docs_fetch import H, html


class PartialIndexHandler(H):
    def do_GET(self):
        path = self.path
        if path == "/i/llms.txt":
            return self.send(200, self.server.index_text, "text/plain")
        if path == "/i/a.html":
            return self.send(200, html("A", '<h1>A</h1><a href="b.html">B</a><a href="/other/x.html">Out</a>'))
        if path == "/i/a-equiv.html":
            return self.send(
                200,
                html("A", '<h1>A</h1><a href="b.md">B md</a><a href="b.html">B html</a><a href="b/">B dir</a>'),
            )
        if path in ("/i/b.html", "/i/b.md", "/i/b/"):
            return self.send(200, html("B", "<h1>B</h1>"))
        if path == "/i/c.html":
            return self.send(200, html("C", "<h1>C</h1>"))
        return self.send(404, "Not found")


class PartialIndexTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PartialIndexHandler)
        self.server.index_text = "[A](/i/a.html)\n"
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_port

    def run_fetch(self, start, *args):
        with tempfile.TemporaryDirectory() as dest, contextlib.redirect_stdout(io.StringIO()) as out:
            rc = df.main(["--url", self.base + start, "--retries", "1", "--out", dest, *args])
            index = json.loads((pathlib.Path(dest) / "index.json").read_text(encoding="utf-8"))
            return rc, out.getvalue(), index

    def test_reports_missing_in_scope_link_without_depth(self):
        rc, output, index = self.run_fetch("/i/a.html")
        self.assertEqual(rc, 0)
        self.assertEqual([r["url"] for r in index], [self.base + "/i/a.html"])
        self.assertIn("discovery: 1 linked page is not in /i/llms.txt; --depth 1 downloads it", output)

    def test_downloads_missing_link_with_depth_1_and_respects_max_pages(self):
        rc, output, index = self.run_fetch("/i/a.html", "--depth", "1")
        self.assertEqual(rc, 0)
        self.assertEqual({r["url"] for r in index}, {self.base + "/i/a.html", self.base + "/i/b.html"})
        self.assertNotIn("linked page", output)

        rc_cap, _, index_cap = self.run_fetch("/i/a.html", "--depth", "1", "--max-pages", "1")
        self.assertEqual(rc_cap, 0)
        self.assertEqual(len(index_cap), 1)

    def test_complete_index_prints_nothing_extra(self):
        self.server.index_text = "[A](/i/a.html)\n[B](/i/b.html)\n"
        rc, output, index = self.run_fetch("/i/a.html")
        self.assertEqual(rc, 0)
        self.assertEqual(len(index), 2)
        self.assertNotIn("not in /i/llms.txt", output)

    def test_md_html_and_trailing_slash_count_as_same_page(self):
        self.server.index_text = "[A](/i/a-equiv.html)\n"
        rc, output, _ = self.run_fetch("/i/a-equiv.html")
        self.assertEqual(rc, 0)
        self.assertIn("discovery: 1 linked page is not in /i/llms.txt; --depth 1 downloads it", output)

        self.server.index_text = "[A](/i/a-equiv.html)\n[B](/i/b.md)\n"
        rc2, output2, _ = self.run_fetch("/i/a-equiv.html")
        self.assertEqual(rc2, 0)
        self.assertNotIn("not in /i/llms.txt", output2)
