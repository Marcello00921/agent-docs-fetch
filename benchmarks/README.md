# docs-fetch and Crawl4AI on the same three docs sites

The numbers in the main README come from these scripts, run on 1 Jan 2027.

## What was compared

- **docs-fetch** 0.1.8 and one later fix (commit `b6b74b8`), default settings: `docs-fetch --url <start page>`.
- **[Crawl4AI](https://github.com/unclecode/crawl4ai) 0.9.7**, the most starred tool we found (89,693 stars that day)
  that is free, runs on your own machine without an API key and turns a whole site into Markdown.
  It crawled with `BFSDeepCrawlStrategy` under the same address prefix, with 8 pages at a time, as docs-fetch does.
  We tried its modes first and kept the best one per site: no browser (`AsyncHTTPCrawlerStrategy`) for uv and
  Flask, where it lost no more text than the browser mode and was faster; the browser with
  `wait_until="networkidle"` for Swift, where the browser's default wait found almost nothing.

The sites were chosen before measuring, one for each way a docs site can be built: with an `llms.txt` (uv), plain
HTML without one (Flask), and text that only appears with JavaScript (The Swift Programming Language).

## How it was measured

- **Time**: the whole process, start to exit, median of 3 runs. The tools took turns going first. The machine was
  a desktop in Brazil with other work running (CPU 72% busy at the start, 30% at the end), so read the times as rough.
- **Pages missing**: against a list that neither tool makes: the site's `sitemap.xml` (uv), the Sphinx `objects.inv`
  (Flask), and the files of the book's own repository (Swift). A page saved without its text counts as missing.
- **Text lost**: every run of 4 words in the main text of the page, as read by a separate browser, that is not in
  the same page of the output. Missing pages count as lost. Values under 1% are at the floor of the method: most of
  that is addresses and HTML samples that the comparison itself strips.
- **Controls** (`score.py data --check`): the reference against itself must lose at most 1%, half of each page about
  50%, and the wrong page over 85%.

Not measured: memory, sites behind a login, sites that block robots, and how well an agent answers with each output.

## Run it again

```sh
pip install crawl4ai==0.9.7
python -m playwright install chromium
mkdir data
python benchmarks/reference.py data
python benchmarks/score.py data --check
python benchmarks/run_all.py python docs_fetch.py data 3 docs-fetch,crawl4ai-http uv,flask
python benchmarks/run_all.py python docs_fetch.py data 3 docs-fetch,crawl4ai-idle swift
python benchmarks/score.py data
```

Sites change, so the numbers will move. [`results.json`](results.json) has every run, with the addresses of the
missing pages.
