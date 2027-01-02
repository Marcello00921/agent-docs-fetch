# agent-docs-fetch

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

`docs-fetch` downloads a docs site, one section of it, or the docs of a GitHub repository to your
disk as Markdown: one file per page, plus **one file with everything**. Your coding agent (Claude
Code, Codex or any other) then searches and reads local files.

Why: agents usually read documentation one web page per tool call. That is slow, and it is easy to
miss a page. Here one command gets the pages in parallel and lists any that failed.

One Python file, standard library only, Python 3.8+. No API key. It does not run JavaScript (see
[Limitations](#limitations)).

Guides: [Claude Code WebFetch errors](https://marcellozamproni.com/claude-code-webfetch-errors/)
("Unable to verify domain is safe", 403, wildcard rules) and
["File content exceeds maximum allowed tokens (25000)"](https://marcellozamproni.com/claude-code-file-content-exceeds-maximum-tokens/)
(read a big file, such as a fetched docs dump, in pages or by search).

## Compared with Crawl4AI

[Crawl4AI](https://github.com/unclecode/crawl4ai) is the most starred free tool we found that does this job on your
own machine, without an API key. Same three sites, 1 Jan 2027, median time of 3 runs:

| docs site | tool | time | pages missing | text lost |
|---|---|---|---|---|
| uv (has an `llms.txt`) | docs-fetch | **3.0 s** | 28 of 84 | 14% |
| uv | Crawl4AI | 14 s | **0 of 84** | **under 1%** |
| Flask (plain HTML) | docs-fetch | **5.2 s** | 2 of 76 | under 1% |
| Flask | Crawl4AI | 11 s | 2 of 76 | under 1% |
| Swift book (text needs JavaScript) | docs-fetch | 3.5 s | 43 of 43 | 100% |
| Swift book | Crawl4AI | 54 s | **0 of 43** | **under 1%** |

- **Use docs-fetch** when the docs are plain HTML or Markdown: the same Flask text in half the time, with no browser
  and nothing to install besides Python.
- **Use Crawl4AI** when the docs need JavaScript. In the run above, docs-fetch saved empty pages and exited 0.
  Empty HTML pages with an external script now count as failed; check `chars` in `index.json` for partial pages.
- **On uv the benchmark missed pages** (measured before sitemap supplementing): `llms.txt` lists 56 pages while the
  site's sitemap lists 84. Discovery now also downloads in-scope sitemap pages that `llms.txt` leaves out.

How it was measured, the scripts and every run: [`benchmarks/`](benchmarks/README.md).

## Install

Pick one: the command line tool, or the [agent skill](#as-an-agent-skill), which lets your agent run
the tool by itself.

### As a command

Straight from GitHub, no clone needed:

```sh
pip install git+https://github.com/Marcello00921/agent-docs-fetch.git
docs-fetch --help
```

If your system has no `pip`, or refuses to install outside a virtual environment, and you have
[uv](https://docs.astral.sh/uv/), run it without installing. Put your options after `docs-fetch`:

```sh
uvx --from git+https://github.com/Marcello00921/agent-docs-fetch.git docs-fetch --help
```

From a clone of this repository: `pip install .`

Or install nothing: copy `docs_fetch.py` anywhere and run `python docs_fetch.py ...`.

### As an agent skill

A skill is a folder with instructions (`SKILL.md`) that the agent loads when a task needs them. For
Claude Code, Codex, Cursor, OpenCode and other agents that support skills, run this in your project
folder (it needs Node.js):

```sh
npx skills add Marcello00921/agent-docs-fetch --skill fetch-docs
```

Then ask in plain words: *"read all the uv guides and tell me how to cache in CI"*. The skill
carries its own copy of the script, so there is no `pip install`, but Python 3.8+ must be installed.
Without Node.js, copy the folder [`skills/fetch-docs`](https://github.com/Marcello00921/agent-docs-fetch/tree/main/skills/fetch-docs) into your agent's skills
folder (`~/.claude/skills/` in Claude Code).

What to expect, from two small tests on 25 Dec 2026 with Claude Code (Haiku) and a slightly earlier
text of the skill:

| question | runs | median with the skill | median without it |
|---|---|---|---|
| version notes on every page of the Click docs (HTML only) | 5 + 5 | 19 s | 67 s |
| environment variables in all the uv guides | 3 + 3 | 26 s | 40 s |

All 16 answers were complete and correct, with or without the skill: it saved time, it did not make the
answers better. In one of the three uv runs the agent had the skill and did not use it.

## Use

```sh
# a whole docs site (this one lists its pages in llms.txt)
docs-fetch --url https://docs.astral.sh/uv/getting-started/ --prefix /uv/

# one section of a site: only pages under --prefix are kept
docs-fetch --url https://requests.readthedocs.io/en/latest/

# a GitHub repository: metadata, file tree, recent commits, issues and PRs, README, LICENSE, docs/
docs-fetch --repo pallets/click

# your own list of URLs, following links one hop
docs-fetch --list urls.txt --depth 1

# docs too big for one context window: also write parts of at most ~150k tokens each
docs-fetch --url https://docs.python.org/3/library/asyncio-task.html --split-tokens 150000

# split a snapshot you already have, without downloading again
docs-fetch --split-only docs_fetch/docs.python.org_2026-12-19 --split-tokens 150000
```

Output goes to `./docs_fetch/<domain>_<YYYY-MM-DD>/` (or `--out <folder>`):

| file | content |
|---|---|
| `all.md` | every page, each with a header: title, URL, date, size |
| `pages/` | one `.md` per page |
| `index.json` | per page: url, title, chars, date, status, HTTP code, source, attempts, error |
| `parts/` | only with `--split-tokens N`: `all-001.md`, `all-002.md`, ... of at most ~N tokens each, and `contents.md` (which pages are in which part) |
| `llms.txt` / `sitemap_urls.txt` | the index that was used |

A download ends with the line `N pages, M failed (which), X chars, T seconds`, plus
`K blocked by robots.txt` when the site disallows some pages.
Exit codes: `0` no page failed, `1` some pages failed (listed), `2` no page downloaded,
`3` usage error. Pages blocked by `robots.txt` do not count as failed.

### Measured runs

Fetched on 17 Dec 2026 from a home connection in Brazil, default settings (8 connections):

| command | how pages were found | pages | `all.md` | time |
|---|---|---|---|---|
| `--url https://docs.astral.sh/uv/getting-started/ --prefix /uv/` | `llms.txt` | 56 | 1.4 MB | 2.4 s |
| `--url https://www.python-httpx.org/` | `sitemap.xml` | 23 | 148 KB | 2.5 s |
| `--url https://requests.readthedocs.io/en/latest/` | links, depth 2 | 15 | 336 KB | 2.0 s |
| `--url https://click.palletsprojects.com/en/stable/` | links, depth 2 | 39 | 708 KB | 4.1 s |
| `--repo pallets/click` | GitHub API | 45 | 336 KB | 3.1 s |

An earlier run of the full Claude Code docs (`/docs/en/`, 206 pages, 10.8 M chars) took 5.8 s
with 8 connections and 38.6 s with `--connections 1`.

## With Codex

Codex reads `AGENTS.md` from the repository root before it starts. Fetch the docs once, then
point to the file:

```sh
docs-fetch --url https://docs.astral.sh/uv/getting-started/ --prefix /uv/ --out .docs/uv
```

```markdown
<!-- AGENTS.md -->
## Library docs
- uv: the full documentation is in `.docs/uv/all.md` (fetched with docs-fetch).
  Read it with your file tools before answering questions about uv or changing
  `pyproject.toml`. Do not browse the uv website for pages that are already there.
```

Add `.docs/` to `.gitignore` if you do not want the snapshot in the repository.

## With Claude Code

Same idea, in `CLAUDE.md`. Do not import the file with `@`: a 1 MB file would load into every
session. Name the path, so the agent reads only what it needs:

```markdown
<!-- CLAUDE.md -->
- Library docs: `.docs/uv/all.md` (one file, every page with its URL). Grep or Read it before
  fetching pages from the web.
```

## When all.md does not fit in a context window

A large site does not fit in one window: the Python standard library docs come out as one
`all.md` of 7.3 M characters, about 1.8 M tokens. `--split-tokens N` also writes `parts/`:

- each `all-NNN.md` has at most ~N tokens, so you can upload one part to a chat, or hand one part
  to an agent with a smaller window;
- a page stays whole when it fits in a part; a page larger than a part is cut at line breaks
  and the next slice starts with `# [n] <title> (continued)`;
- `parts/contents.md` lists the page titles in each part, so an agent reads the index first and
  opens only the part it needs;
- `all.md` is still written, unchanged, and parts left over from an earlier run are removed.

Measured on 19 Dec 2026 with the 286-page docs.python.org snapshot (`--url https://docs.python.org/3/library/asyncio-task.html`, links 2 hops under `/3/library/`): `--split-only ... --split-tokens 150000`
wrote 14 parts, the largest ~149 k tokens, in under a second, and the parts joined back give `all.md`
byte for byte (page headers aside).

For Claude Code, a part can also be sized for one Read call: Read stops at a per-call limit
("File content (28375 tokens) exceeds maximum allowed tokens (25000)", see
[anthropics/claude-code#4002](https://github.com/anthropics/claude-code/issues/4002)), so
`--split-tokens 20000` aims for parts the agent can read in one call, and `parts/contents.md` tells
it which one to open (the docs.python.org snapshot gives 116 parts, the largest ~20 k by the estimate
below; if Read still refuses a part of code-heavy docs, go lower).

Tokens are estimated as characters / 4, which is close for English prose. Code, tables and
non-English text use more tokens per character, so leave a margin: ask for 150000 when the
window is 200 k.

## How it finds the pages

1. **`llms.txt`** in the URL's folder or any parent folder; without it, **`llms-full.txt`**.
   Only links under `--prefix` are kept. The default prefix is the folder of the URL. When an
   `llms.txt` (or `llms-full.txt`) is used, **`sitemap.xml`** is also checked and in-scope pages
   listed only there are downloaded too, after one `discovery:` line with their count (`--max-pages`
   still caps the combined list).
2. **`sitemap.xml`**, including sitemaps listed in `robots.txt` and one level of sitemap index.
   `lastmod` becomes the page date. A sitemap that lists only the start page (Read the Docs
   does this) does not count as an index.
3. With no index that covers the prefix, it **follows links** inside the same path prefix, up to
   `--depth` hops (default 2). With an index, default `--depth` is 0; unindexed in-scope links are
   counted in the discovery log and passing `--depth 1` (or higher) downloads them too.

For each page it takes **Markdown when the site offers it**: a `.md` URL, `Accept: text/markdown`,
or the `.md` suffix many doc hosts serve. After 3 misses on a host it stops trying `.md`.
Some sites answer 404 to a Markdown request for a page that opens in a browser (on 27 Dec 2026,
`docs.temporal.io/develop/go/llms.txt`): such a page is asked for once more the way a browser does.
Otherwise the HTML becomes text from `<article>`/`<main>`: scripts, styles, nav and footer are
dropped, and so are sidebars and bars marked with ARIA roles (`navigation`, `search`, `contentinfo`,
as Sphinx themes do) and the "link to this heading" anchors (`¶`); images keep their alt text, code
blocks keep their indentation. Data tables become Markdown tables, one line per row.

`--repo owner/name` uses the GitHub API and raw.githubusercontent.com. Without a token the API
allows 60 requests per hour and repo mode spends 4. `GITHUB_TOKEN` or `GH_TOKEN` is used if set.

## Polite by default

- about 8 parallel connections (`--connections`);
- retries with exponential backoff on 429, 5xx and network errors (`--retries`, `--backoff`);
  `Retry-After` is honored and a 429 pauses the whole host, not one request;
- 404 is never retried;
- `robots.txt` is respected when crawling (`--ignore-robots` only with the site owner's OK);
- one thing to know: requests carry a desktop Chrome `User-Agent`, not the name of this tool.
  Pass `--user-agent "acme-docs/1.0"` to send your own instead; it applies to every request of
  the run, including `robots.txt`, `llms.txt` and sitemaps.

## Limitations

- **No JavaScript.** Docs that render their text in the browser (some single-page apps) may come out
  as navigation only. Empty extracted HTML with an external script is reported as `needs JavaScript`.
  Look at the `chars` column in `index.json` for partial pages.
- **Link crawling is shallow by design.** Without `llms.txt` or a useful sitemap it follows links
  2 hops from the start page; a deep site needs `--depth 3` or a `--list`.
- **HTML to text is heuristic.** The first row of a table is taken as its header, and tables with
  code blocks, headings or other tables inside are not converted to Markdown tables.
- **A snapshot, not a mirror.** It does not refresh by itself; re-run it when the docs change. Use a
  new `--out` folder for that: a second run into the same folder leaves old files in `pages/`.
- **Repo mode reads issue and PR bodies, not their comments**, and only `docs/` plus root files,
  not the source code.
- **Pages behind a login are out of scope.** The tool sends no cookies.
- Git Bash on Windows rewrites a `--prefix` like `/docs/en/` into a Windows path. The tool turns it
  back; if it cannot, it says so and asks you to run with `MSYS_NO_PATHCONV=1`.

## Tests

```sh
pip install -e ".[test]"
python -m pytest -q
```

The suite runs against a local fake HTTP server, with no network, in about 10 seconds. It covers
`llms.txt`, prefix scoping, parallelism (peak connections and wall time), 429 retry, 500 and 404,
exit codes and the summary line, front matter, HTML cleanup, crawl depth, `robots.txt`, sitemap
`lastmod`, the start-page-only sitemap, `Accept: text/markdown` and pages that refuse it, repo mode, `--split-tokens`
(every part within the limit, no text lost, stale parts removed) and usage errors.
Negative controls turn off retry, the browser retry, parallelism and `robots.txt` and confirm the same checks catch
it. CI runs it on Linux, Windows and macOS.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

MIT, see [LICENSE](LICENSE).
