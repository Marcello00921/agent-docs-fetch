# agent-docs-fetch

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Coding agents read documentation one web page per tool call: slow, and they stop after a few
pages. `docs-fetch` downloads a whole docs site, one section of it, or a GitHub repository into
**one local Markdown file**, so the agent (Codex, Claude Code or any other) reads it end to end
from disk.

One Python file, standard library only, Python 3.8+.

## Install

Straight from GitHub, no clone needed:

```sh
pip install git+https://github.com/Marcello00921/agent-docs-fetch.git
docs-fetch --help
```

From a clone of this repository: `pip install .`

Or install nothing: copy `docs_fetch.py` anywhere and run `python docs_fetch.py ...`.

## Use

```sh
# a whole docs site (found through its llms.txt)
docs-fetch --url https://docs.astral.sh/uv/getting-started/ --prefix /uv/

# one section of a site: only pages under --prefix are kept
docs-fetch --url https://requests.readthedocs.io/en/latest/

# a GitHub repository: metadata, file tree, recent commits, issues and PRs, README, LICENSE, docs/
docs-fetch --repo pallets/click

# your own list of URLs, following links one hop
docs-fetch --list urls.txt --depth 1
```

Output goes to `./docs_fetch/<domain>_<YYYY-MM-DD>/` (or `--out <folder>`):

| file | content |
|---|---|
| `all.md` | every page, each with a header: title, URL, date, size |
| `pages/` | one `.md` per page |
| `index.json` | per page: url, title, chars, date, status, HTTP code, source, attempts, error |
| `llms.txt` / `sitemap_urls.txt` | the index that was used |

The last line printed is always `N pages, M failed (which), X chars, T seconds`.
Exit codes: `0` everything downloaded, `1` some pages failed (listed), `2` nothing found,
`3` usage error.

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

## How it finds the pages

1. **`llms.txt`** in the URL's folder or any parent folder; without it, **`llms-full.txt`**.
   Only links under `--prefix` are kept. The default prefix is the folder of the URL.
2. **`sitemap.xml`**, including sitemaps listed in `robots.txt` and one level of sitemap index.
   `lastmod` becomes the page date. A sitemap that lists only the start page (Read the Docs
   does this) does not count as an index.
3. With no index that covers the prefix, it **follows links** inside the same path prefix, up to
   `--depth` hops (default 2).

For each page it takes **Markdown when the site offers it**: a `.md` URL, `Accept: text/markdown`,
or the `.md` suffix many doc hosts serve. After 3 misses on a host it stops trying `.md`.
Otherwise the HTML becomes text from `<article>`/`<main>`: scripts, styles, nav and footer are
dropped, images keep their alt text, code blocks keep their indentation.

`--repo owner/name` uses the GitHub API and raw.githubusercontent.com. Without a token the API
allows 60 requests per hour and repo mode spends 4. `GITHUB_TOKEN` or `GH_TOKEN` is used if set.

## Polite by default

- about 8 parallel connections (`--connections`);
- retries with exponential backoff on 429, 5xx and network errors (`--retries`, `--backoff`);
  `Retry-After` is honored and a 429 pauses the whole host, not one request;
- 404 is never retried;
- `robots.txt` is respected when crawling (`--ignore-robots` only with the site owner's OK).

## Limitations

- **No JavaScript.** Docs that render their text in the browser (some single-page apps) come out
  empty or as navigation only. Look at the `chars` column in `index.json`.
- **Link crawling is shallow by design.** Without `llms.txt` or a useful sitemap it follows links
  2 hops from the start page; a deep site needs `--depth 3` or a `--list`.
- **HTML to text is heuristic.** Tables become `cell | cell` rows without a Markdown
  header line, and Sphinx headings keep their `¶` permalink sign.
- **A snapshot, not a mirror.** It does not refresh by itself; re-run it when the docs change.
- **Repo mode reads issue and PR bodies, not their comments**, and only `docs/` plus root files,
  not the source code.
- **Pages behind a login are out of scope.** The tool sends no cookies.
- On Windows Git Bash, a `--prefix` like `/docs/en/` is rewritten into a Windows path by MSYS.
  The tool detects this and asks you to run with `MSYS_NO_PATHCONV=1`.

## Tests

```sh
pip install -e ".[test]"
python -m pytest -q
```

The suite runs against a local fake HTTP server, with no network, in about 8 seconds. It covers
`llms.txt`, prefix scoping, parallelism (peak connections and wall time), 429 retry, 500 and 404,
exit codes and the summary line, front matter, HTML cleanup, crawl depth, `robots.txt`, sitemap
`lastmod`, the start-page-only sitemap, `Accept: text/markdown`, repo mode and usage errors.
Negative controls turn off retry, parallelism and `robots.txt` and confirm the same checks catch
it. CI runs it on Linux, Windows and macOS.

Written up in Portuguese for Brazilian developers: [Claude Code field guide (PT-BR)](https://guia.agrodocai.com.br/).
Related, in Portuguese: [Does Claude Code need an MCP server? Connecting GitHub, and when a plain file is enough](https://guia.agrodocai.com.br/claude-code-precisa-de-mcp-conectores/).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

MIT, see [LICENSE](LICENSE).
