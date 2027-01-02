# -*- coding: utf-8 -*-
"""A listed .md page is kept once when the same page also appears as .html."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import docs_fetch as df  # noqa: E402


class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, ctype):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        base = "http://%s" % self.headers.get("Host")
        if path == "/llms.txt":
            return self.send(200, "# G\n\n- [A](%s/guide/a.md)\n" % base, "text/plain; charset=utf-8")
        if path == "/sitemap.xml":
            return self.send(200, "<?xml version=\"1.0\"?><urlset>"
                             "<url><loc>%s/guide/a.html</loc></url>"
                             "<url><loc>%s/guide/c.html</loc></url>"
                             "<url><loc>%s/guide/x.html</loc></url>"
                             "<url><loc>%s/guide/x/</loc></url></urlset>" % (base, base, base, base),
                             "application/xml")
        if path == "/guide/a.md":
            return self.send(200, "# A\n\nA text from Markdown.\n", "text/markdown; charset=utf-8")
        if path == "/guide/a.html":
            return self.send(200, "<html><head><title>A</title></head><body><main>A text from HTML.</main></body></html>",
                             "text/html; charset=utf-8")
        if path == "/guide/c.html":
            return self.send(200, "<html><head><title>C</title></head><body><main>C text.</main></body></html>",
                             "text/html; charset=utf-8")
        if path in ("/guide/x.html", "/guide/x/"):
            title = "X html" if path.endswith(".html") else "X slash"
            return self.send(200, "<html><head><title>%s</title></head><body><main>%s text.</main></body></html>"
                             % (title, title), "text/html; charset=utf-8")
        return self.send(404, "not found", "text/plain")


class MdHtmlPairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        cls.tmp = tempfile.mkdtemp(prefix="docs_fetch_md_html_")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_md_twin_is_kept_once_and_other_html_pages_stay(self):
        dest = os.path.join(self.tmp, "g")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = df.main(["--url", self.base + "/guide/a.html", "--out", dest,
                          "--connections", "2", "--backoff", "0.05", "--timeout", "10"])
        self.assertEqual(rc, 0, out.getvalue())
        with open(os.path.join(dest, "index.json"), encoding="utf-8") as f:
            idx = json.load(f)
        pages = sorted(i["url"].replace(self.base, "") for i in idx)
        self.assertEqual(pages, ["/guide/a.md", "/guide/c.html", "/guide/x.html", "/guide/x/"])
        self.assertNotIn("/guide/a.html", pages)
        with open(os.path.join(dest, "all.md"), encoding="utf-8") as f:
            everything = f.read()
        self.assertIn("A text from Markdown.", everything)
        self.assertNotIn("A text from HTML.", everything)

    def test_cap_seeds_skips_html_start_when_md_is_listed(self):
        base = self.base + "/guide/"
        log = []
        seeds = df._cap_seeds(base + "a.html", [base + "a.md"], 10, log)
        self.assertEqual(seeds, [base + "a.md"])


if __name__ == "__main__":
    unittest.main()
