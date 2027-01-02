"""Build the reference: the page list of each site, and the main text of each page as a browser shows it."""
import asyncio, json, re, sys, urllib.request, zlib
from pathlib import Path
from playwright.async_api import async_playwright

UA = {"User-Agent": "Mozilla/5.0"}
SWIFT = "https://docs.swift.org/latest/documentation/the-swift-programming-language/"
FLASK = "https://flask.palletsprojects.com/en/stable/"


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()


def uv_pages():
    return re.findall(r"<loc>\s*(.*?)\s*</loc>", get("https://docs.astral.sh/uv/sitemap.xml").decode())


def flask_pages():
    inv = zlib.decompress(get(FLASK + "objects.inv").split(b"zlib.\n", 1)[1]).decode()
    out = []
    for line in inv.splitlines():
        m = re.match(r"(.+?) std:doc -?\d+ (\S*) ", line)
        if m:
            out.append(FLASK + m.group(2).replace("$", m.group(1)))
    return out


def swift_pages():
    tree = json.loads(get("https://data.jsdelivr.com/v1/packages/gh/swiftlang/swift-book@main?structure=flat"))
    names = [re.search(r"([^/]+)\.md$", t["name"]).group(1) for t in tree["files"]
             if t["name"].startswith("/TSPL.docc/") and t["name"].endswith(".md")]
    return [SWIFT if n == "The-Swift-Programming-Language" else SWIFT + n.lower() for n in names]


SITES = {"uv": (uv_pages, "article"), "flask": (flask_pages, "div.body"), "swift": (swift_pages, "main")}

# Text of the main element, hidden tabs included, with a space at every block boundary.
JS = """(sel) => {
  const root = document.querySelector(sel); if (!root) return null;
  const inline = new Set(['A','SPAN','CODE','EM','STRONG','B','I','U','S','SUB','SUP','KBD','SMALL','MARK','ABBR','WBR','VAR','SAMP','TT','DEL','INS','Q','CITE']);
  const drop = new Set(['SCRIPT','STYLE','NAV','BUTTON','SVG','svg','NOSCRIPT','TEMPLATE','FORM','INPUT','LABEL']);
  let out = '';
  const walk = n => { for (const c of n.childNodes) {
    if (c.nodeType === 3) out += c.data;
    else if (c.nodeType === 1 && !drop.has(c.tagName) && !c.classList.contains('headerlink') && !c.classList.contains('visuallyhidden')) {
      const gap = !inline.has(c.tagName); if (gap) out += '\\n'; walk(c); if (gap) out += '\\n'; } } };
  walk(root); return out; }"""


async def main(out):
    out = Path(out)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        for site, (pages, sel) in SITES.items():
            sem, rows = asyncio.Semaphore(4), {}

            async def one(url):
                async with sem:
                  for attempt in range(5):
                    page = await browser.new_page()
                    try:
                        r = await page.goto(url, wait_until="networkidle", timeout=60000)
                        text = await page.evaluate(JS, sel)
                        rows[url] = {"status": r.status, "final": page.url, "text": text}
                        if r.status == 200:
                            return
                    except Exception as e:
                        rows[url] = {"status": 0, "final": "", "text": None, "error": str(e)[:200]}
                    finally:
                        await page.close()
                    await asyncio.sleep(5 * (attempt + 1))

            await asyncio.gather(*(one(u) for u in pages()))
            (out / f"ref_{site}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            bad = {u: (r["status"], len(r["text"] or "")) for u, r in rows.items() if r["status"] != 200 or len(r["text"] or "") < 200}
            print(site, len(rows), "pages", sum(len(r["text"] or "") for r in rows.values()), "chars; short or bad:", bad)
        await browser.close()


asyncio.run(main(sys.argv[1]))
