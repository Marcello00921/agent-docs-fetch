"""Score the saved outputs against the reference: pages missing and text lost. score.py DATA [--check]"""
import html, json, re, statistics, sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

DATA = Path(sys.argv[1])
SITES = ("uv", "flask", "swift")


def key(url):
    p = urlsplit(url)
    path = re.sub(r"(/index)?\.(html|md)$", "", unquote(p.path)).rstrip("/").lower()
    return p.netloc + re.sub(r"/index$", "", path)


TAGS = "a|abbr|b|blockquote|br|cite|code|dd|del|details|div|dl|dt|em|figure|h[1-6]|hr|i|img|ins|kbd|li|mark|ol|p|pre|q|s|samp|section|small|span|strong|sub|summary|sup|table|tbody|td|th|thead|tr|u|ul|var"


def plain(md):
    """Markdown to the text a reader sees: no link targets, HTML tags, list numbers or escapes."""
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)                                                          # images
    md = re.sub(r"\]\(\s*<?[^()\s]*(?:\([^()]*\)[^()\s]*)*>?(?:\s+\"[^\"]*\")?\s*\)", " ", md)       # link targets
    md = re.sub(r"<https?://[^<>\s]*>", " ", md)                                                           # autolinks
    md = re.sub(r"</?(?:%s)(?:\s[^<>]*)?/?>" % TAGS, " ", md, flags=re.I)                                  # inline HTML
    md = re.sub(r"(?m)^[\s>|]*\d+[.)]\s", " ", md)                                                         # list numbers
    return re.sub(r"\\([^\w\s])", r"\1", html.unescape(md))


def grams(text, n=4):
    w = re.findall(r"[^\W_]+", text.lower())
    return {tuple(w[i:i + n]) for i in range(max(1, len(w) - n + 1))} if w else set()


def pages(folder):
    """{page key: text} of one run, for either tool."""
    rows, out = json.loads((folder / "index.json").read_text(encoding="utf-8")), {}
    if isinstance(rows, dict):
        rows = rows.get("pages", [])
    for r in rows:
        name = r.get("file") or ""
        f = next((c for c in (folder / name, folder / "pages" / name) if name and c.is_file()), None)
        text = f.read_text(encoding="utf-8") if f else ""
        good = r.get("ok", r.get("status") == "ok")
        if not good:
            continue
        for u in {r["url"], r.get("final") or r["url"]}:
            if len(text) > len(out.get(key(u), "")):
                out[key(u)] = text
    return out


def score(ref, got):
    """Pages with no file, pages that lost over 90% of the text, and share of 4-word runs lost."""
    total = lost_all = total_got = lost_got = extra = size = 0
    missing, hollow = [], []
    for url, r in ref.items():
        want = grams(r["text"])
        have = got.get(key(url))
        total += len(want)
        if have is None:
            missing.append(url)
            lost_all += len(want)
            continue
        h = grams(plain(have))
        miss = len(want - h)
        lost_all += miss
        total_got += len(want)
        lost_got += miss
        extra += len(h - want)
        size += len(h)
        if miss > 0.9 * len(want):
            hollow.append(url)
    return {"ref_pages": len(ref), "missing": len(missing), "hollow": len(hollow), "lost_all_pct": round(100 * lost_all / total, 1),
            "lost_in_fetched_pct": round(100 * lost_got / total_got, 1) if total_got else None,
            "extra_pct": round(100 * extra / size, 1) if size else None, "missing_urls": missing, "hollow_urls": hollow}


def reference(site):
    return json.loads((DATA / f"ref_{site}.json").read_text(encoding="utf-8"))


if "--check" in sys.argv:
    ok = True
    for site in SITES:
        ref = reference(site)
        same = {key(u): r["text"] for u, r in ref.items()}
        half = {k: t[:len(t) // 2] for k, t in same.items()}
        ks = list(same)
        swapped = {k: same[ks[(i + 1) % len(ks)]] for i, k in enumerate(ks)}
        a, b, c = (score(ref, g)["lost_all_pct"] for g in (same, half, swapped))
        good = a <= 1 and 40 <= b <= 60 and c >= 85 and len(same) == len(ref)
        ok &= good
        print(f"{site}: same text {a}% lost, half {b}%, wrong page {c}% -> {'ok' if good else 'BAD'}")
    sys.exit(0 if ok else 1)

times = [json.loads(x) for x in (DATA / "times.jsonl").read_text(encoding="utf-8").splitlines()]
res = []
for site in SITES:
    for tool in sorted({t["tool"] for t in times}):
        rows = [t for t in times if t["site"] == site and t["tool"] == tool]
        if not rows:
            continue
        runs = [score(reference(site), pages(DATA / f"{tool}_{site}_{t['round']}")) if t["rc"] in (0, 1) else None for t in rows]
        res.append({"site": site, "tool": tool, "seconds": [t["seconds"] for t in rows],
                    "median_s": statistics.median(t["seconds"] for t in rows), "rc": [t["rc"] for t in rows], "runs": runs})
        r = [x for x in runs if x]
        print(site, tool, "s", res[-1]["seconds"], "rc", res[-1]["rc"], *[(k, [x[k] for x in r]) for k in ("ref_pages", "missing", "hollow", "lost_all_pct", "lost_in_fetched_pct", "extra_pct")])
(DATA / "results.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
