#!/usr/bin/env python
"""docs_fetch: download a whole documentation site, website section or GitHub repository into one
`all.md` an agent can read end to end.

Fetching docs one page at a time is slow and skips pages. This tool does the whole set at once:
  * index first: <dir>/llms.txt gives the real .md URLs, plus pages under the prefix that only
    sitemap.xml lists; without it, llms-full.txt (supplemented the same way), then sitemap.xml
    (including the ones listed in robots.txt); with no index that covers the path, it follows the
    page links, only inside the same path prefix, up to --depth;
  * static Markdown when the site offers it (a .md URL, `Accept: text/markdown`, or the `.md` suffix
    that Mintlify-style sites serve);
  * HTML becomes text from <article>/<main>, without script/style/svg/nav/footer, images by their alt
    text; title, URL and date on top of each page;
  * drops the "> ## Documentation Index" block some doc hosts paste into every page;
  * --repo: README, LICENSE, docs/, the file tree, the latest commits and issues, through
    api.github.com and raw.githubusercontent.com.
Speed and politeness: ~8 parallel connections, retry with backoff on 429/5xx/network errors,
Retry-After honored (a 429 pauses the whole host), robots.txt respected when crawling a site.

Usage:
  python docs_fetch.py --url https://example.com/docs/getting-started
  python docs_fetch.py --url https://example.com/docs/en/overview --prefix /docs/en/
  python docs_fetch.py --list urls.txt [--depth 1]
  python docs_fetch.py --repo owner/name
  python docs_fetch.py --url ... --split-tokens 150000     # also parts/all-001.md ... of ~150k tokens
  python docs_fetch.py --split-only <folder> --split-tokens 150000

Output: ./docs_fetch/<domain>_<YYYY-MM-DD>/ (or --out) with pages/, index.json (url, title, chars,
date, status...), all.md (every page, with a header per page) and, last, the line
"N pages, M failed (which), X chars, T seconds".
rc: 0 everything downloaded - 1 some pages failed (listed) - 2 nothing found - 3 usage error.
Repo mode: the GitHub API allows 60 requests/hour without a token (repo mode spends 4); GITHUB_TOKEN
or GH_TOKEN is used if set. Issue comments are not fetched (one request per issue); bodies are.
"""
import argparse
import collections
import datetime as dt
import email.utils
import gzip
import hashlib
import html as htmllib
import http.client
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

__version__ = "0.1.9"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/129.0.0.0 Safari/537.36")
ROBOTS_AGENT = "docs_fetch"             # only the "*" rules apply to us
CHARS_PER_TOKEN = 4                     # rough for English prose; code and non-English text use more tokens
PART_HEAD_ROOM = 250                    # chars kept free for the "<!-- part i/N ... -->" line
MIN_SPLIT_TOKENS = 200
MAX_REFRESH_HOPS = 5
ACCEPT_PAGE = "text/markdown, text/plain;q=0.9, text/html;q=0.8, */*;q=0.5"
ACCEPT_BROWSER = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com"
SKIP_EXT = {"png", "jpg", "jpeg", "gif", "svg", "webp", "avif", "ico", "css", "js", "mjs", "map", "woff",
            "woff2", "ttf", "eot", "otf", "mp4", "webm", "mov", "mp3", "wav", "ogg", "zip", "gz", "tgz",
            "tar", "bz2", "7z", "pdf", "json", "xml", "rss", "atom", "exe", "dmg", "msi", "whl"}
TEXT_EXT = {".md", ".mdx", ".markdown", ".rst", ".txt", ".adoc"}
REPO_ROOT_FILES = re.compile(r"^(readme|license|licence|copying|notice|changelog|changes|contributing|security|"
                             r"code_of_conduct)(\.[\w.-]+)?$", re.I)


# ───────────────────────── HTTP with retry, per-host pause and robots ─────────────────────────
class Resp:
    __slots__ = ("url", "status", "headers", "body", "error", "attempts")

    def __init__(self, url, status=None, headers=None, body=b"", error="", attempts=0):
        self.url, self.status, self.headers = url, status, headers or {}
        self.body, self.error, self.attempts = body, error, attempts

    @property
    def ok(self):
        return self.status is not None and 200 <= self.status < 300

    @property
    def ctype(self):
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    def text(self):
        m = re.search(r"charset=([\w-]+)", self.headers.get("content-type", ""), re.I)
        if not m and self.ctype in ("text/html", "application/xhtml+xml"):
            head = self.body[:1024].decode("ascii", errors="ignore")
            m = (re.search(r"<meta[^>]+charset\s*=\s*[\"']?([\w-]+)", head, re.I)
                 or re.search(r"<meta[^>]+content\s*=\s*[\"'][^\"']*charset=([\w-]+)", head, re.I))
            # A <meta> readable as ASCII cannot be UTF-16, and a UTF-8 BOM beats it (as in the HTML standard).
            if m and (m.group(1).lower().startswith("utf-16") or self.body.startswith(b"\xef\xbb\xbf")):
                m = None
        charset = m.group(1).lower() if m else "utf-8"
        # Browsers read these three labels as windows-1252 (WHATWG Encoding Standard):
        # old pages declare iso-8859-1 and use curly quotes and dashes from windows-1252.
        if charset in ("iso-8859-1", "latin1", "us-ascii"):
            charset = "windows-1252"
        try:
            return self.body.decode(charset, errors="replace")
        except (LookupError, UnicodeError):  # unknown name, or a codec that is not for pages (idna)
            return self.body.decode("utf-8", errors="replace")

    def is_text(self):
        """Real text (md/plain), not the index.html a single-page app returns with 200."""
        if not self.ok or not self.body:
            return False
        if self.ctype in ("text/markdown", "text/x-markdown", "text/plain"):
            head = self.body[:200].lstrip().lower()
            return not (head.startswith(b"<!doctype") or head.startswith(b"<html"))
        return False


def _decompress(body, enc):
    try:
        if enc == "gzip" or body[:2] == b"\x1f\x8b":
            return gzip.decompress(body)
        if enc == "deflate":
            return zlib.decompress(body)
    except (OSError, zlib.error, EOFError):
        pass
    return body


class Fetcher:
    def __init__(self, connections=8, retries=4, backoff=1.0, timeout=30.0, robots=True, user_agent=None):
        self.connections = max(1, connections)
        self.retries, self.backoff, self.timeout = max(1, retries), backoff, timeout
        self.robots_on = robots
        self.user_agent = user_agent or UA
        self.lock = threading.Lock()
        self.pause = {}                      # host -> monotonic time to wait until (429)
        self.robots = {}                     # "scheme://host" -> RobotFileParser | None
        self.md_suffix = {}                  # host -> [hits, misses]
        self.as_browser = {}                 # host -> [hits, misses] of the second try in get_md_first
        self.requests = 0
        self.token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""

    def _wait_host(self, host):
        while True:
            with self.lock:
                until = self.pause.get(host, 0.0)
            left = until - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 5.0))

    def should_retry(self, status):
        return status is None or status == 429 or 500 <= status < 600

    def get(self, url, accept=None, retries=None):
        host = urllib.parse.urlsplit(url).netloc.lower()
        h = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip", "Accept": accept or "*/*"}
        if self.token and url.startswith("https://api.github.com/"):
            h["Authorization"] = "Bearer " + self.token
        top = retries or self.retries
        r = Resp(url)
        for n in range(1, top + 1):
            self._wait_host(host)
            with self.lock:
                self.requests += 1
            r = Resp(url, attempts=n)
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=self.timeout) as f:
                    r.status = f.status
                    r.headers = {k.lower(): v for k, v in f.headers.items()}
                    r.body = _decompress(f.read(), r.headers.get("content-encoding", ""))
                    r.url = f.geturl() or url
            except urllib.error.HTTPError as e:
                r.status = e.code
                r.headers = {k.lower(): v for k, v in (e.headers or {}).items()}
                try:
                    r.body = _decompress(e.read(), r.headers.get("content-encoding", ""))
                except Exception:
                    r.body = b""
                r.error = "HTTP %d" % e.code
            except (urllib.error.URLError, http.client.HTTPException, socket.timeout, TimeoutError,
                    ConnectionError, OSError) as e:
                r.error = (type(e).__name__ + ": " + str(getattr(e, "reason", e)))[:160]
            if not self.should_retry(r.status) or n == top:
                return r
            wait = self.backoff * (2 ** (n - 1)) * (1 + 0.25 * random.random())
            ra = (r.headers.get("retry-after") or "").strip()
            if re.fullmatch(r"\d+(\.\d+)?", ra):
                wait = min(float(ra), 60.0)
            elif ra:  # an HTTP date (RFC 9110 10.2.3), waited for like the same seconds
                try:
                    when = email.utils.parsedate_to_datetime(ra)
                except (TypeError, ValueError, OverflowError):  # TypeError on 3.8/3.9, ValueError after; OverflowError: absurd year
                    when = None
                if when is not None:
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=dt.timezone.utc)
                    wait = min(max((when - dt.datetime.now(dt.timezone.utc)).total_seconds(), 0.0), 60.0)
            if r.status == 429:              # the whole host waits, not only this request
                with self.lock:
                    self.pause[host] = max(self.pause.get(host, 0.0), time.monotonic() + wait)
            else:
                time.sleep(wait)
        return r

    def get_md_first(self, url, accept, retries=None):
        """get() that asks for Markdown and, when the server answers that with an error, asks once more the
        way a browser does. Some hosts rewrite a Markdown request to `<path>.md` and return 404 or 500 for
        pages that exist (docs.temporal.io/develop/go/llms.txt, Dec 2026). After 3 second tries without a
        hit, the host is taken at its word."""
        r = self.get(url, accept=accept, retries=retries)
        if r.ok or r.status is None or r.status == 429:
            return r
        host = urllib.parse.urlsplit(url).netloc.lower()
        with self.lock:
            hits, misses = self.as_browser.get(host, [0, 0])
        if not hits and misses >= 3:
            return r
        r2 = self.get(url, accept=ACCEPT_BROWSER, retries=1)
        with self.lock:
            self.as_browser.setdefault(host, [0, 0])[0 if r2.ok else 1] += 1
        r2.attempts += r.attempts
        if r2.ok:
            return r2
        r.attempts = r2.attempts
        return r

    # robots.txt: read once per host, before each batch
    def prepare_robots(self, urls):
        if not self.robots_on:
            return
        new = sorted({_origin(u) for u in urls} - set(self.robots))
        for origin, rp in zip(new, self.pool_map(self._read_robots, new)):
            self.robots[origin] = rp

    def _read_robots(self, origin):
        r = self.get(origin + "/robots.txt", accept="text/plain", retries=2)
        if not r.ok or r.ctype == "text/html":
            return None
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(r.text().splitlines())
        return rp

    def sitemaps_from_robots(self, origin):
        r = self.get(origin + "/robots.txt", accept="text/plain", retries=2)
        if not r.ok or r.ctype == "text/html":
            return []
        return re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text())

    def allowed(self, url):
        if not self.robots_on:
            return True
        rp = self.robots.get(_origin(url))
        return True if rp is None else rp.can_fetch(ROBOTS_AGENT, url)

    def pool_map(self, fn, items):
        items = list(items)
        if not items:
            return []
        with ThreadPoolExecutor(max_workers=min(self.connections, len(items))) as ex:
            return list(ex.map(fn, items))

    def safe_page(self, url):
        """page() that never takes the batch down: an exception on ONE page (bad URL, parser)
        becomes a failure of that page, with the error in the index."""
        try:
            return self.page(url)
        except Exception as e:  # noqa: BLE001 - recorded in the index and the summary line
            return {"url": url, "status": "failed", "error": ("%s: %s" % (type(e).__name__, e))[:160], "links": []}

    # ── one page: .md when the site offers it, otherwise cleaned HTML ──
    def page(self, url):
        if not self.allowed(url):
            return {"url": url, "status": "robots", "error": "disallowed by robots.txt", "links": []}
        host = urllib.parse.urlsplit(url).netloc.lower()
        path = urllib.parse.urlsplit(url).path.lower()
        if path.endswith((".md", ".markdown", ".txt", ".mdx")):
            r = self.get_md_first(url, "text/markdown, text/plain;q=0.9, */*;q=0.5")
            if r.ok and r.ctype != "text/html":
                return _from_markdown(url, r, "md")
            if r.ok:
                return _from_html(url, r, "html")
            return _failure(url, r)
        r = self.get_md_first(url, ACCEPT_PAGE)
        if not r.ok:
            return _failure(url, r)
        if r.is_text():
            return _from_markdown(url, r, "accept-md")
        if r.ctype not in ("text/html", "application/xhtml+xml", ""):
            return {"url": url, "status": "failed", "http": r.status, "error": "content type %s" % r.ctype,
                    "links": [], "attempts": r.attempts}
        with self.lock:
            hits, misses = self.md_suffix.get(host, [0, 0])
        if hits or misses < 3:               # 3 misses and no hit: the host has no .md, stop trying
            mu = _md_url(url)
            r2 = self.get(mu, accept="text/markdown, text/plain;q=0.9", retries=2) if self.allowed(mu) else None
            with self.lock:
                c = self.md_suffix.setdefault(host, [0, 0])
                if r2 is not None and r2.is_text():
                    c[0] += 1
                else:
                    c[1] += 1
            if r2 is not None and r2.is_text():
                res = _from_markdown(url, r2, "md-suffix")
                res["links"] = sorted(set(res["links"]) | set(_html_links(r.text(), url)))
                return res
        return _from_html(url, r, "html")


def _origin(url):
    p = urllib.parse.urlsplit(url)
    return "%s://%s" % (p.scheme, p.netloc.lower())


def _md_url(url):
    p = urllib.parse.urlsplit(url)
    path = p.path.rstrip("/")
    path = (path or "") + (".md" if path else "/index.md")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, "", ""))


def _failure(url, r):
    return {"url": url, "status": "failed", "http": r.status, "error": r.error or ("HTTP %s" % r.status),
            "links": [], "attempts": r.attempts}


# ───────────────────────── content: markdown, HTML, links, dates ─────────────────────────
def clean_md(t):
    """Drop the '> ## Documentation Index' block (plus its quoted lines) some doc hosts add to every page."""
    out, skipping = [], False
    for line in t.replace("\r\n", "\n").split("\n"):
        if line.startswith("> ## Documentation Index"):
            skipping = True
            continue
        if skipping and line.startswith(">"):
            continue
        skipping = False
        out.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


def _front_matter(t):
    m = re.match(r"\ufeff?---\s*\n(.*?)\n---\s*\n", t, re.S)
    if not m:
        return {}
    fm = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if v:
            fm[k.strip().lower()] = v.strip().strip("\"'")
    return fm


def _from_markdown(url, r, source):
    t = clean_md(r.text())
    fm = _front_matter(t)
    title = fm.get("title") or ""
    if not title:
        m = re.search(r"(?m)^#\s+(.+)$", t)
        title = m.group(1).strip() if m else ""
    date, date_from = "", ""
    for k in ("date", "published", "publishedon", "lastmod", "last_updated", "updated", "last-modified"):
        if fm.get(k):
            date, date_from = fm[k], "front-matter"
            break
    if not date and r.headers.get("last-modified"):
        date, date_from = r.headers["last-modified"], "last-modified"
    return {"url": url, "status": "ok", "http": r.status, "source": source, "title": title[:200],
            "date": date, "date_from": date_from, "text": t, "links": _md_links(t, url), "attempts": r.attempts}


class _Text(HTMLParser):
    """Headings, lists, pre, data tables as Markdown tables, images by alt, links."""
    SKIP = {"script", "style", "svg", "nav", "footer", "noscript", "template", "iframe"}
    BREAK = {"p", "div", "section", "blockquote", "tr", "table", "ul", "ol", "dl", "dt", "dd", "figure",
             "figcaption", "article", "main"}
    # Page chrome that is not a <nav>/<footer> tag: ARIA landmarks (Sphinx sidebar, bars and footer are
    # <div role=...>) and the "link to this heading" anchors of the common doc generators.
    CHROME_TAGS = {"div", "section", "aside", "a", "form", "ul", "span", "table", "header"}
    CHROME_ROLES = {"navigation", "search", "contentinfo"}
    CHROME_CLASSES = {"headerlink", "header-anchor", "hash-link", "sl-anchor-link",   # heading anchors
                      "md-content__button", "md-feedback"}                            # MkDocs Material

    def __init__(self, base, chrome=True):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.pre, self.href, self.base = [], 0, 0, None, base
        self.chrome, self.cut = chrome, []   # cut: [tag, open tags of that name] of the chrome being skipped
        self.bullet = None                   # index in out of a list marker still waiting for its text
        self.tables = []                     # open <table>s, innermost last
        self.lists = []                      # [tag, next number or None], innermost last

    def _drop_bullet(self):
        """The item opened with a heading or another list, or was empty: no lone '-' line."""
        if self.bullet is not None:
            self.out[self.bullet] = "\n"
            self.bullet = None

    def _close_cell(self):
        tb = self.tables[-1]
        if tb["cell"] is not None:
            tb["rows"][-1].append(tb["cell"] + [len(self.out)])
            tb["cell"] = None

    def _table_tag(self, t, a):
        """Note where the rows and cells of the innermost table start in out."""
        tb = self.tables[-1]
        if t == "pre" or re.fullmatch(r"h[1-6]", t):
            tb["plain"] = True               # a code block or a heading cannot live in a Markdown cell
            return
        if t not in ("tr", "td", "th"):
            return
        self._close_cell()                   # </td> and </tr> are optional in HTML
        if t == "tr" or not tb["rows"]:
            tb["rows"].append([])
        if t != "tr":
            span = [int(v) if v.isdigit() else 1 for v in (a.get("colspan") or "1", a.get("rowspan") or "1")]
            tb["cell"] = [min(max(span[0], 1), 50), max(span[1], 1), len(self.out)]

    def _end_table(self):
        """Rewrite the finished table as one line per row. Layout tables (one column, nested tables)
        and tables with code blocks or headings stay as they were."""
        self._close_cell()
        tb = self.tables.pop()
        if tb["plain"]:
            return
        rows, down = [], {}                  # down: column -> rows still covered by a rowspan above
        used, last = [], tb["start"]
        for cells in tb["rows"]:
            row, col = [], 0
            for width, height, begin, end in cells:
                while down.get(col):
                    down[col] -= 1
                    row.append("")
                    col += 1
                used.append((begin, end))
                text = " ".join("".join(self.out[begin:end]).split())
                if text.startswith("| "):    # the " | " this cell was opened with
                    text = text[2:]
                elif text == "|":
                    text = ""
                row.append(text.replace("|", "\\|"))
                row += [""] * (width - 1)
                for k in range(col, col + width):
                    if height > 1:
                        down[k] = height - 1
                col += width
            while down.get(col):
                down[col] -= 1
                row.append("")
                col += 1
            if any(row):
                rows.append(row)
        cols = max((len(r) for r in rows), default=0)
        if cols < 2:
            return
        loose = []                           # caption or stray text outside the cells: before the table
        for begin, end in used:
            loose += self.out[last:begin]
            last = end
        loose += self.out[last:]
        md = ["| %s |" % " | ".join(r + [""] * (cols - len(r))) for r in rows]
        md.insert(1, "|" + " --- |" * cols)
        head = " ".join("".join(loose).split())
        self.out[tb["start"]:] = ["\n\n" + (head + "\n\n" if head else "") + "\n".join(md) + "\n\n"]

    def handle_starttag(self, t, a):
        a = dict(a)
        if self.cut:
            if t == self.cut[0]:
                self.cut[1] += 1
            return
        if self.chrome and t in self.CHROME_TAGS and (
                (a.get("role") or "").lower() in self.CHROME_ROLES
                or self.CHROME_CLASSES.intersection((a.get("class") or "").split())):
            self.cut = [t, 1]
            return
        if t in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if t == "table":
            for outer in self.tables:
                outer["plain"] = True
            self.tables.append({"start": len(self.out), "rows": [], "cell": None, "plain": False})
        elif self.tables:
            self._table_tag(t, a)
        if t == "ol":
            start = (a.get("start") or "").strip()
            try:
                number = int(start) if re.fullmatch(r"[+-]?[0-9]+", start) else 1
            except ValueError:
                number = 1
            self.lists.append([t, number])
        elif t == "ul":
            self.lists.append([t, None])
        if re.fullmatch(r"h[1-6]", t):
            self._drop_bullet()
            self.out.append("\n\n" + "#" * int(t[1]) + " ")
        elif t in self.BREAK or t == "br":
            if self.bullet is None:        # <li><p>text</p>: the text stays on the line of its marker
                self.out.append("\n")
        elif t == "li":
            self._drop_bullet()
            self.bullet = len(self.out)
            if self.lists and self.lists[-1][0] == "ol":
                self.out.append("\n%d. " % self.lists[-1][1])
                self.lists[-1][1] += 1
            else:
                self.out.append("\n- ")
        elif t == "pre":
            self.bullet = None
            self.out.append("\n```\n")
            self.pre += 1
        elif t in ("td", "th"):
            self.bullet = None
            self.out.append(" | ")
        elif t == "img" and (a.get("alt") or "").strip():
            self.bullet = None
            self.out.append("[image: %s]" % a["alt"].strip())
        elif t == "a":
            self.href = a.get("href")
            self.out.append(" ")
        elif not self.pre:
            # <span>Author</span><span>Jane</span> must not become "AuthorJane". Not inside <pre>:
            # syntax highlighting puts every token in a <span> and a space would break the code.
            self.out.append(" ")

    def handle_endtag(self, t):
        if self.cut:
            if t == self.cut[0]:
                self.cut[1] -= 1
                if not self.cut[1]:
                    self.cut = []
            return
        if t in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if self.tables:
            if t in ("td", "th", "tr"):
                self._close_cell()
            elif t == "table":
                self._drop_bullet()
                self._end_table()
                return
        if t in ("ol", "ul") and self.lists and self.lists[-1][0] == t:
            self.lists.pop()
        if t == "pre":
            self.out.append("\n```\n")
            self.pre = max(0, self.pre - 1)
        elif re.fullmatch(r"h[1-6]", t) or t in ("p", "li", "tr"):
            if t == "li":
                self._drop_bullet()
            if self.bullet is None:
                self.out.append("\n")
        elif t == "a" and self.href:
            h, self.href = self.href.strip(), None
            j = _join(self.base, h) if h and not h.startswith(("#", "javascript:", "mailto:", "tel:")) else None
            if j:
                self.bullet = None
                self.out.append(" <%s> " % j)
        elif not self.pre:
            self.out.append(" ")

    def handle_data(self, d):
        if self.skip or self.cut:
            return
        if d.strip():
            self.bullet = None
        self.out.append(d if self.pre else re.sub(r"\s+", " ", d))


class _RegionParser(HTMLParser):
    """Locate real elements without rewriting the HTML passed to _Text."""
    def __init__(self, raw):
        super().__init__()
        self.raw = raw
        self.starts = {}
        self.ends = {}
        self.articles = 0
        self.line = 1
        self.line_start = 0

    def _position(self):
        line, column = self.getpos()
        while self.line < line:
            self.line_start = self.raw.index("\n", self.line_start) + 1
            self.line += 1
        return self.line_start + column

    def handle_starttag(self, tag, attrs):
        if tag == "article":
            self.articles += 1
        if tag in ("article", "main", "body") and tag not in self.starts:
            self.starts[tag] = self._position()

    def handle_endtag(self, tag):
        if tag in self.starts:
            self.ends[tag] = self.raw.index(">", self._position()) + 1

    def handle_startendtag(self, tag, attrs):
        pass  # a self-closing tag cannot wrap the page content


def _region(raw):
    """The page body: <article> if there is exactly ONE, else <main>, else <body>."""
    parser = _RegionParser(raw)
    try:
        parser.feed(raw)
        parser.close()
    except Exception:                      # let _parse recover the text of malformed pages
        return raw
    for tag in ("article", "main", "body"):
        if tag == "article" and parser.articles != 1:
            continue
        if tag in parser.ends:
            return raw[parser.starts[tag]:parser.ends[tag]]
    return raw


def _metas(raw):
    out = {}
    for tag in re.findall(r"<meta\b[^>]*>", raw, re.I):
        at = {k.lower(): (a or b) for k, a, b in re.findall(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag)}
        key = (at.get("property") or at.get("name") or at.get("itemprop") or "").lower()
        if key and "content" in at:
            out.setdefault(key, htmllib.unescape(at["content"]))
    return out


def _html_date(raw, metas):
    for k in ("article:published_time", "datepublished", "date", "article:modified_time", "datemodified",
              "last-modified", "dc.date"):
        if metas.get(k):
            return metas[k], "meta"
    m = re.search(r"\"(?:datePublished|publishedOn|publishedAt|dateModified)\"\s*:\s*\"([^\"]+)\"",
                  raw.replace('\\"', '"'))
    if m:
        return m.group(1), "json"
    m = re.search(r"<time\b[^>]*\bdatetime=[\"']([^\"']+)", raw, re.I)
    if m:
        return m.group(1), "time"
    return "", ""


def _parse(url, body, chrome=True):
    p = _Text(url, chrome)
    try:
        p.feed(body)
        p.close()
    except Exception:                      # broken HTML must not stop the batch; keep what came out
        pass
    return p


class _PageHints(HTMLParser):
    def __init__(self):
        super().__init__()
        self.external_script = False
        self.refresh = ""

    def handle_starttag(self, tag, attrs):
        if tag == "script" and (dict(attrs).get("src") or "").strip():
            self.external_script = True
        if tag == "meta" and not self.refresh:
            a = dict(attrs)
            if (a.get("http-equiv") or "").strip().lower() == "refresh":
                m = re.fullmatch(r"\s*0+(?:\.0+)?\s*;\s*url\s*=\s*(.+)", a.get("content") or "", re.I)
                if m:
                    self.refresh = m.group(1).strip().strip("\"'")


def _redirect_notice(text, target):
    # Length alone would discard short documentation. Only accept an empty body or a redirect notice.
    notice = re.sub(r"<https?://[^>]+>", "", text).replace(target, "")
    notice = re.sub(r"[\s#.:!\u2026]+", " ", notice).strip()
    return re.fullmatch(r"(?:(?:redirect(?:ing)?|(?:this page has )?moved)(?: to)?\s*)*"
                        r"(?:click here(?: if you are not (?:automatically )?redirected)?)?", notice, re.I)


def _from_html(url, r, source):
    raw = r.text()
    metas = _metas(raw)
    body = _region(raw)
    base = _html_base(raw, url)
    p = _parse(base, body)
    if p.cut:                              # a chrome element was never closed: it would eat the page
        p = _parse(base, body, chrome=False)
    lines, code = [], False
    for line in "".join(p.out).split("\n"):
        if line.strip().startswith("```"):
            code = not code
            lines.append("```")
        else:                              # inside a code block the indentation stays
            lines.append(line.rstrip() if code else re.sub(r"[ \t]+", " ", line).strip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
    title = ""
    m = re.search(r"<h1\b[^>]*>(.*?)</h1>", body, re.S | re.I)
    if m:
        title = re.sub(r"<[^>]+>", "", m.group(1))
        title = re.sub(r"\s*(?:¶|&para;|\u200b|&#8203;)\s*$", "", title)     # heading anchor glyph
    if not title.strip():
        title = metas.get("og:title") or ""
    if not title.strip():
        m = re.search(r"<title\b[^>]*>(.*?)</title>", raw, re.S | re.I)
        title = m.group(1) if m else ""
    title = re.sub(r"\s+", " ", htmllib.unescape(title)).strip()
    date, date_from = _html_date(raw, metas)
    if not date and r.headers.get("last-modified"):
        date, date_from = r.headers["last-modified"], "last-modified"
    result = {"url": url, "status": "ok", "http": r.status, "source": source, "title": title[:200],
              "date": date, "date_from": date_from, "text": text, "links": _html_links(raw, url),
              "attempts": r.attempts}
    # The refresh or script can be in <head>, outside the extracted body.
    if not text.strip() or (len(text) <= 512 and "refresh" in raw.lower()):
        parser = _PageHints()
        try:
            parser.feed(raw)
            parser.close()
        except Exception:                  # keep the same tolerance for broken HTML as _parse()
            pass
        if parser.refresh:
            targets = _resolve([parser.refresh], _html_base(raw, r.url))
            if targets and _redirect_notice(text, targets[0]):
                result.update(status="redirect", links=targets)
                del result["text"]
                return result
        if not text.strip() and parser.external_script:
            result.update(status="failed", error="needs JavaScript")
            del result["text"]
    return result


def _md_links(t, base):
    found = re.findall(r"\]\(\s*<?([^)\s>]+)", t)
    found += re.findall(r"<(https?://[^>\s]+)>", t)
    found += re.findall(r"(?<![(<\"'=])\bhttps?://(?:\[[0-9A-Fa-f:.]+\][^\s)<>\]\"'`]*|[^\s)<>\]\"'`]+)", t)
    return _resolve(found, base)


def _join(base, h):
    """urljoin that never takes the run down. A truncated IPv6 link such as `http://[::1` makes
    urljoin raise ValueError ("Invalid IPv6 URL"); raised inside a worker it used to kill the whole
    run with a traceback and nothing written, because of ONE link on ONE page. Now it is skipped."""
    try:
        return urllib.parse.urljoin(base, h)
    except ValueError:
        return None


class _BaseHrefParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "base" and self.href is None:
            self.href = dict(attrs).get("href")


class _AnchorHrefParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for name, value in attrs:
                if name == "href":
                    if value:
                        self.hrefs.append(value)
                    break


def _html_base(raw, base):
    """Resolve the first <base> with href against the page address."""
    if "<base" not in raw.lower():
        return base
    parser = _BaseHrefParser()
    parser.feed(raw)
    parser.close()
    if parser.href is None:
        return base
    return _join(base, htmllib.unescape(parser.href.strip())) or base


def _html_links(raw, base):
    """Links from actual anchors, including unquoted HTML5 href attributes."""
    parser = _AnchorHrefParser()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:                      # tolerate broken HTML, retaining links already parsed
        pass
    # HTMLParser already decodes character references in attribute values.
    return _resolve(parser.hrefs, _html_base(raw, base), unescape=False)


def _resolve(hrefs, base, *, unescape=True):
    out = []
    for h in hrefs:
        h = h.strip()
        if unescape:
            h = htmllib.unescape(h)
        h = h.rstrip(".,;:")
        if not h or h.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        j = _join(base, h)
        u = urllib.parse.urldefrag(j)[0] if j else ""
        if u.startswith(("http://", "https://")):
            out.append(u)
    return list(dict.fromkeys(out))


def _key(u):
    p = urllib.parse.urlsplit(u)
    path = p.path[:-3] if p.path.endswith(".md") else p.path
    return (p.netloc.lower(), path.rstrip("/") or "/", p.query)


def _is_page(u):
    last = urllib.parse.urlsplit(u).path.rsplit("/", 1)[-1]
    return not ("." in last and last.rsplit(".", 1)[-1].lower() in SKIP_EXT)


def _in_scope(u, scopes):
    p = urllib.parse.urlsplit(u)
    path = (p.path.rstrip("/") or "") + "/"
    return any(p.netloc.lower() == h and path.startswith(pre) for h, pre in scopes)


def _dir(path):
    if not path or path == "/":
        return "/"
    return path if path.endswith("/") else path.rsplit("/", 1)[0] + "/"


def _ancestors(d):
    parts = [x for x in d.strip("/").split("/") if x]
    return ["/" + "/".join(parts[:i]) + ("/" if i else "") for i in range(len(parts), -1, -1)]


def _file_name(u, used):
    p = urllib.parse.urlsplit(u)
    path = p.path[:-3] if p.path.endswith(".md") else p.path
    base = (p.netloc + path.rstrip("/")).replace("/", "__")
    base = re.sub(r"[^\w.\-]+", "_", base).strip("_") or "page"
    if p.query:
        base += "_" + hashlib.sha1(p.query.encode()).hexdigest()[:6]
    if len(base) > 150:
        base = base[:140] + "_" + hashlib.sha1(u.encode()).hexdigest()[:8]
    name, i = base, 2
    while name.lower() in used:
        name, i = "%s_%d" % (base, i), i + 1
    used.add(name.lower())
    return name + ".md"


# ───────────────────────── discovery: llms.txt -> llms-full.txt -> sitemap -> links ─────────────────────────
def _elements(t, tag):
    """The text inside each <tag>...</tag>, in document order, in linear time. The regex
    <tag>(.*?)</tag> reads to the end of the file again for every tag that is never closed: a broken
    sitemap of 100 KB took 11 s. After an opening tag with no closing tag ahead there is nothing to find."""
    start, end, pos = re.compile(r"<%s(?:\s[^<>]*)?>" % tag), re.compile(r"</%s\s*>" % tag), 0
    while True:
        a = start.search(t, pos)
        z = end.search(t, a.end()) if a else None
        if not z:
            return
        yield t[a.end():z.start()]
        pos = z.end()


def _sitemap_values(t, tag):
    """Tag text in document order: CDATA stays literal, normal XML entities are decoded."""
    values = []
    for text in _elements(t, tag):
        value = text.strip()
        cdata = re.fullmatch(r"<!\[CDATA\[(.*?)\]\]>", value, re.S)
        values.append(cdata.group(1).strip() if cdata else htmllib.unescape(value))
    return values


def _sitemap_urls(b, sources):
    """[(url, lastmod)] from sitemaps (and sitemap indexes, one level, up to 50 children)."""
    urls, seen, queue = [], set(), list(dict.fromkeys(sources))
    for _ in range(2):
        resps = b.pool_map(lambda u: b.get(u, accept="application/xml, text/xml;q=0.9, */*;q=0.5", retries=2),
                           queue)
        nxt = []
        for u, r in zip(queue, resps):
            seen.add(u)
            if not r.ok:
                continue
            t = r.text()
            if "<sitemapindex" in t[:2000]:
                nxt += [s for s in _sitemap_values(t, "loc") if s and s not in seen][:50]
                continue
            for block in _elements(t, "url"):
                loc = next((s for s in _sitemap_values(block, "loc") if s), "")
                mod = next((s for s in _sitemap_values(block, "lastmod") if s), "")
                if loc:
                    urls.append((loc, mod))
        queue = nxt
        if not queue:
            break
    return urls


def _page_key(u):
    """_key() that also treats /x/index.md as /x/, so llms.txt and sitemap URLs match."""
    host, path, query = _key(u)
    if path.endswith("/index"):
        path = path[:-6] or "/"
    return (host, path, query)


def _md_pair_keys(urls):
    """Keys of .md addresses, so an .html twin of a listed .md page is skipped."""
    keys = set()
    for u in urls:
        p = urllib.parse.urlsplit(u)
        if p.path.endswith(".md"):
            keys.add((p.netloc.lower(), p.path[:-3], p.query))
    return keys


def _is_md_twin(u, md_keys):
    p = urllib.parse.urlsplit(u)
    return p.path.endswith(".html") and (p.netloc.lower(), p.path[:-5], p.query) in md_keys


def _sitemap_extra(pairs, inside, scope):
    """[(url, lastmod)] in-scope sitemap entries whose page is not already in inside, once each."""
    seen = {_page_key(u) for u in inside}
    md_keys = _md_pair_keys(inside)
    extra = []
    for u, m in pairs:
        k = _page_key(u)
        if _is_md_twin(u, md_keys) or k in seen or not _is_page(u) or not _in_scope(u, scope):
            continue
        seen.add(k)
        extra.append((u, m))
    return extra


def _sitemap_pairs(b, origin, prefix, dirs):
    # every parent directory too: a site under a base path (playwright.dev/python/) keeps its sitemap at
    # <base>/sitemap.xml, which neither the origin root nor the prefix finds
    sources = b.sitemaps_from_robots(origin) + [origin + "/sitemap.xml"]
    sources += [origin + d + "sitemap.xml" for d in _ancestors(prefix) + dirs if d != "/"]
    return _sitemap_urls(b, sources)


def discover(b, seed, prefix, log):
    """(urls, meta) when an index covers the prefix; ([], meta) when crawling is needed."""
    p = urllib.parse.urlsplit(seed)
    origin = _origin(seed)
    scope = [(p.netloc.lower(), prefix)]
    dirs = _ancestors(_dir(p.path))
    meta = {"index": "", "index_text": "", "sitemap_lastmod": {}}
    for name in ("llms.txt", "llms-full.txt"):
        cand = [origin + d + name for d in dirs]
        resps = b.pool_map(lambda u: b.get_md_first(u, "text/markdown, text/plain;q=0.9", retries=2), cand)
        hit = next(((u, r) for u, r in zip(cand, resps) if r.is_text()), None)
        if hit:
            u, r = hit
            t = r.text()
            every = [x for x in _md_links(t, u) if _is_page(x)]
            inside = [x for x in every if _in_scope(x, scope)]
            log.append("%s (%d URLs, %d under prefix %s)" % (urllib.parse.urlsplit(u).path, len(every),
                                                             len(inside), prefix))
            meta["index_file"] = name
            meta["index_text"] = t
            if inside:
                meta["index"] = urllib.parse.urlsplit(u).path
                pairs = _sitemap_pairs(b, origin, prefix, dirs)
                extra = _sitemap_extra(pairs, inside, scope)
                if extra:
                    log.append("sitemap adds %d pages not in %s" % (len(extra), name))
                    meta["sitemap_lastmod"] = {_key(x): m for x, m in extra if m}
                    return inside + [x for x, _ in extra], meta
                return inside, meta
            break                          # an llms.txt that does not cover the prefix: skip llms-full
    pairs = _sitemap_pairs(b, origin, prefix, dirs)
    inside = [(u, m) for u, m in pairs if _is_page(u) and _in_scope(u, scope)]
    log.append("sitemap (%d URLs, %d under prefix)" % (len(pairs), len(inside)))
    if inside and {_key(u) for u, _ in inside} <= {_key(seed)}:
        # Read the Docs lists only /en/latest/ in the version sitemap: not an index, crawl instead
        log.append("sitemap lists only the start page, following links instead")
        return [], meta
    if inside:
        meta["index"] = "sitemap.xml"
        meta["sitemap_lastmod"] = {_key(u): m for u, m in inside if m}
        meta["index_text"] = "\n".join(u for u, _ in inside) + "\n"
        meta["index_file"] = "sitemap_urls.txt"
        return [u for u, _ in inside], meta
    return [], meta


# ───────────────────────── GitHub repository ─────────────────────────
def _md_repo(m):
    lic = (m.get("license") or {})
    lines = ["# %s" % m.get("full_name", ""), "", m.get("description") or "", "",
             "- homepage: %s" % (m.get("homepage") or "-"),
             "- license: %s (%s)" % (lic.get("name") or "-", lic.get("spdx_id") or "-"),
             "- default branch: %s" % m.get("default_branch"),
             "- stars: %s - forks: %s - open issues: %s" % (m.get("stargazers_count"), m.get("forks_count"),
                                                           m.get("open_issues_count")),
             "- created: %s - last push: %s - archived: %s" % (m.get("created_at"), m.get("pushed_at"),
                                                              m.get("archived")),
             "- topics: %s" % (", ".join(m.get("topics") or []) or "-")]
    return "\n".join(lines) + "\n"


def _md_commits(lst):
    out = ["# Latest %d commits" % len(lst), ""]
    for c in lst:
        cm = c.get("commit") or {}
        au = cm.get("author") or {}
        out += ["## %s - %s - %s" % ((c.get("sha") or "")[:8], au.get("date", ""), au.get("name", "")), "",
                (cm.get("message") or "").strip(), ""]
    return "\n".join(out) + "\n"


def _md_issues(lst):
    out = ["# Issues and PRs (%d, most recently updated)" % len(lst), ""]
    for i in lst:
        pr = " [PR]" if i.get("pull_request") else ""
        out += ["## #%s [%s]%s %s" % (i.get("number"), i.get("state"), pr, i.get("title", "")),
                "%s - %s - %s comments - %s" % (i.get("created_at"), (i.get("user") or {}).get("login"),
                                                i.get("comments"), i.get("html_url")), "",
                (i.get("body") or "").strip(), ""]
    return "\n".join(out) + "\n"


def fetch_repo(b, owner, name, n_commits, n_issues, log):
    api = "%s/repos/%s/%s" % (GITHUB_API, owner, name)
    gh = "application/vnd.github+json"
    r = b.get(api, accept=gh)
    if not r.ok:
        extra = " (unauthenticated API limit: 60/h)" if r.status == 403 else ""
        log.append("repo: %s%s" % (r.error or r.status, extra))
        return [_failure(api, r)]
    meta = json.loads(r.text())
    branch = meta.get("default_branch") or "main"
    res = [{"url": api, "status": "ok", "http": r.status, "source": "api", "title": "%s/%s - repo" % (owner, name),
            "date": meta.get("pushed_at") or "", "date_from": "pushed_at", "text": _md_repo(meta), "links": [],
            "attempts": r.attempts}]
    calls = ["%s/git/trees/%s?recursive=1" % (api, urllib.parse.quote(branch, safe="")),
             "%s/commits?per_page=%d" % (api, n_commits),
             "%s/issues?state=all&sort=updated&per_page=%d" % (api, n_issues)]
    tree, com, iss = b.pool_map(lambda u: b.get(u, accept=gh), calls)
    paths = []
    if tree.ok:
        a = json.loads(tree.text())
        paths = [x["path"] for x in a.get("tree", []) if x.get("type") == "blob"]
        cut = " (TRUNCATED by the API)" if a.get("truncated") else ""
        res.append({"url": calls[0], "status": "ok", "http": tree.status, "source": "api",
                    "title": "tree (%d files)%s" % (len(paths), cut), "date": "", "date_from": "",
                    "text": "# Tree of %s/%s @ %s - %d files%s\n\n" % (owner, name, branch, len(paths), cut)
                            + "\n".join(paths) + "\n", "links": [], "attempts": tree.attempts})
    else:
        res.append(_failure(calls[0], tree))
    for u, rr, fn, tit in ((calls[1], com, _md_commits, "commits"), (calls[2], iss, _md_issues, "issues")):
        if rr.ok:
            lst = json.loads(rr.text())
            res.append({"url": u, "status": "ok", "http": rr.status, "source": "api", "title": "%s (%d)" % (tit, len(lst)),
                        "date": "", "date_from": "", "text": fn(lst), "links": [], "attempts": rr.attempts})
        else:
            res.append(_failure(u, rr))
    chosen = [c for c in paths
              if ("/" not in c and REPO_ROOT_FILES.match(c))
              or (re.match(r"(?i)docs?/", c) and os.path.splitext(c)[1].lower() in TEXT_EXT)]
    raws = ["%s/%s/%s/%s/%s" % (GITHUB_RAW, owner, name, urllib.parse.quote(branch, safe=""),
                                urllib.parse.quote(c)) for c in chosen]
    log.append("repo %s/%s @ %s: %d files in the tree, %d read (README, LICENSE, docs/)"
               % (owner, name, branch, len(paths), len(chosen)))
    for c, u, rr in zip(chosen, raws, b.pool_map(lambda u: b.get(u, accept="text/plain, */*"), raws)):
        if rr.ok:
            res.append({"url": u, "status": "ok", "http": rr.status, "source": "raw", "title": c, "date": "",
                        "date_from": "", "text": clean_md(rr.text()), "links": [], "attempts": rr.attempts})
        else:
            res.append(_failure(u, rr))
    return res


def _cap_seeds(u, urls, max_pages, log):
    """Return [u] + urls deduplicated in order, capped at max_pages."""
    candidates = [u] + urls
    md_keys = _md_pair_keys(candidates)
    seeds, seen = [], set()
    for x in candidates:
        if _is_md_twin(x, md_keys):
            continue
        k = _key(x)
        if k not in seen:
            seen.add(k)
            seeds.append(x)
    if len(seeds) > max_pages:
        log.append("--max-pages %d: %d of %d pages left out" % (max_pages, len(seeds) - max_pages, len(seeds)))
        seeds = seeds[:max_pages]
    return seeds


# ───────────────────────── orchestrate, write, summarize ─────────────────────────
def _fetch_level(b, level, scopes, seen):
    """Resolve stubs before scheduling deeper links, even at depth zero."""
    results = []
    for hop in range(MAX_REFRESH_HOPS + 1):
        b.prepare_robots(level)
        batch = b.pool_map(b.safe_page, level)
        results.extend(batch)
        if hop == MAX_REFRESH_HOPS:
            break
        level = []
        for res in batch:
            if res["status"] != "redirect":
                continue
            link = res["links"][0]
            k = _key(link)
            if k not in seen and _is_page(link) and _in_scope(link, scopes):
                seen.add(k)
                level.append(link)
        if not level:
            break
    return results


def crawl(b, seeds, scopes, depth, max_pages, lastmod):
    seen = {_key(u) for u in seeds}
    remaining = max_pages - len(seen)       # a redirect target uses the stub's slot
    level, everything = list(dict.fromkeys(seeds)), []
    for d in range(depth + 1):
        results = _fetch_level(b, level, scopes, seen)
        nxt = []
        for res in results:
            res["depth"] = d
            k = _key(res["url"])
            if res.get("status") == "ok" and not res.get("date") and lastmod.get(k):
                res["date"], res["date_from"] = lastmod[k], "sitemap"
            everything.append(res)
            if d < depth and res["status"] != "redirect":
                for link in res.get("links", []):
                    k = _key(link)
                    if k in seen or not _is_page(link) or not _in_scope(link, scopes):
                        continue
                    if remaining <= 0:
                        break
                    remaining -= 1
                    seen.add(k)
                    nxt.append(link)
        level = nxt
        if not level:
            break
    return everything


def write(dest, results, meta, header):
    pages = os.path.join(dest, "pages")
    os.makedirs(pages, exist_ok=True)
    used, index, ok = set(), [], [r for r in results if r.get("status") == "ok"]
    parts = [header]
    for r in results:
        item = {"url": r["url"], "title": r.get("title", ""), "chars": len(r.get("text", "")),
                "date": r.get("date", ""), "status": r.get("status"), "http": r.get("http"),
                "source": r.get("source", ""), "depth": r.get("depth", 0), "attempts": r.get("attempts", 0)}
        if r.get("date_from"):
            item["date_from"] = r["date_from"]
        if r.get("error"):
            item["error"] = r["error"]
        if r.get("status") == "ok":
            fname = _file_name(r["url"], used)
            item["file"] = "pages/" + fname
            with open(os.path.join(pages, fname), "w", encoding="utf-8", newline="\n") as f:
                f.write(r["text"])
        index.append(item)
    for i, r in enumerate(ok, 1):
        parts.append("\n\n# [%d/%d] %s\n> URL: %s - date: %s - %s chars\n\n%s"
                     % (i, len(ok), r.get("title") or r["url"], r["url"], r.get("date") or "-",
                        "{:,}".format(len(r["text"])), r["text"]))
    with open(os.path.join(dest, "index.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    with open(os.path.join(dest, "all.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(parts))
    if meta.get("index_text"):
        with open(os.path.join(dest, meta.get("index_file") or "index_source.txt"), "w",
                  encoding="utf-8", newline="\n") as f:
            f.write(meta["index_text"])
    return index


PAGE_HEAD = re.compile(r"\n\n# \[(\d+)/(\d+)\] ([^\n]*)\n")


def _pages_of(all_md):
    """all.md -> (header, [(number, title, text)]), cut at the "# [i/N] title" line of each page."""
    heads = list(PAGE_HEAD.finditer(all_md))
    if not heads:
        return all_md, []
    pages = []
    for k, m in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(all_md)
        pages.append((int(m.group(1)), m.group(3), all_md[m.start():end]))
    return all_md[:heads[0].start()], pages


def _cut_lines(text, size):
    """Slices of at most `size` chars, cut after a line break when there is one in the slice."""
    out = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size) + 1 or size
        out.append(text[:cut])
        text = text[cut:]
    return out + ([text] if text else [])


def split_parts(dest, all_md, tokens):
    """Write parts/all-001.md ... with at most `tokens` estimated tokens each (CHARS_PER_TOKEN chars per
    token), plus parts/contents.md (which pages are in which part). A page stays whole when it fits in
    a part; a page larger than a part is cut at line breaks and marked "(continued)".
    Returns [(file name, first page, last page, chars)]."""
    folder = os.path.join(dest, "parts")
    os.makedirs(folder, exist_ok=True)
    for old in os.listdir(folder):
        if re.fullmatch(r"all-\d{3,}\.md|contents\.md", old):
            os.remove(os.path.join(folder, old))
    header, pages = _pages_of(all_md)
    room = tokens * CHARS_PER_TOKEN - PART_HEAD_ROOM
    pieces = []                      # (page number, title, text)
    for n, title, text in pages:
        if len(text) <= room:
            pieces.append((n, title, text))
            continue
        for k, s in enumerate(_cut_lines(text, room - 120)):
            pieces.append((n, title, s if k == 0 else "\n\n# [%d] %s (continued)\n\n%s" % (n, title[:60], s)))
    groups, cur, size = [], [], 0
    for p in pieces:
        if cur and size + len(p[2]) > room:
            groups.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += len(p[2])
    if cur:
        groups.append(cur)
    total, made, contents = len(groups), [], []
    width = max(3, len(str(total)))
    src = re.sub(r"^<!--|-->$", "", header.strip()).strip()[:120]
    for g, grp in enumerate(groups, 1):
        name = "all-%0*d.md" % (width, g)
        body = "".join(p[2] for p in grp)
        head = "<!-- part %d/%d - pages %d-%d - ~%s tokens - %s -->\n" % (
            g, total, grp[0][0], grp[-1][0], "{:,}".format(len(body) // CHARS_PER_TOKEN), src)
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(head + body)
        made.append((name, grp[0][0], grp[-1][0], len(head) + len(body)))
        titles = []
        for p in grp:
            if not titles or titles[-1] != p[1]:
                titles.append(p[1])
        contents.append("- `%s` (pages %d-%d, ~%s tokens): %s" % (
            name, grp[0][0], grp[-1][0], "{:,}".format(len(body) // CHARS_PER_TOKEN), "; ".join(titles)))
    with open(os.path.join(folder, "contents.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# Parts of all.md, at most %s tokens each (estimated as chars/%d)\n\n%s\n"
                % ("{:,}".format(tokens), CHARS_PER_TOKEN, "\n".join(contents)))
    return made


def _print_split(made, tokens, chars):
    big = max((m[3] for m in made), default=0)
    print("  split: %d parts of at most %s tokens in parts/ (all.md ~%s tokens, largest part ~%s; "
          "see parts/contents.md)" % (len(made), "{:,}".format(tokens), "{:,}".format(chars // CHARS_PER_TOKEN),
                                      "{:,}".format(big // CHARS_PER_TOKEN)))


def _undo_git_bash(prefix):
    """Git Bash turns the argument "/docs/en/" into "C:/Program Files/Git/docs/en/". Ask its own cygpath for the original."""
    try:
        r = subprocess.run(["cygpath", "-u", prefix], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    path = r.stdout.decode("utf-8", "replace").strip()
    # "/c/..." is a real Windows folder that somebody typed, not a converted site path
    return path if r.returncode == 0 and re.match(r"/(?![A-Za-z]/)", path) else None


def main(argv=None, fetcher_class=Fetcher):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--url", help="page or site: llms.txt, llms-full.txt, sitemap.xml or same-path links")
    g.add_argument("--list", help="file with one URL per line (# starts a comment)")
    g.add_argument("--repo", help="GitHub owner/name")
    g.add_argument("--split-only", metavar="FOLDER", help="no download: split FOLDER/all.md (needs --split-tokens)")
    ap.add_argument("--split-tokens", type=int, metavar="N",
                    help="also write parts/all-001.md ... of at most ~N tokens each (chars/%d), for agents "
                         "or chat uploads with a context limit" % CHARS_PER_TOKEN)
    ap.add_argument("--prefix", help="path that limits index and crawl (default: the folder of the URL)")
    ap.add_argument("--depth", type=int, help="link hops to follow from discovered pages (default: 0 with an index, 2 without, 0 with --list)")
    ap.add_argument("--connections", type=int, default=8)
    ap.add_argument("--retries", type=int, default=4, help="per URL, on 429/5xx/network error")
    ap.add_argument("--backoff", type=float, default=1.0, help="base retry wait, doubles each attempt (s)")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--max-pages", type=int, default=3000)
    ap.add_argument("--commits", type=int, default=30)
    ap.add_argument("--issues", type=int, default=30)
    ap.add_argument("--out", help="output folder (default ./docs_fetch/<domain>_<YYYY-MM-DD>)")
    ap.add_argument("--user-agent", help="User-Agent header for every request (default: desktop Chrome)")
    ap.add_argument("--ignore-robots", action="store_true", help="ignore robots.txt (only with the site owner's OK)")
    a = ap.parse_args(argv)
    if not (a.url or a.list or a.repo or a.split_only):
        ap.print_usage()
        return 3
    if a.split_tokens is not None and a.split_tokens < MIN_SPLIT_TOKENS:
        print("--split-tokens must be at least %d" % MIN_SPLIT_TOKENS)
        return 3
    if a.max_pages < 1:
        print("--max-pages must be at least 1")
        return 3
    if a.split_only:
        if not a.split_tokens:
            print("--split-only needs --split-tokens N")
            return 3
        try:
            with open(os.path.join(a.split_only, "all.md"), encoding="utf-8") as f:
                all_md = f.read()
        except OSError as e:
            print("cannot read all.md: %s" % e)
            return 3
        made = split_parts(a.split_only, all_md, a.split_tokens)
        _print_split(made, a.split_tokens, len(all_md))
        return 0 if made else 2
    if a.prefix and re.match(r"^[A-Za-z]:[\\/]", a.prefix):
        original = _undo_git_bash(a.prefix)
        if original is None:
            print("--prefix must be a path on the site, such as /docs/en/, not a Windows path (%s). If Git Bash "
                  "converted it, run with MSYS_NO_PATHCONV=1 in front." % a.prefix)
            return 3
        a.prefix = original
    t0 = time.monotonic()
    b = fetcher_class(a.connections, a.retries, a.backoff, a.timeout, robots=not a.ignore_robots,
                      user_agent=a.user_agent)
    log, meta, today = [], {}, dt.date.today().isoformat()
    if a.repo:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo):
            print("--repo must be owner/name")
            return 3
        owner, name = a.repo.split("/")
        domain = "github.com_%s_%s" % (owner, name)
        results = fetch_repo(b, owner, name, a.commits, a.issues, log)
        target = "https://github.com/%s" % a.repo
    elif a.list:
        try:
            with open(a.list, encoding="utf-8-sig") as f:
                lines = f.read().splitlines()
        except OSError as e:
            print("cannot read the list: %s" % e)
            return 3
        seeds = []
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(("http://", "https://")):
                seeds.append(line)
            else:
                print("  skipped: %s" % line)
        if not seeds:
            print("0 pages, 0 failed, 0 chars, %.1f seconds" % (time.monotonic() - t0))
            return 2
        scopes = [(urllib.parse.urlsplit(u).netloc.lower(), a.prefix or _dir(urllib.parse.urlsplit(u).path))
                  for u in seeds]
        domain = collections.Counter(urllib.parse.urlsplit(u).netloc.lower() for u in seeds).most_common(1)[0][0]
        results = crawl(b, seeds, scopes, a.depth or 0, a.max_pages, {})
        log.append("list: %d URLs, depth %d" % (len(seeds), a.depth or 0))
        target = a.list
    else:
        u = a.url if re.match(r"https?://", a.url) else "https://" + a.url
        p = urllib.parse.urlsplit(u)
        prefix = a.prefix or _dir(p.path)
        prefix = "/" + prefix.strip("/") + "/" if prefix.strip("/") else "/"
        domain = p.netloc.lower()
        # A relocated entry page can put the entire documentation outside the inferred scope.
        # Probe only automatic scopes; a slash-only redirect within scope keeps today's prefix.
        if a.prefix is None:
            b.prepare_robots([u])
            if b.allowed(u):
                start = b.get(u, accept=ACCEPT_PAGE, retries=1)
                if start.ok and not _in_scope(start.url, [(domain, prefix)]):
                    log.append("start page redirects to %s" % start.url)
                    u = start.url
                    p = urllib.parse.urlsplit(u)
                    domain, prefix = p.netloc.lower(), _dir(p.path)
        urls, meta = discover(b, u, prefix, log)
        if urls:
            seeds = _cap_seeds(u, urls, a.max_pages, log)
            idx_depth = 0 if a.depth is None else a.depth
            results = crawl(b, seeds, [(domain, prefix)], idx_depth, a.max_pages, meta.get("sitemap_lastmod", {}))
            if a.depth is None:
                def _link_key(link):
                    lp = urllib.parse.urlsplit(link)
                    lpath = lp.path
                    for ext in (".md", ".html"):
                        if lpath.endswith(ext):
                            lpath = lpath[:-len(ext)]
                            break
                    lpath = lpath.rstrip("/")
                    if lpath.endswith("/index"):
                        lpath = lpath[:-6]
                    return (lp.netloc.lower(), lpath or "/", lp.query)

                fetched = {_link_key(r["url"]) for r in results}
                missing = {
                    _link_key(link)
                    for r in results
                    if r.get("status") == "ok"
                    for link in r.get("links", [])
                    if _is_page(link) and _in_scope(link, [(domain, prefix)])
                } - fetched
                if missing:
                    n = len(missing)
                    idx_label = meta.get("index") or "index"
                    noun = "page is" if n == 1 else "pages are"
                    pron = "it" if n == 1 else "them"
                    log.append("%d linked %s not in %s; --depth 1 downloads %s" % (n, noun, idx_label, pron))
        else:
            depth = 2 if a.depth is None else a.depth
            log.append("links from %s down to depth %d" % (prefix, depth))
            results = crawl(b, [u], [(domain, prefix)], depth, a.max_pages, {})
        target = u
    dest = a.out or os.path.join("docs_fetch", "%s_%s" % (re.sub(r"[^\w.\-]+", "_", domain), today))
    ok = [r for r in results if r.get("status") == "ok"]
    failed = [r for r in results if r.get("status") == "failed"]
    blocked = [r for r in results if r.get("status") == "robots"]
    secs = time.monotonic() - t0
    header = ("<!-- docs_fetch %s - %s - %s - %d pages - discovery: %s -->\n"
              % (today, target, dt.datetime.now().strftime("%H:%M"), len(ok), " - ".join(log) or "-"))
    made = []
    if results:
        write(dest, results, meta, header)
        if a.split_tokens and ok:
            with open(os.path.join(dest, "all.md"), encoding="utf-8") as f:
                made = split_parts(dest, f.read(), a.split_tokens)
    chars = sum(len(r.get("text", "")) for r in ok)
    print("docs_fetch - %s" % target)
    for line in log:
        print("  discovery: %s" % line)
    print("  output: %s  (%d HTTP requests, %d connections)" % (dest, b.requests, b.connections))
    for r in failed[:20]:
        print("  failed: %s [%s]" % (r["url"], r.get("error") or r.get("http")))
    if made:
        _print_split(made, a.split_tokens, chars)
    which = ""
    if failed:
        lst = ", ".join("%s [%s]" % (r["url"], r.get("error") or r.get("http")) for r in failed[:20])
        which = " (%s%s)" % (lst, ", ... +%d in index.json" % (len(failed) - 20) if len(failed) > 20 else "")
    extra = ", %d blocked by robots.txt" % len(blocked) if blocked else ""
    print("%d pages, %d failed%s, {:,} chars, %.1f seconds%s".format(chars)
          % (len(ok), len(failed), which, secs, extra))
    if not ok:
        return 2
    return 1 if failed else 0


def cli():
    """Console-script entry point (`docs-fetch`): UTF-8 stdout, then main()'s exit code."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())


if __name__ == "__main__":
    cli()
