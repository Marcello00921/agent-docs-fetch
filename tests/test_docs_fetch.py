# -*- coding: utf-8 -*-
"""Tests for docs_fetch against a local fake HTTP server (no network). Run: python -m unittest"""
import collections
import contextlib
import email.utils
import io
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import docs_fetch as df  # noqa: E402

DELAY = 0.25
N = 12
STATE = {"hits": collections.Counter(), "live": 0, "peak": 0, "agents": []}
LOCK = threading.Lock()


def md(title, date, body):
    return ("---\ntitle: %s\ndate: %s\n---\n\n> ## Documentation Index\n> Fetch the complete documentation "
            "index at: http://x/llms.txt\n> Use this file to discover all available pages.\n\n# %s\n\n%s\n"
            % (title, date, title, body))


def html(title, body, links="", head=""):
    return ("<!doctype html><html><head>%s<title>%s | Site</title></head><body><header>Site top</header>"
            "<nav>%s</nav><article><h1>%s</h1><p>%s</p><img src=a.png alt=\"flow diagram\"></article>"
            "<script>script_junk()</script><footer>footer text</footer></body></html>"
            % (head, title, links, title, body))


CHAIN = {"/d/": ("Root D", "root text</p><div><span>Author</span><span>Jane Doe</span></div>"
                           "<pre><span>def</span> <span>f</span>():\n    <span>return</span> 1</pre><p>end",
                 '<a href="/d/n1">n1</a> <a href="/out/y">out</a> <a href="secret">s</a> <a href="#top">top</a>'),
         "/d/n1": ("Level 1", "text n1", '<a href="n2">n2</a> <a href="/d/">root</a>'),
         "/d/n2": ("Level 2", "text n2", '<a href="/d/n3">n3</a>'),
         "/d/n3": ("Level 3", "text n3", ""),
         "/d/secret": ("Secret", "should not be read", ""),
         "/out/y": ("Out", "outside the prefix", ""),
         "/s/": ("Root S", "sitemap root", ""),
         "/s/one": ("S one", "sitemap page one", ""),
         "/s/two": ("S two", "sitemap page two", ""),
         # Read the Docs style: the version sitemap lists only the version root
         "/r/": ("Root R", "version root", '<a href="/r/install">install</a> <a href="/r/api">api</a>'),
         "/r/install": ("R install", "install page", ""),
         "/r/api": ("R api", "api page", ""),
         # minified HTML5 (Docusaurus and others): attribute values without quotes
         "/u/": ("Root U", "unquoted root", "<a class=nav href=/u/one>one</a> <a href=two>two</a>"),
         "/u/one": ("U one", "unquoted page one", ""),
         "/u/two": ("U two", "unquoted page two", ""),
         # HTML <base href>: the root link must resolve under /b/nested/, not under /b/.
         "/b/": ("Base root", 'root <a href="child">child</a>', "", '<base href="/b/nested/">'),
         "/b/nested/child": ("Base child", "child text", ""),
         # The base changes link resolution, but must not change the crawl scope from --url.
         "/b/scope/": ("Base scope", 'scope <a href="child">child</a>', "", '<base href="/outside/">'),
         "/outside/child": ("Outside child", "must not be crawled", ""),
         # a site under a base path (playwright.dev/python/): the sitemap lives at /k/sitemap.xml,
         # neither at the origin root nor at the /k/docs/ prefix
         "/k/docs/a": ("K a", "base-path page a", ""),
         "/k/docs/b": ("K b", "base-path page b", ""),
         "/ls/": ("LS root", "ls root text", ""),
         "/ls/one": ("LS one", "ls one text", ""),
         "/ls/guide/": ("LS guide", "ls guide text", ""),
         "/ls/extra/": ("LS extra", "ls extra text", ""),
         "/le/": ("LE root", "le root text", ""),
         "/le/a": ("LE a", "le a text", ""),
         "/le/b/": ("LE b", "le b text", "")}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, status, body, ctype="text/html; charset=utf-8", headers=None):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_bytes(self, status, data, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        with LOCK:
            STATE["agents"].append(self.headers.get("User-Agent"))
            STATE["hits"][path] += 1
            n = STATE["hits"][path]
        base = "http://%s" % self.headers.get("Host")
        MD = "text/markdown; charset=utf-8"
        if path == "/robots.txt":
            return self.send(200, "User-agent: *\nDisallow: /d/secret\n\nSitemap: %s/sitemap.xml\n" % base, "text/plain")
        if path == "/sitemap.xml":
            return self.send(200, "<?xml version=\"1.0\"?><urlset><url><loc>%s/s/one</loc><lastmod>2026-08-15</lastmod>"
                             "</url><url><loc>%s/s/two</loc></url></urlset>" % (base, base), "application/xml")
        if path == "/r/sitemap.xml":
            return self.send(200, "<?xml version=\"1.0\"?><urlset><url><loc>%s/r/</loc></url></urlset>" % base,
                             "application/xml")
        if path == "/k/sitemap.xml":
            return self.send(200, "<?xml version=\"1.0\"?><urlset><url><loc>%s/k/docs/a</loc></url>"
                             "<url><loc>%s/k/docs/b</loc></url><url><loc>%s/k/blog/x</loc></url></urlset>"
                             % (base, base, base), "application/xml")
        if path in ("/js/markdown.md", "/js/suffix.md"):
            return self.send(200, "Real Markdown with `<script src=app.js>` as an example.\n", MD)
        js = '<script src="/js/app.js"></script>'
        js_pages = {
            "/js/shell": "<head><title>JS docs</title>" + js + "</head><body><div id=app></div>"
                         '<nav><a href="/js/short">Short</a></nav></body>',
            "/js/body": "<body><div id=app> </div><SCRIPT defer SRC=/js/app.js></SCRIPT></body>",
            "/js/short": "<head>" + js + "</head><body><p>Try it.</p></body>",
            "/js/empty": "<body><div> </div></body>",
            "/js/comment": "<head><!-- " + js + " --></head><body></body>",
            "/js/inline": "<head><script>var tag = '<script src=app.js>';</script></head><body></body>",
            "/js/data-src": '<head><script data-src="/js/app.js"></script></head><body></body>',
            "/js/empty-src": '<head><script src=""></script></head><body></body>',
            "/js/malformed": "<head><![bogus]></head><body></body>",
            "/js/suffix": "<head>" + js + "</head><body><div id=app></div></body>",
        }
        if path in js_pages:
            return self.send(200, "<html>" + js_pages[path] + "</html>")
        if path == "/ls/llms.txt":
            return self.send(200, "# LS\n\n- [One](%s/ls/one)\n- [Guide](%s/ls/guide/)\n" % (base, base),
                             "text/plain; charset=utf-8")
        if path == "/ls/sitemap.xml":
            return self.send(200, "<?xml version=\"1.0\"?><urlset>"
                             "<url><loc>%s/ls/one</loc></url>"
                             "<url><loc>%s/ls/guide/index.md</loc></url>"
                             "<url><loc>%s/ls/extra/</loc><lastmod>2026-12-30</lastmod></url>"
                             "<url><loc>%s/ls/extra/</loc></url>"
                             "<url><loc>%s/outside/ignored</loc></url>"
                             "<url><loc>%s/ls/logo.png</loc></url></urlset>"
                             % (base, base, base, base, base, base), "application/xml")
        if path == "/le/llms.txt":
            return self.send(200, "# LE\n\n- [A](%s/le/a)\n- [B](%s/le/b/)\n" % (base, base),
                             "text/plain; charset=utf-8")
        if path == "/le/sitemap.xml":
            return self.send(200, "<?xml version=\"1.0\"?><urlset>"
                             "<url><loc>%s/le/a</loc></url>"
                             "<url><loc>%s/le/b/index.md</loc></url></urlset>" % (base, base),
                             "application/xml")
        if path.startswith("/c/"):           # charset only in <meta>, body is iso-8859-1 bytes
            meta = {"meta": '<meta charset="iso-8859-1">',
                    "http-equiv": '<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">',
                    "unknown": '<meta charset="no-such-charset">',
                    "header-wins": '<meta charset="iso-8859-1">'}[path[3:]]
            ctype = "text/html; charset=utf-8" if path == "/c/header-wins" else "text/html"
            body = ("<html><head>%s</head><body><main><h1>Caf\xe9</h1>"
                    "<p>d\xe9j\xe0 vu</p></main></body></html>" % meta)
            return self.send_bytes(200, body.encode("iso-8859-1"), ctype)
        if path.startswith("/retry/"):      # 503 once, with a Retry-After in the shape named
            if n > 1:
                return self.send(200, "ok", "text/plain")
            ra = {"date": email.utils.formatdate(time.time() + 30, usegmt=True),
                  "past": email.utils.formatdate(time.time() - 30, usegmt=True),
                  "far": email.utils.formatdate(time.time() + 3600, usegmt=True),
                  "garbage": "soon",
                  "absurd": "Fri, 31 Dec 99999999999999999999 23:59:59 GMT"}[path[len("/retry/"):]]
            return self.send(503, "busy", "text/plain", {"Retry-After": ra})
        if path == "/a/llms.txt":
            items = "\n".join("- [Page %d](%s/a/p%d.md): part %d" % (i, base, i, i) for i in range(1, N + 1))
            return self.send(200, "# Doc A\n\n## Pages\n\n%s\n- [Limit](/a/limit.md)\n- [Broken](/a/broken.md)\n"
                             "- [Gone](/a/gone.md)\n- [Outside](/out/x.md)\n- [Other host](http://other.invalid/a/y.md)\n"
                             % items, "text/plain; charset=utf-8")
        m = re.fullmatch(r"/a/p(\d+)\.md", path)
        if m:
            with LOCK:
                STATE["live"] += 1
                STATE["peak"] = max(STATE["peak"], STATE["live"])
            time.sleep(DELAY)
            with LOCK:
                STATE["live"] -= 1
            i = int(m.group(1))
            return self.send(200, md("Page %d" % i, "2026-09-%02d" % i, "body of page %d " % i * 20), MD)
        if path == "/a/limit.md":
            if n <= 2:
                return self.send(429, "slow down", "text/plain")
            return self.send(200, md("Limit", "2026-09-20", "passed after the 429"), MD)
        if path == "/a/broken.md":
            return self.send(500, "internal error", "text/plain")
        if path in ("/a/", "/a"):
            return self.send(200, html("Index A", "doc A entry"))
        if path in CHAIN:
            return self.send(200, html(*CHAIN[path]))
        if path == "/m/page":
            if "text/markdown" in (self.headers.get("Accept") or ""):
                return self.send(200, "# Negotiated\n\nmarkdown through Accept\n", MD)
            return self.send(200, html("Negotiated HTML", "html"))
        if path.startswith("/t/"):           # exists for a browser; 404 or 500 when Markdown is asked for
            if "text/markdown" in (self.headers.get("Accept") or ""):
                return self.send(500 if path == "/t/five" else 404, "no .md here", "text/plain")
            if path == "/t/sec/llms.txt":
                return self.send(200, "# Section\n\n- [One](%s/t/sec/one)\n" % base, "text/plain; charset=utf-8")
            if path in ("/t/sec/", "/t/sec/one", "/t/four", "/t/five"):
                return self.send(200, html("Browser only", "text of %s" % path))
        if path == "/gh-api/repos/o/r":
            return self.send(200, json.dumps({"full_name": "o/r", "default_branch": "main", "description": "test repo",
                                              "license": {"name": "MIT License", "spdx_id": "MIT"},
                                              "pushed_at": "2026-09-27T10:00:00Z"}), "application/json")
        if path == "/gh-api/repos/o/r/git/trees/main":
            tree = [{"path": p, "type": "blob"} for p in ("README.md", "LICENSE", "docs/guide.md", "docs/img.png",
                                                         "src/x.py", "docs/sub/advanced.mdx")]
            return self.send(200, json.dumps({"tree": tree, "truncated": False}), "application/json")
        if path == "/gh-api/repos/o/r/commits":
            return self.send(200, json.dumps([{"sha": "abcdef1234", "commit": {
                "message": "feat: first", "author": {"name": "Jane", "date": "2026-09-27"}}}]), "application/json")
        if path == "/gh-api/repos/o/r/issues":
            return self.send(200, json.dumps([{"number": 7, "state": "open", "title": "Bug X", "body": "issue body",
                                               "user": {"login": "u"}, "comments": 2, "html_url": "h",
                                               "created_at": "2026-09-01"}]), "application/json")
        m = re.fullmatch(r"/gh-raw/o/r/main/(.+)", path)
        if m:
            return self.send(200, "content of %s\n" % urllib.parse.unquote(m.group(1)), "text/plain; charset=utf-8")
        return self.send(404, "not found", "text/plain")


class DocsFetchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        cls.tmp = tempfile.mkdtemp(prefix="docs_fetch_test_")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_main(self, name, args, fetcher_class=df.Fetcher):
        STATE["hits"].clear()
        STATE["agents"].clear()
        STATE["peak"] = 0
        out = io.StringIO()
        t = time.monotonic()
        dest = os.path.join(self.tmp, name)
        with contextlib.redirect_stdout(out):
            rc = df.main(args + ["--connections", "8", "--backoff", "0.05", "--retries", "4", "--timeout", "10",
                                 "--out", dest], fetcher_class=fetcher_class)
        lines = out.getvalue().strip().splitlines()
        p = os.path.join(dest, "index.json")
        with open(p, encoding="utf-8") if os.path.exists(p) else contextlib.nullcontext(None) as f:
            idx = json.load(f) if f else []
        return rc, lines, {i["url"].replace(self.base, ""): i for i in idx}, time.monotonic() - t, dest

    # ── checks, reused by the negative controls ──
    def llms_run(self, fetcher_class=df.Fetcher):
        return self.run_main("a_%s" % fetcher_class.__name__, ["--url", self.base + "/a/"], fetcher_class)

    @staticmethod
    def retried_429(idx):
        lim = idx.get("/a/limit.md", {})
        return lim.get("status") == "ok" and lim.get("attempts") == 3 and STATE["hits"]["/a/limit.md"] == 3

    def test_retry_after_http_date(self):
        # the wait handed to time.sleep on a 503, without waiting for real
        cases = {"/retry/date": (25, 30), "/retry/past": (0, 0),
                 "/retry/far": (60, 60), "/retry/garbage": (0, 1), "/retry/absurd": (0, 1)}
        for path, (lo, hi) in cases.items():
            STATE["hits"].pop(path, None)
            waits = []
            with mock.patch.object(df.time, "sleep", side_effect=waits.append):
                r = df.Fetcher(retries=2, backoff=0.05).get(self.base + path)
            self.assertEqual(r.status, 200, path)
            self.assertEqual(len(waits), 1, path)
            self.assertTrue(lo <= waits[0] <= hi, (path, waits))

    def test_llms_txt_parallel_retry_and_output(self):
        rc, lines, idx, secs, dest = self.llms_run()
        pages = ["/a/p%d.md" % i for i in range(1, N + 1)]
        self.assertTrue(all(idx.get(p, {}).get("status") == "ok" for p in pages), sorted(idx))
        self.assertEqual(STATE["hits"]["/out/x.md"], 0)
        self.assertFalse(any("other.invalid" in u for u in idx))
        self.assertGreaterEqual(STATE["peak"], 4)
        self.assertLess(secs, N * DELAY * 0.6 + 1.0)
        self.assertTrue(self.retried_429(idx), idx.get("/a/limit.md"))
        broken, gone = idx["/a/broken.md"], idx["/a/gone.md"]
        self.assertEqual((broken["status"], broken["http"], STATE["hits"]["/a/broken.md"]), ("failed", 500, 5))
        self.assertEqual((gone["status"], STATE["hits"]["/a/gone.md"]), ("failed", 2))
        self.assertEqual(rc, 1)
        self.assertRegex(lines[-1], r"^\d+ pages, 2 failed \(.*broken\.md.*gone\.md.*\), [\d,]+ chars, [\d.]+ seconds$")
        with open(os.path.join(dest, idx["/a/p1.md"]["file"]), encoding="utf-8") as f:
            p1 = f.read()
        self.assertEqual((idx["/a/p1.md"]["title"], idx["/a/p1.md"]["date"]), ("Page 1", "2026-09-01"))
        self.assertNotIn("Documentation Index", p1)
        self.assertIn("body of page 1", p1)
        with open(os.path.join(dest, "all.md"), encoding="utf-8") as f:
            everything = f.read()
        self.assertTrue(all(("URL: %s%s" % (self.base, p)) in everything for p in pages))
        self.assertEqual(everything.count("\n# ["), N + 2)
        self.assertTrue(all({"url", "title", "chars", "date", "status"} <= set(i) for i in idx.values()))

    def test_user_agent_option_applies_to_every_request(self):
        rc, _, idx, _, _ = self.run_main("ua_custom", ["--url", self.base + "/d/", "--depth", "1",
                                                      "--user-agent", "acme-docs/1.0"])
        self.assertEqual(rc, 0)
        self.assertTrue(STATE["agents"])
        self.assertEqual(set(STATE["agents"]), {"acme-docs/1.0"})
        rc, _, idx, _, _ = self.run_main("ua_default", ["--url", self.base + "/d/", "--depth", "1"])
        self.assertEqual(rc, 0)
        self.assertTrue(STATE["agents"])
        self.assertEqual(set(STATE["agents"]), {df.UA})

    def test_meta_charset_when_header_has_none(self):
        b = df.Fetcher(connections=1, backoff=0.0, robots=False)
        for name in ("meta", "http-equiv"):
            r = b.get(self.base + "/c/" + name)
            self.assertIn("déjà vu", r.text(), name)
        r = b.get(self.base + "/c/unknown")          # unknown charset falls back to UTF-8
        self.assertIn("vu", r.text())
        r = b.get(self.base + "/c/header-wins")      # header charset wins over <meta>
        self.assertNotIn("déjà", r.text())

    def test_meta_title_with_apostrophe(self):
        metas = df._metas('<meta property="og:title" content="Don' + chr(39) + 't panic &amp; stay">')
        self.assertEqual(metas["og:title"], "Don't panic & stay")
        metas = df._metas("<meta content='Say \"hi\" &#39;now&#39;' property='og:title'>")
        self.assertEqual(metas["og:title"], 'Say "hi" ' + chr(39) + 'now' + chr(39))

    def test_latin1_labels_decode_as_windows_1252(self):
        body = b"\x93quoted\x94 \x96 d\xe9j\xe0"      # curly quotes, en dash, déjà
        want = "\u201cquoted\u201d \u2013 d\u00e9j\u00e0"
        for name in ("iso-8859-1", "ISO-8859-1", "latin1", "Latin1", "us-ascii", "US-ASCII"):
            r = df.Resp("http://x/", 200, {"content-type": "text/html; charset=" + name}, body)
            self.assertEqual(r.text(), want, name)                     # from the header
            page = b'<html><head><meta charset="' + name.encode() + b'"></head><p>' + body
            r = df.Resp("http://x/", 200, {"content-type": "text/html"}, page)
            self.assertIn(want, r.text(), name)                        # from the <meta> tag
        # iso-8859-15 is a different encoding and keeps its own mapping (\xa4 is the euro sign).
        r = df.Resp("http://x/", 200, {"content-type": "text/html; charset=iso-8859-15"}, b"5 \xa4")
        self.assertEqual(r.text(), "5 \u20ac")

    def test_meta_charset_that_cannot_be_right_keeps_utf8(self):
        page = '<html><head><meta charset="%s"></head><p>d\u00e9j\u00e0 vu</p></html>'
        for name, bom in (("utf-16", b""), ("UTF-16LE", b""), ("idna", b""), ("iso-8859-1", b"\xef\xbb\xbf")):
            r = df.Resp("http://x/", 200, {"content-type": "text/html"}, bom + (page % name).encode("utf-8"))
            self.assertIn("d\u00e9j\u00e0 vu", r.text(), name)

    def test_crawl_depth_robots_and_html_cleanup(self):
        rc, _, idx, _, dest = self.run_main("d2", ["--url", self.base + "/d/", "--depth", "2"])
        oks = sorted(u for u, i in idx.items() if i["status"] == "ok")
        self.assertEqual(oks, ["/d/", "/d/n1", "/d/n2"])
        self.assertEqual(STATE["hits"]["/d/n3"], 0)
        self.assertEqual(STATE["hits"]["/out/y"], 0)
        self.assertEqual(STATE["hits"]["/d/secret"], 0)
        self.assertEqual(idx["/d/secret"]["status"], "robots")
        self.assertEqual(rc, 0)
        with open(os.path.join(dest, idx["/d/"]["file"]), encoding="utf-8") as f:
            root = f.read()
        self.assertIn("root text", root)
        for junk in ("script_junk", "footer text"):
            self.assertNotIn(junk, root)
        self.assertIn("[image: flow diagram]", root)
        self.assertEqual(idx["/d/"]["title"], "Root D")
        self.assertIn("Author Jane Doe", root)
        self.assertIn("def f():\n    return 1", root)
        _, _, idx, _, _ = self.run_main("d0", ["--url", self.base + "/d/", "--depth", "0"])
        self.assertEqual(sorted(idx), ["/d/"])

    def test_sitemap_list_and_nothing_found(self):
        rc, _, idx, _, _ = self.run_main("s", ["--url", self.base + "/s/"])
        self.assertEqual(rc, 0)
        self.assertEqual((idx["/s/one"]["status"], idx["/s/two"]["status"]), ("ok", "ok"))
        self.assertEqual(idx["/s/one"]["date"], "2026-08-15")
        lst = os.path.join(self.tmp, "list.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("# test\n%s/m/page\n" % self.base)
        rc, _, idx, _, _ = self.run_main("m", ["--list", lst])
        self.assertEqual((rc, idx["/m/page"]["source"]), (0, "accept-md"))
        rc, _, _, _, _ = self.run_main("v", ["--url", self.base + "/empty/"])
        self.assertEqual(rc, 2)

    def test_list_reports_skipped_lines(self):
        lst = os.path.join(self.tmp, "mixed_input.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("# comment\n\nnot a URL\n  # another comment\nftp://example.com/docs\n  %s/m/page  \n" % self.base)
        rc, lines, idx, _, _ = self.run_main("mixed_input", ["--list", lst])
        self.assertEqual(rc, 0)
        self.assertEqual([x.strip() for x in lines if x.strip().startswith("skipped:")],
                         ["skipped: not a URL", "skipped: ftp://example.com/docs"])
        self.assertEqual(list(idx), ["/m/page"])
        self.assertRegex(lines[-1], r"^1 pages, 0 failed, [\d,]+ chars, [\d.]+ seconds$")

    def test_list_all_skipped_still_exits_two(self):
        lst = os.path.join(self.tmp, "all_skipped.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("\n# comment\nnot a URL\nftp://example.com/docs\n   \n")
        rc, lines, idx, _, _ = self.run_main("all_skipped", ["--list", lst])
        self.assertEqual(rc, 2)
        self.assertEqual([x.strip() for x in lines[:-1]], ["skipped: not a URL", "skipped: ftp://example.com/docs"])
        self.assertRegex(lines[-1], r"^0 pages, 0 failed, 0 chars, [\d.]+ seconds$")
        self.assertEqual(idx, {})

    def test_list_all_valid_output_is_unchanged(self):
        lst = os.path.join(self.tmp, "all_valid.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("%s/m/page\n" % self.base)
        rc, lines, idx, _, _ = self.run_main("all_valid", ["--list", lst])
        self.assertEqual(rc, 0)
        self.assertEqual(list(idx), ["/m/page"])
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[:2], ["docs_fetch - %s" % lst, "  discovery: list: 1 URLs, depth 0"])
        self.assertTrue(lines[2].startswith("  output: "))
        self.assertRegex(lines[-1], r"^1 pages, 0 failed, [\d,]+ chars, [\d.]+ seconds$")

    def test_javascript_shell_is_failed(self):
        for page in ("shell", "body"):
            with self.subTest(page=page):
                path = "/js/" + page
                rc, lines, idx, _, dest = self.run_main("js_" + page, ["--url", self.base + path, "--depth", "0"])
                self.assertEqual(rc, 2, lines)
                item = idx[path]
                self.assertEqual((item["status"], item["error"], item["chars"], item["http"]),
                                 ("failed", "needs JavaScript", 0, 200))
                self.assertNotIn("file", item)
                self.assertEqual(os.listdir(os.path.join(dest, "pages")), [])
                self.assertIn("0 pages, 1 failed", lines[-1])
                self.assertIn("needs JavaScript", lines[-1])
                self.assertEqual(STATE["hits"]["/js/app.js"], 0)

    def test_failed_javascript_shell_keeps_crawl_links(self):
        rc, lines, idx, _, dest = self.run_main("js_mixed", ["--url", self.base + "/js/shell", "--depth", "1"])
        self.assertEqual(rc, 1, lines)
        self.assertEqual(idx["/js/shell"]["status"], "failed")
        self.assertNotIn("file", idx["/js/shell"])
        short = idx["/js/short"]
        self.assertEqual(short["status"], "ok")
        with open(os.path.join(dest, short["file"]), encoding="utf-8") as f:
            self.assertEqual(f.read(), "Try it.\n")
        with open(os.path.join(dest, "all.md"), encoding="utf-8") as f:
            self.assertIn("Try it.", f.read())
        self.assertIn("1 pages, 1 failed", lines[-1])
        self.assertEqual(STATE["hits"]["/js/app.js"], 0)

    def test_javascript_detection_does_not_reject_real_content_or_fake_scripts(self):
        pages = ("short", "empty", "comment", "inline", "data-src", "empty-src", "malformed", "markdown.md")
        lst = os.path.join(self.tmp, "js_valid.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("\n".join(self.base + "/js/" + page for page in pages))
        rc, lines, idx, _, _ = self.run_main("js_valid", ["--list", lst])
        self.assertEqual(rc, 0, lines)
        self.assertEqual(set(idx), {"/js/" + page for page in pages})
        self.assertTrue(all(item["status"] == "ok" for item in idx.values()), idx)
        rc, lines, idx, _, _ = self.run_main("js_markdown", ["--url", self.base + "/js/suffix", "--depth", "0"])
        self.assertEqual((rc, idx["/js/suffix"]["source"]), (0, "md-suffix"), lines)
        self.assertEqual(STATE["hits"]["/js/app.js"], 0)

    def test_sitemap_with_only_the_start_page_falls_back_to_links(self):
        """Read the Docs sitemaps list just /en/latest/: that is not an index, follow the links."""
        rc, lines, idx, _, _ = self.run_main("r", ["--url", self.base + "/r/"])
        oks = sorted(u for u, i in idx.items() if i["status"] == "ok")
        self.assertEqual((rc, oks), (0, ["/r/", "/r/api", "/r/install"]))
        self.assertTrue(any("only the start page" in x for x in lines), lines)

    def test_unquoted_hrefs_are_followed(self):
        """Minified HTML5 drops the quotes (`<a href=/python/docs/x>`); the crawl used to stop at page 1."""
        self.assertEqual(df._html_links('<a class=x href=/a>1</a> <a href="b">2</a> <a href=\'c\'>3</a> '
                                        '<a href=#top>4</a> <a\nhref = d?q=1>5</a>', "http://h/s/"),
                         ["http://h/a", "http://h/s/b", "http://h/s/c", "http://h/s/d?q=1"])
        rc, _, idx, _, _ = self.run_main("u", ["--url", self.base + "/u/", "--depth", "1"])
        oks = sorted(u for u, i in idx.items() if i["status"] == "ok")
        self.assertEqual((rc, oks), (0, ["/u/", "/u/one", "/u/two"]))

    def test_html_base_href_resolves_crawl_and_markdown_links(self):
        page = "http://h/dir/page"
        cases = [
            ("relative and attributes",
             '<html><head><base class="docs" href="../docs/"></head><body><a href="one">one</a></body></html>',
             "http://h/docs/one"),
            ("absolute and unquoted",
             '<html><head><base data-x="y" href=https://cdn.example/docs/></head><body><a href=one>one</a></body></html>',
             "https://cdn.example/docs/one"),
            ("first base with href",
             '<html><head><base><base href="/first/"><base href="/second/"></head>'
             '<body><a href="one">one</a></body></html>',
             "http://h/first/one"),
            ("commented base",
             '<html><head><!-- <base href="/old/"> --></head><body><a href="one">one</a></body></html>',
             "http://h/dir/one"),
            ("script base",
             '<html><head><script>var x = "<base href=/old/>";</script></head><body><a href="one">one</a></body></html>',
             "http://h/dir/one"),
            ("custom element",
             '<html><head><base-nav href="/old/"></base-nav></head><body><a href="one">one</a></body></html>',
             "http://h/dir/one"),
            ("no base", '<html><head></head><body><a href="one">one</a></body></html>',
             "http://h/dir/one"),
        ]
        for name, raw, want in cases:
            with self.subTest(name=name):
                res = df._from_html(page, df.Resp(page, 200, {"content-type": "text/html"}, raw.encode()), "html")
                self.assertEqual(res["links"], [want])
                self.assertIn("<%s>" % want, res["text"])

    def test_html_base_href_crawl_keeps_url_scope(self):
        rc, _, idx, _, dest = self.run_main("base", ["--url", self.base + "/b/", "--depth", "1"])
        self.assertEqual(rc, 0)
        oks = sorted(u for u, i in idx.items() if i["status"] == "ok")
        self.assertEqual(oks, ["/b/", "/b/nested/child"])
        self.assertEqual(STATE["hits"]["/b/child"], 0)
        with open(os.path.join(dest, idx["/b/"]["file"]), encoding="utf-8") as f:
            root = f.read()
        self.assertIn("<%s/b/nested/child>" % self.base, root)
        self.assertNotIn("<%s/b/child>" % self.base, root)

        rc, _, idx, _, dest = self.run_main("base_scope", ["--url", self.base + "/b/scope/", "--depth", "1"])
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(idx), ["/b/scope/"])
        self.assertEqual(STATE["hits"]["/outside/child"], 0)
        self.assertEqual(STATE["hits"]["/b/scope/child"], 0)
        with open(os.path.join(dest, idx["/b/scope/"]["file"]), encoding="utf-8") as f:
            root = f.read()
        self.assertIn("<%s/outside/child>" % self.base, root)

    def test_sitemap_in_a_parent_directory(self):
        """A site served under a base path keeps its sitemap at <base>/sitemap.xml."""
        rc, lines, idx, _, _ = self.run_main("k", ["--url", self.base + "/k/docs/a"])
        oks = sorted(u for u, i in idx.items() if i["status"] == "ok")
        self.assertEqual((rc, oks), (0, ["/k/docs/a", "/k/docs/b"]))
        self.assertEqual(STATE["hits"]["/k/blog/x"], 0)
        self.assertTrue(any(x.strip().startswith("discovery: sitemap") for x in lines), lines)

    def test_llms_txt_supplements_from_sitemap(self):
        """Pages only in sitemap.xml are reported and downloaded once, within scope and --max-pages."""
        rc, lines, idx, _, _ = self.run_main("ls", ["--url", self.base + "/ls/"])
        self.assertEqual(rc, 0)
        self.assertEqual(list(idx), ["/ls/", "/ls/one", "/ls/guide/", "/ls/extra/"])
        self.assertTrue(all(i["status"] == "ok" for i in idx.values()))
        self.assertEqual((idx["/ls/extra/"]["date"], idx["/ls/extra/"].get("date_from")),
                         ("2026-12-30", "sitemap"))
        self.assertEqual([x for x in lines if "sitemap adds" in x],
                         ["  discovery: sitemap adds 1 pages not in llms.txt"])
        self.assertRegex(lines[-1], r"^4 pages, 0 failed")
        self.assertEqual(STATE["hits"]["/ls/guide/index.md"], 0)
        self.assertEqual(STATE["hits"]["/outside/ignored"], 0)
        self.assertEqual(STATE["hits"]["/ls/logo.png"], 0)

        # --max-pages caps the combined list: llms.txt pages come first, extras after them.
        rc, lines, idx, _, _ = self.run_main("ls_cap", ["--url", self.base + "/ls/", "--max-pages", "3"])
        self.assertEqual((rc, list(idx)), (0, ["/ls/", "/ls/one", "/ls/guide/"]))
        self.assertEqual(STATE["hits"]["/ls/extra/"], 0)
        self.assertTrue(any(x.strip() == "discovery: --max-pages 3: 1 of 4 pages left out" for x in lines), lines)

    def test_llms_txt_equal_to_sitemap_prints_nothing_extra(self):
        """When llms.txt and the sitemap cover the same pages (even /b/ vs /b/index.md), no extra line."""
        rc, lines, idx, _, _ = self.run_main("le", ["--url", self.base + "/le/"])
        self.assertEqual((rc, list(idx)), (0, ["/le/", "/le/a", "/le/b/"]))
        self.assertEqual([x for x in lines if x.startswith("  discovery: ")],
                         ["  discovery: /le/llms.txt (2 URLs, 2 under prefix /le/)"])

    def test_negative_control_without_sitemap_supplement(self):
        real_extra = df._sitemap_extra
        df._sitemap_extra = lambda pairs, inside, scope: []
        try:
            rc, lines, idx, _, _ = self.run_main("ls_nc", ["--url", self.base + "/ls/"])
        finally:
            df._sitemap_extra = real_extra
        self.assertEqual(rc, 0)
        self.assertNotIn("/ls/extra/", idx)
        self.assertFalse(any("sitemap adds" in x for x in lines))
        self.assertRegex(lines[-1], r"^3 pages, 0 failed")

    def test_repo_mode(self):
        api0, raw0 = df.GITHUB_API, df.GITHUB_RAW
        df.GITHUB_API, df.GITHUB_RAW = self.base + "/gh-api", self.base + "/gh-raw"
        try:
            rc, _, idx, _, _ = self.run_main("r", ["--repo", "o/r"])
        finally:
            df.GITHUB_API, df.GITHUB_RAW = api0, raw0
        files = sorted(i["title"] for i in idx.values() if i.get("source") == "raw")
        self.assertEqual(rc, 0)
        self.assertEqual(files, ["LICENSE", "README.md", "docs/guide.md", "docs/sub/advanced.mdx"])
        for prefix in ("commits", "issues", "tree"):
            self.assertTrue(any(i["title"].startswith(prefix) for i in idx.values()), prefix)

    def test_usage_errors(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(df.main([]), 3)
            self.assertEqual(df.main(["--repo", "not-a-repo"]), 3)
            self.assertEqual(df.main(["--url", "x", "--prefix", "C:/work/docs/"]), 3)
            self.assertEqual(df.main(["--url", "x", "--max-pages", "0"]), 3)

    # ── a broken link never takes the run down ──
    BROKEN = "see http://[::1]:8080/a and [x](http://[oops) and http://h/b"

    def test_broken_ipv6_href_is_skipped(self):
        self.assertEqual(df._md_links(self.BROKEN, "http://h/"), ["http://[::1]:8080/a", "http://h/b"])
        p = df._Text("http://h/")
        p.feed('<a href="http://[oops">x</a> <a href="/ok">y</a>')
        self.assertIn("<http://h/ok>", "".join(p.out))

    def test_md_links_keep_one_level_of_balanced_parentheses(self):
        self.assertEqual(df._md_links("See [Foo](/Foo_(bar).txt) for more.", "http://h/"),
                         ["http://h/Foo_(bar).txt"])
        self.assertEqual(df._md_links("[Foo](https://example.com/Foo_(bar).txt)", "http://h/"),
                         ["https://example.com/Foo_(bar).txt"])
        self.assertEqual(df._md_links("See [End](/Foo_(bar)) now.", "http://h/"),
                         ["http://h/Foo_(bar)"])

    def test_md_links_keep_title_angle_bracket_and_outer_parentheses(self):
        self.assertEqual(df._md_links('[a](/b.txt "title")', "http://h/"), ["http://h/b.txt"])
        self.assertEqual(df._md_links("[a](</b.txt>)", "http://h/"), ["http://h/b.txt"])
        self.assertEqual(df._md_links("(see [a](/b.txt))", "http://h/"), ["http://h/b.txt"])
        self.assertEqual(df._md_links("[a](/b.txt)", "http://h/"), ["http://h/b.txt"])

    def test_skills_copy_matches_docs_fetch(self):
        skill = ROOT / "skills" / "fetch-docs" / "scripts" / "docs_fetch.py"
        self.assertEqual(skill.read_text(encoding="utf-8"), (ROOT / "docs_fetch.py").read_text(encoding="utf-8"))

    def test_page_exception_becomes_a_failed_page(self):
        class Boom(df.Fetcher):
            def page(self, url):
                raise ValueError("Invalid IPv6 URL")
        res = Boom.__new__(Boom).safe_page("http://h/x")
        self.assertEqual((res["status"], res["links"]), ("failed", []))
        self.assertIn("ValueError", res["error"])

    def test_negative_control_unguarded_join_raises(self):
        """Proves the check can fail: with the plain urljoin the same input raises."""
        guarded = df._join
        df._join = urllib.parse.urljoin
        try:
            with self.assertRaises(ValueError):
                df._md_links(self.BROKEN, "http://h/")
        finally:
            df._join = guarded

    def browser_only(self, name, fetcher_class=df.Fetcher):
        lst = os.path.join(self.tmp, name + ".txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("%s/t/four\n%s/t/five\n%s/t/none\n" % (self.base, self.base, self.base))
        _, _, idx, _, _ = self.run_main(name, ["--list", lst], fetcher_class)
        return {p: (i["status"], i.get("http")) for p, i in idx.items()}

    def test_page_refused_as_markdown_is_asked_again_as_a_browser(self):
        self.assertEqual(self.browser_only("t1"), {"/t/four": ("ok", 200), "/t/five": ("ok", 200),
                                                   "/t/none": ("failed", 404)})

    def test_section_llms_txt_refused_as_markdown_is_still_found(self):
        rc, _, idx, _, _ = self.run_main("t2", ["--url", self.base + "/t/sec/", "--prefix", "/t/sec/"])
        self.assertEqual((rc, sorted(idx)), (0, ["/t/sec/", "/t/sec/one"]))

    def test_second_try_stops_after_three_misses(self):
        b = df.Fetcher(connections=1, backoff=0.0)
        STATE["hits"].clear()
        for i in range(6):
            self.assertEqual(b.page("%s/t/gone%d" % (self.base, i))["status"], "failed")
        self.assertEqual([STATE["hits"]["/t/gone%d" % i] for i in range(6)], [2, 2, 2, 1, 1, 1])

    # ── negative controls: break one behavior, the same check must catch it ──
    def test_negative_control_no_second_try(self):
        class MarkdownOnly(df.Fetcher):
            def get_md_first(self, url, accept, retries=None):
                return self.get(url, accept=accept, retries=retries)
        self.assertEqual(self.browser_only("t3", MarkdownOnly)["/t/four"], ("failed", 404))

    def test_negative_control_no_retry(self):
        class NoRetry(df.Fetcher):
            def should_retry(self, status):
                return False
        _, _, idx, _, _ = self.llms_run(NoRetry)
        self.assertFalse(self.retried_429(idx))

    def test_negative_control_sequential(self):
        class Sequential(df.Fetcher):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.connections = 1
        self.llms_run(Sequential)
        self.assertLess(STATE["peak"], 4)

    def test_negative_control_no_robots(self):
        class NoRobots(df.Fetcher):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.robots_on = False
        self.run_main("d2nr", ["--url", self.base + "/d/", "--depth", "2"], NoRobots)
        self.assertGreater(STATE["hits"]["/d/secret"], 0)

    def test_split_tokens_while_fetching(self):
        rc, lines, idx, _, dest = self.run_main("split", ["--url", self.base + "/a/", "--split-tokens", "500"])
        self.assertEqual(rc, 1)
        parts = sorted(os.listdir(os.path.join(dest, "parts")))
        self.assertIn("contents.md", parts)
        files = [p for p in parts if p.startswith("all-")]
        self.assertGreater(len(files), 1)
        self.assertTrue(any(re.match(r"^  split: \d+ parts of at most 500 tokens", x) for x in lines), lines)
        self.assertRegex(lines[-1], r"^\d+ pages, 2 failed")

    def test_max_pages_caps_indexed_llms_and_sitemap(self):
        rc, lines, idx, _, _ = self.run_main("max_llms", ["--url", self.base + "/a/", "--max-pages", "5"])
        self.assertEqual(rc, 0)
        self.assertEqual(list(idx), ["/a/", "/a/p1.md", "/a/p2.md", "/a/p3.md", "/a/p4.md"])
        self.assertEqual(STATE["hits"]["/a/p5.md"], 0)
        self.assertEqual(STATE["hits"]["/a/limit.md"], 0)
        self.assertTrue(any(x.strip() == "discovery: --max-pages 5: 11 of 16 pages left out" for x in lines), lines)
        self.assertRegex(lines[-1], r"^5 pages, 0 failed")

        # When --url is itself inside the index, keep it once and keep the rest in index order.
        rc, lines, idx, _, _ = self.run_main("max_in", ["--url", self.base + "/a/p3.md", "--max-pages", "4"])
        self.assertEqual(rc, 0)
        self.assertEqual(list(idx), ["/a/p3.md", "/a/p1.md", "/a/p2.md", "/a/p4.md"])
        self.assertTrue(any(x.strip() == "discovery: --max-pages 4: 11 of 15 pages left out" for x in lines), lines)

        # Sitemaps also respect --max-pages when smaller, and are untouched when the limit is larger.
        rc, lines, idx, _, _ = self.run_main("max_sm", ["--url", self.base + "/s/", "--max-pages", "2"])
        self.assertEqual((rc, list(idx)), (0, ["/s/", "/s/one"]))
        self.assertEqual(STATE["hits"]["/s/two"], 0)
        self.assertTrue(any(x.strip() == "discovery: --max-pages 2: 1 of 3 pages left out" for x in lines), lines)

        rc, lines, idx, _, _ = self.run_main("max_big", ["--url", self.base + "/s/", "--max-pages", "10"])
        self.assertEqual((rc, sorted(idx)), (0, ["/s/", "/s/one", "/s/two"]))
        self.assertFalse(any("left out" in x for x in lines), lines)

    def test_negative_control_uncapped_index_ignores_max_pages(self):
        real_cap = df._cap_seeds
        df._cap_seeds = lambda u, urls, max_pages, log: [u] + urls
        try:
            _, _, idx, _, _ = self.run_main("max_nc", ["--url", self.base + "/a/", "--max-pages", "5"])
        finally:
            df._cap_seeds = real_cap
        self.assertGreater(len(idx), 5)


def _fake_all(pages):
    head = "<!-- docs_fetch test -->\n"
    body = "".join("\n\n# [%d/%d] Page %d\n> URL: https://x.test/p%d - date: - - %d chars\n\n%s"
                   % (i, len(pages), i, i, len(t), t) for i, t in enumerate(pages, 1))
    return head + body


class SitemapTest(unittest.TestCase):
    """Sitemap values may be plain XML text or CDATA, with formatting whitespace."""

    def parse(self, documents):
        class FakeFetcher:
            def pool_map(self, fn, items):
                return [fn(u) for u in items]

            def get(self, url, **kwargs):
                body = documents.get(url)
                return df.Resp(url, 200 if body is not None else 404, {"content-type": "application/xml"},
                               body.encode("utf-8") if body is not None else b"")

        return df._sitemap_urls(FakeFetcher(), [next(iter(documents))])

    def test_urlset_cdata_whitespace_and_entities(self):
        documents = {"http://x/sitemap.xml": """<urlset>
            <url>
              <loc>
                <![CDATA[https://example.com/docs/a.html?x=1&y=2]]>
              </loc>
              <lastmod><![CDATA[2026-01-02]]></lastmod>
            </url>
            <url>
              <loc> https://example.com/docs/b.html?x=1&amp;y=2 </loc>
              <lastmod>
                2026-02-03
              </lastmod>
            </url>
            <url>
              <loc><![CDATA[https://example.com/docs/c.html?x=1&amp;y=2]]></loc>
              <lastmod>2026-03-04</lastmod>
            </url>
        </urlset>"""}
        self.assertEqual(self.parse(documents), [
            ("https://example.com/docs/a.html?x=1&y=2", "2026-01-02"),
            ("https://example.com/docs/b.html?x=1&y=2", "2026-02-03"),
            ("https://example.com/docs/c.html?x=1&amp;y=2", "2026-03-04"),
        ])

    def test_sitemap_index_cdata_whitespace_and_entities(self):
        documents = {
            "http://x/sitemap.xml": """<sitemapindex>
              <sitemap><loc>
                <![CDATA[http://x/child-a.xml]]>
              </loc></sitemap>
              <sitemap><loc> http://x/child-b.xml?x=1&amp;y=2 </loc></sitemap>
            </sitemapindex>""",
            "http://x/child-a.xml": ("<urlset><url><loc><![CDATA[https://example.com/docs/a.html]]></loc>"
                                     "<lastmod><![CDATA[2026-05-06]]></lastmod></url></urlset>"),
            "http://x/child-b.xml?x=1&y=2": ("<urlset><url><loc> https://example.com/docs/b.html </loc>"
                                               "<lastmod>2026-06-07</lastmod></url></urlset>"),
        }
        self.assertEqual(self.parse(documents), [
            ("https://example.com/docs/a.html", "2026-05-06"),
            ("https://example.com/docs/b.html", "2026-06-07"),
        ])

    def test_plain_sitemap_preserves_urls_and_order(self):
        documents = {"http://x/sitemap.xml": (
            "<urlset><url><loc>https://example.com/docs/b.html</loc></url>"
            "<url><loc>https://example.com/docs/a.html?x=1&amp;y=2</loc>"
            "<lastmod>2026-04-05</lastmod></url>"
            "<url><loc>https://example.com/docs/c.html</loc></url></urlset>")}
        self.assertEqual(self.parse(documents), [
            ("https://example.com/docs/b.html", ""),
            ("https://example.com/docs/a.html?x=1&y=2", "2026-04-05"),
            ("https://example.com/docs/c.html", ""),
        ])

    def test_broken_sitemaps_are_read_in_linear_time(self):
        """Each of these took many seconds when every unclosed tag was searched to the end of the file."""
        good = "<url><loc>https://example.com/docs/a.html</loc></url>"
        page = [("https://example.com/docs/a.html", "")]
        for name, body, expected in (
                ("url never closed", good + "<url>" * 40000, page),
                ("loc never closed", good + "<url>" + "<loc>" * 40000 + "</url>", page),
                ("tag without its end", good + "<url>" + "<loc " * 40000 + "</url>", page),
                ("index", "<sitemapindex>" + "<loc>" * 40000, [])):
            with self.subTest(name):
                t0 = time.perf_counter()
                self.assertEqual(self.parse({"http://x/sitemap.xml": body}), expected)
                self.assertLess(time.perf_counter() - t0, 3)

    def test_tags_that_only_start_alike_are_not_mixed_up(self):
        documents = {"http://x/sitemap.xml": (
            '<urlset><url id="1"><loc/><image:loc>https://example.com/i.png</image:loc><location>no</location>'
            "<loc >https://example.com/docs/a.html</loc ></url></urlset>")}
        self.assertEqual(self.parse(documents), [("https://example.com/docs/a.html", "")])

    def test_negative_control_without_plain_entity_decoding(self):
        documents = {"http://x/sitemap.xml": (
            "<urlset><url><loc>https://example.com/docs/a.html?x=1&amp;y=2</loc></url></urlset>")}
        real_unescape = df.htmllib.unescape
        df.htmllib.unescape = lambda value: value
        try:
            got = self.parse(documents)
        finally:
            df.htmllib.unescape = real_unescape
        self.assertEqual(got, [("https://example.com/docs/a.html?x=1&amp;y=2", "")])


class ChromeTest(unittest.TestCase):
    """ARIA landmarks and heading anchors are page chrome; the text around them stays."""
    HTML = (b'<html><body><div class="related" role="navigation"><ul><li>index</li></ul></div>'
            b'<div role="main"><h1>Title<a class="headerlink" href="#t">&para;</a></h1>'
            b'<p>Body text.</p></div>'
            b'<div class="sphinxsidebar" role="navigation"><div><div>Quick search</div></div></div>'
            b'<p>After sidebar.</p><div class="footer" role="contentinfo">Copyright line</div></body></html>')

    def convert(self, body):
        return df._from_html("http://h/x", df.Resp("http://h/x", 200, {}, body), "html")

    def test_chrome_is_dropped_and_content_stays(self):
        res = self.convert(self.HTML)
        self.assertEqual(res["title"], "Title")
        for kept in ("# Title", "Body text.", "After sidebar."):
            self.assertIn(kept, res["text"])
        for gone in ("index", "Quick search", "Copyright line", "\u00b6"):
            self.assertNotIn(gone, res["text"])

    def test_unclosed_chrome_element_does_not_eat_the_page(self):
        res = self.convert(b'<body><div role="navigation"><a href="/a">menu</a><p>Real content.</p></body>')
        self.assertIn("Real content.", res["text"])

    def test_negative_control_without_the_filter(self):
        roles, names = df._Text.CHROME_ROLES, df._Text.CHROME_CLASSES
        df._Text.CHROME_ROLES, df._Text.CHROME_CLASSES = set(), set()
        try:
            self.assertIn("Quick search", self.convert(self.HTML)["text"])
        finally:
            df._Text.CHROME_ROLES, df._Text.CHROME_CLASSES = roles, names


class ListTest(unittest.TestCase):
    """Sphinx, Antora and Hugo write <li><p>text</p></li>: the marker and its text share one line."""

    def text(self, body):
        return df._from_html("http://h/x", df.Resp("http://h/x", 200, {}, body), "html")["text"]

    def test_marker_and_text_share_the_line(self):
        t = self.text(b"<body><ul>\n<li>\n<p>One <b>bold</b>.</p>\n<p>More.</p></li><li><div><p>Two</p></div></li>"
                      b"<li>Three</li></ul></body>")
        self.assertEqual([x for x in t.split("\n") if x], ["- One bold .", "More.", "- Two", "- Three"])

    def test_nested_list_and_heading_leave_no_lone_marker(self):
        t = self.text(b"<body><ul><li><ul><li><p>Inner</p></li></ul></li><li><h2>Head</h2><p>Body</p></li>"
                      b"<li></li></ul><p>After</p></body>")
        self.assertEqual([x for x in t.split("\n") if x], ["- Inner", "## Head", "Body", "After"])

    def test_ordered_and_unordered_list_markers(self):
        t = self.text(b"<body><ol><li>Install</li><li><p>Log in</p></li></ol>"
                      b"<ul><li>Other</li></ul><ol><li>Restart</li></ol></body>")
        self.assertEqual([x for x in t.split("\n") if x], ["1. Install", "2. Log in", "- Other", "1. Restart"])

    def test_ordered_list_start(self):
        for attr, first in ((b' start="4"', 4), (b' start="0"', 0), (b' start="-2"', -2),
                            (b' start="bogus"', 1), (b' start="1_0"', 1), (b' start', 1)):
            with self.subTest(attr=attr):
                t = self.text(b"<body><ol" + attr + b"><li>First</li><li>Second</li></ol></body>")
                self.assertEqual([x for x in t.split("\n") if x],
                                 ["%d. First" % first, "%d. Second" % (first + 1)])

    def test_nested_ordered_and_unordered_lists_keep_their_counts(self):
        t = self.text(b'<body><ol start="4"><li>Outer<ul><li>Bullet</li></ul>'
                      b'<ol start="8"><li><p>Nested</p></li><li>Again</li></ol></li>'
                      b'<li>Next outer</li></ol><ul><li>After</li></ul></body>')
        self.assertEqual([x for x in t.split("\n") if x],
                         ["4. Outer", "- Bullet", "8. Nested", "9. Again", "5. Next outer", "- After"])

    def test_pre_preserves_inner_fences_and_spaces(self):
        for marker in ("```", "````"):
            sample = f"  {marker}python\n    print(1)  \n\n\n  {marker}"
            html = f"<body><pre>{sample}</pre><p>After   sample</p></body>"
            text = self.text(html.encode())
            outer = marker + "`"
            self.assertEqual(text.strip(), f"{outer}\n{sample}\n{outer}\n\nAfter sample")

    def test_code_link_and_image_items_keep_their_content(self):
        t = self.text(b'<body><ul><li><p><a href="/a">Link</a></p></li><li><p><img alt="Pic" src="p.png"></p></li>'
                      b"<li><pre>-\n  x = 1</pre></li></ul><p>After</p></body>")
        for kept in ("- Link <http://h/a>", "- [image: Pic]", "```\n-\n  x = 1\n```", "\nAfter"):
            self.assertIn(kept, t)


class TableTest(unittest.TestCase):
    """Data tables come out as Markdown tables: one line per row, whatever the cells hold."""

    def lines(self, body):
        t = df._from_html("http://h/x", df.Resp("http://h/x", 200, {}, body), "html")["text"]
        return [x for x in t.split("\n") if x]

    def test_cells_with_paragraphs_stay_on_their_row(self):
        got = self.lines(b"<body><table><caption>Options</caption><thead><tr><th>Name</th><th><p>Meaning</p></th>"
                         b"</tr></thead>\n<tbody><tr><td><p>-a</p></td><td><p>All</p><p>files</p></td></tr>"
                         b"<tr><td>x|y</td><td></td></tr></tbody></table><p>After</p></body>")
        self.assertEqual(got, ["Options", "| Name | Meaning |", "| --- | --- |", "| -a | All files |",
                               "| x\\|y | |", "After"])

    def test_spans_keep_the_columns(self):
        got = self.lines(b"<body><table><tr><th colspan=2>A</th><th>C</th><tr><td rowspan=2>r<td>b1<td>c1"
                         b"<tr><td>b2<td>c2</table></body>")
        self.assertEqual(got, ["| A | | C |", "| --- | --- | --- |", "| r | b1 | c1 |", "| | b2 | c2 |"])

    def test_layout_and_code_tables_are_left_alone(self):
        for body in (b"<body><table><tr><td><p>only column</p></td></tr></table></body>",
                     b"<body><table><tr><td>1</td><td><pre>a\n  b</pre></td></tr></table></body>"):
            got = self.lines(body)
            self.assertNotIn("---", "".join(got))
        self.assertIn("  b", got)


class GitBashPrefix(unittest.TestCase):
    """Git Bash rewrites `--prefix /uv/` before Python sees it; the first README example must still work."""

    CONVERTED = "C:/Program Files/Git/uv/"

    def prefix_used(self, prefix):
        seen = []

        def discover(b, seed, used, log):
            seen.append(used)
            raise KeyboardInterrupt  # stop before any request
        out = io.StringIO()
        with mock.patch.object(df, "discover", discover), contextlib.redirect_stdout(out):
            try:
                rc = df.main(["--url", "http://127.0.0.1:9/uv/start/", "--prefix", prefix])
            except KeyboardInterrupt:
                rc = None
        return rc, seen, out.getvalue()

    def test_converted_prefix_is_turned_back(self):
        answer = mock.Mock(returncode=0, stdout=b"/uv/\n")
        with mock.patch.object(df.subprocess, "run", return_value=answer) as run:
            self.assertEqual(self.prefix_used(self.CONVERTED)[1], ["/uv/"])
        self.assertEqual(run.call_args[0][0], ["cygpath", "-u", self.CONVERTED])

    def test_without_cygpath_it_is_still_an_error(self):
        with mock.patch.object(df.subprocess, "run", side_effect=FileNotFoundError):
            rc, seen, out = self.prefix_used(self.CONVERTED)
        self.assertEqual((rc, seen), (3, []))
        self.assertIn("MSYS_NO_PATHCONV=1", out)

    def test_a_real_windows_folder_is_still_an_error(self):
        answer = mock.Mock(returncode=0, stdout=b"/c/work/docs/\n")
        with mock.patch.object(df.subprocess, "run", return_value=answer):
            self.assertEqual(self.prefix_used("C:/work/docs/")[:2], (3, []))

    @unittest.skipUnless(os.name == "nt" and shutil.which("cygpath"), "needs Git Bash")
    def test_real_cygpath(self):
        root = df.subprocess.run(["cygpath", "-m", "/"], stdout=df.subprocess.PIPE).stdout.decode().strip()
        self.assertEqual(df._undo_git_bash(root.rstrip("/") + "/uv/"), "/uv/")


class SplitTest(unittest.TestCase):
    """--split-tokens: every part fits the limit, pages stay whole when they can, nothing is lost."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="docs_fetch_split_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def split(self, text, tokens):
        with open(os.path.join(self.tmp, "all.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = df.main(["--split-only", self.tmp, "--split-tokens", str(tokens)])
        folder = os.path.join(self.tmp, "parts")
        files = sorted(p for p in os.listdir(folder) if p.startswith("all-")) if os.path.isdir(folder) else []
        texts = []
        for p in files:
            with open(os.path.join(folder, p), encoding="utf-8") as f:
                texts.append(f.read())
        return rc, out.getvalue(), files, texts

    def test_parts_fit_and_keep_every_page(self):
        pages = ["".join("line %d of page %d\n" % (j, i) for j in range(40)) for i in range(30)]
        rc, out, files, texts = self.split(_fake_all(pages), 2000)
        self.assertEqual(rc, 0, out)
        self.assertGreater(len(files), 2)
        self.assertTrue(all(len(t) <= 2000 * df.CHARS_PER_TOKEN for t in texts), [len(t) for t in texts])
        joined = "".join(texts)
        for i in range(30):
            self.assertEqual(joined.count("line 39 of page %d\n" % i), 1, i)
        # a page that fits is never cut between two parts; one HTML comment per part header
        for t in texts:
            self.assertEqual(t.split("\n", 1)[0].count("<!--"), 1, t[:200])
            self.assertEqual(t.count("\n# ["), t.count("line 39 of page"))
        with open(os.path.join(self.tmp, "parts", "contents.md"), encoding="utf-8") as f:
            contents = f.read()
        self.assertIn("all-001.md", contents)
        self.assertIn("Page 30", contents)

    def test_a_page_larger_than_the_limit_is_cut_at_lines(self):
        big = "".join("big line %05d\n" % j for j in range(3000))
        rc, out, files, texts = self.split(_fake_all(["small\n", big, "tail\n"]), 1000)
        self.assertEqual(rc, 0, out)
        self.assertTrue(all(len(t) <= 1000 * df.CHARS_PER_TOKEN for t in texts))
        joined = "".join(texts)
        self.assertTrue(all(joined.count("big line %05d\n" % j) == 1 for j in range(3000)))
        self.assertIn("(continued)", joined)

    def test_stale_parts_are_removed(self):
        pages = ["".join("l%d p%d\n" % (j, i) for j in range(50)) for i in range(20)]
        self.split(_fake_all(pages), 300)
        rc, out, files, _ = self.split(_fake_all(pages), 5000)
        self.assertEqual(len(files), 1, files)

    def test_usage_errors(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(df.main(["--split-only", self.tmp, "--split-tokens", "100"]), 3)  # no all.md
            self.assertEqual(df.main(["--split-only", self.tmp]), 3)                          # no limit
            self.assertEqual(df.main(["--url", "https://x.test/", "--split-tokens", "10"]), 3)  # too small


if __name__ == "__main__":
    unittest.main()
