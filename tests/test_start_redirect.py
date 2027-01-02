"""Start URL redirects should update only an automatically inferred crawl scope."""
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


class RedirectHandler(H):
    def do_GET(self):
        path = self.path
        self.server.hits.append(path)
        if path == "/robots.txt":
            return self.send(200, "User-agent: *\nDisallow: /blocked/\n", "text/plain")
        if path == "/old/":
            return self.send(301, "", headers={"Location": self.server.target + "/new/start/"})
        if path == "/docs":
            return self.send(301, "", headers={"Location": "/docs/"})
        if path == "/new/start/":
            return self.send(200, html("New start", 'Start <a href="http://%s/new/start/next">Next</a>' % self.headers["Host"]))
        if path == "/docs/":
            return self.send(200, html("Docs", 'Docs <a href="/sibling">Sibling</a>'))
        if path in ("/new/start/next", "/sibling"):
            return self.send(200, html("Child", "Child content"))
        if path == "/blocked/":
            return self.send(301, "", headers={"Location": "/new/start/"})
        return self.send(404, "Not found")


class StartRedirectTest(unittest.TestCase):
    def setUp(self):
        self.base, self.server = self.start_server()
        self.server.target = self.base

    def start_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        server.hits = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d" % server.server_port, server

    def run_fetch(self, path, *args):
        with tempfile.TemporaryDirectory() as dest, contextlib.redirect_stdout(io.StringIO()) as out:
            rc = df.main(["--url", self.base + path, "--retries", "1",
                          "--out", dest, *args])
            index = json.loads((pathlib.Path(dest) / "index.json").read_text(encoding="utf-8"))
            return rc, out.getvalue(), index

    def test_redirect_changes_inferred_path(self):
        rc, output, index = self.run_fetch("/old/")
        self.assertEqual(rc, 0)
        self.assertEqual([r["url"] for r in index],
                         [self.base + "/new/start/", self.base + "/new/start/next"])
        self.assertIn("discovery: ", output)
        self.assertIn(self.base + "/new/start/", output)
        self.assertLess(self.server.hits.index("/robots.txt"), self.server.hits.index("/old/"))

    def test_redirect_changes_inferred_origin(self):
        other, _ = self.start_server()
        self.server.target = other
        rc, output, index = self.run_fetch("/old/")
        self.assertEqual(rc, 0)
        self.assertEqual([r["url"] for r in index], [other + "/new/start/", other + "/new/start/next"])
        self.assertIn(other + "/new/start/", output)

    def test_trailing_slash_keeps_existing_prefix(self):
        rc, output, index = self.run_fetch("/docs")
        self.assertEqual(rc, 0)
        self.assertEqual([r["url"] for r in index], [self.base + "/docs", self.base + "/sibling"])
        self.assertIn("links from / down to depth", output)

    def test_explicit_prefix_is_not_changed(self):
        rc, output, index = self.run_fetch("/old/", "--prefix", "/old/")
        self.assertEqual(rc, 0)
        self.assertEqual([r["url"] for r in index], [self.base + "/old/"])
        self.assertIn("links from /old/ down to depth", output)
        self.assertEqual(self.server.hits.count("/old/"), 1)

    def test_disallowed_start_is_not_requested(self):
        rc, _, index = self.run_fetch("/blocked/")
        self.assertEqual(rc, 2)
        self.assertEqual(index[0]["status"], "robots")
        self.assertNotIn("/blocked/", self.server.hits)
        self.assertNotIn("/new/start/", self.server.hits)
