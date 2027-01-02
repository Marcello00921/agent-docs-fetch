# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.9] - 2027-01-02

### Added
- README: a measured comparison with Crawl4AI on three docs sites, including the two we lose. Scripts and results in
  `benchmarks/`.

### Changed
- When `llms.txt` lists fewer pages than the sitemap, the pages that only the sitemap has are now downloaded too,
  with one `discovery:` line that says how many. On the uv docs this goes from 56 to 84 pages. Thanks to @uniplanck
  (#29). A page listed as `.md` in `llms.txt` and as `.html` in the sitemap is downloaded once. Thanks to @Valoux-sec (#36).
- When the start page redirects outside its own folder or domain, the run follows the new address and prints it. The
  Pydantic docs go from 1 page to 11. Thanks to @stoic312 (#38).

### Fixed
- A page that needs JavaScript and comes out empty now counts as failed (`needs JavaScript`) instead of being saved
  empty with exit code 0. Thanks to @Hardik-droid (#28).
- A code sample with `<article>` inside an attribute, such as a copy button, no longer makes the page come out empty.
  Thanks to @TPOALOS (#40).
- Links inside code samples and comments are no longer followed. On the Astro guides, 77 failed pages become 0.
  Thanks to @stoic312 (#37).
- Pages that only say "Redirecting" are replaced by the page they point to. Thanks to @AmiyaRabbit123 (#39).

## [0.1.8] - 2027-01-01

### Added
- `llms.txt` for this project, with a test that every link in it points to a file in the repository.

### Fixed
- `--list` now reports each skipped nonblank, noncomment line that lacks `http://` or `https://`; blank lines
  and comments stay silent, and summaries and exit codes are unchanged.
- Sitemap `<loc>` and `<lastmod>` values now support CDATA and surrounding spaces or line breaks;
  literal CDATA ampersands stay unchanged, while `&amp;` in normal XML text is decoded.
- A broken sitemap with thousands of tags that are never closed no longer stalls the run: 20,000 open `<url>`
  tags (100 KB) took 11 s and now take a few milliseconds. Well-formed sitemaps give the same pages.
- In Git Bash on Windows, `--prefix /uv/` (the first example of the README) stopped with an error, because
  Git Bash turns the argument into a Windows path. The tool now gets the original path back.
- A `Retry-After` header given as an HTTP date (instead of a number of seconds) was ignored
  and the retry went out after the normal backoff; the date is now waited for, with the
  same 60 second cap, and a date in the past means no wait.
- HTML ordered lists keep their step numbers, including nested lists and custom start values.
- `--max-pages` now caps indexed downloads (`llms.txt`, `llms-full.txt` and sitemaps) at N pages
  while keeping the `--url` page first and preserving index order, and logs a `discovery:` line
  with both counts when pages are left out.
- HTML `<base href>` is now honored for crawled and Markdown links, using the first base with an
  `href`; crawl scope still comes from `--url`. Commented, script-text, and custom-element
  lookalikes are ignored.

## [0.1.7] - 2026-12-28

### Added
- `--user-agent` to choose the `User-Agent` header sent with every request (default unchanged:
  desktop Chrome).

### Fixed
- Pages that declare `iso-8859-1`, `latin1` or `us-ascii` (in the header or a `<meta>` tag)
  lost their curly quotes and dashes to invisible control characters; those labels are now
  decoded as `windows-1252`, as browsers do. Other charsets, `iso-8859-15` included, are unchanged.
- HTML pages that declare their charset only in a `<meta>` tag (no charset in the
  `Content-Type` header) came out garbled; they are now decoded with the meta charset.
  A UTF-8 byte order mark, or a `<meta>` that says UTF-16, still means UTF-8.

## [0.1.6] - 2026-12-27

### Added
- `skills/fetch-docs`: the tool as an agent skill (`npx skills add Marcello00921/agent-docs-fetch`),
  with its own copy of the script. A test fails if the copy and `docs_fetch.py` differ.

### Fixed
- Pages that exist but answer 404 or 500 when Markdown is asked for came out as failed. They are now asked
  for once more with a browser's `Accept`; after 3 such retries without a hit on a host, it stops. On
  27 Dec 2026, 13 real addresses of this kind on 4 sites went from 0 to 13 downloaded, and
  `--url https://docs.temporal.io/develop/go/ --prefix /develop/go/` went from 1 page to 56, because the
  section's `llms.txt` is one of them.
- `--split-tokens` crashed on Python 3.8 (`str.removeprefix` needs 3.9), although 3.8 is supported.
  CI now also runs the suite on 3.8.
- README: exit code 0 means that no page failed, not that every page was downloaded (`robots.txt` can
  block some). It also says now that a second run into the same folder keeps old files in `pages/`, and
  that requests carry a Chrome `User-Agent`.

## [0.1.5] - 2026-12-22

### Fixed
- HTML tables came out as loose `cell | cell` lines, and a cell holding `<p>`, `<div>`, `<br>` or a list
  was spread over several lines, so an option lost its value (the parameter tables of the Python docs,
  for instance). Data tables are now Markdown tables, one line per row, with a header separator,
  `colspan`/`rowspan` padded and literal `|` escaped. On the tables of 20 real doc pages, rows kept whole
  went from 1024 to 1252 of 1255 with every word and code block unchanged. Tables with one column,
  nested tables, code blocks or headings in a cell stay as before.

## [0.1.4] - 2026-12-22

### Fixed
- List items written as `<li><p>text</p></li>` (Sphinx, Antora, GitHub Docs and others) came out as a
  lone `-` with the text on the next line; every list of the Python docs was affected. Marker and text
  now share the line. On 30 real doc pages the lone markers went from 177 to 0 with every word kept in
  the same order. Items that are empty or open with a heading or a nested list leave no marker behind.

## [0.1.3] - 2026-12-21

### Fixed
- Page chrome no longer ends up in the text of HTML pages: sidebars, top bars, search boxes and
  footers marked with ARIA roles (Sphinx themes use `<div role="navigation">`, not `<nav>`), heading
  anchors (`¶`, "Section titled ...") and the edit/feedback widgets of MkDocs Material. On 12 real
  doc pages from 6 generators the interface lines went from 186 to 3; the Python `json` page lost
  about 1,900 characters of navigation. Titles no longer end in `¶`.

## [0.1.2] - 2026-12-19

### Added
- `--split-tokens N` also writes `parts/all-001.md`, `all-002.md`, ... of at most ~N tokens each
  (estimated as characters / 4) and `parts/contents.md`, for docs that do not fit in one context
  window. Pages stay whole when they fit; a larger page is cut at line breaks and marked
  "(continued)". The docs.python.org snapshot (286 pages, ~1.8 M tokens) splits into 14 parts of at
  most ~149 k tokens with `--split-tokens 150000`.
- `--split-only FOLDER` splits an existing `all.md` without downloading again.

## [0.1.1] - 2026-12-19

### Fixed
- Links written without quotes (`<a href=/docs/x>`, valid HTML5 that minifiers such as Docusaurus emit)
  are now followed. Before, the crawl found no link on those pages and stopped at the start page
  (playwright.dev/python/docs/intro: 0 doc links found, now 45).
- The sitemap is also looked up in every parent directory of the start URL, so a site served under a
  base path (playwright.dev/python/ keeps it at /python/sitemap.xml) is read from its index:
  `--url https://playwright.dev/python/docs/intro` went from 1 page to 184.

### Changed
- README: one-line install straight from GitHub (`pip install git+https://...`), no clone needed.

## [0.1.0] - 2026-12-17

First packaged release.

### Added
- `pyproject.toml` with a `docs-fetch` command (`pip install .`), still standard library only.
- GitHub Actions workflow: the test suite on Linux, Windows and macOS, Python 3.9 and 3.13.
- `CONTRIBUTING.md`, issue templates and this changelog.

### Fixed
- A sitemap that lists only the start page (Read the Docs projects list just `/en/latest/`) no
  longer stops discovery at one page: the tool now follows the links under the prefix instead.

### Earlier, before packaging
- Index discovery through `llms.txt`, `llms-full.txt` and `sitemap.xml`, link crawling as a fallback.
- Markdown when the host serves it, HTML cleanup otherwise.
- `--repo owner/name` mode through the GitHub API.
- Parallel connections, retry with backoff, `Retry-After`, per-host pause on 429, `robots.txt`.
- A broken link is skipped instead of crashing the run.
