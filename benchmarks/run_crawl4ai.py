"""Crawl4AI, whole site to one Markdown file per page: run_crawl4ai.py START PREFIX OUT [--wait-idle | --http]"""
import asyncio, json, sys
from pathlib import Path
from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
from crawl4ai.async_crawler_strategy import AsyncHTTPCrawlerStrategy
from crawl4ai.deep_crawling import BFSDeepCrawlStrategy
from crawl4ai.deep_crawling.filters import FilterChain, URLPatternFilter


async def main(start, prefix, out, *flags):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    extra = {"wait_until": "networkidle"} if "--wait-idle" in flags else {}
    config = CrawlerRunConfig(
        deep_crawl_strategy=BFSDeepCrawlStrategy(
            max_depth=5, max_pages=400, include_external=False,
            filter_chain=FilterChain([URLPatternFilter(patterns=[prefix + "*"])])),
        cache_mode=CacheMode.BYPASS, semaphore_count=8, verbose=False, **extra)
    how = ({"crawler_strategy": AsyncHTTPCrawlerStrategy()} if "--http" in flags
           else {"config": BrowserConfig(headless=True, verbose=False)})
    async with AsyncWebCrawler(**how) as crawler:
        results = await crawler.arun(url=start, config=config)
    index = []
    for n, r in enumerate(results):
        text = r.markdown.raw_markdown if r.success and r.markdown else ""
        name = f"{n:04d}.md"
        (out / name).write_text(text, encoding="utf-8")
        index.append({"url": r.url, "final": r.redirected_url, "ok": bool(r.success), "code": r.status_code, "file": name})
    (out / "index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    print(len(index), "pages,", sum(1 for i in index if not i["ok"]), "failed")


asyncio.run(main(*sys.argv[1:]))
