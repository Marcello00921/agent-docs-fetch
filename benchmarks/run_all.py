"""Run both tools on the three sites, N rounds, swapping who goes first. Times the whole process."""
import json, os, subprocess, sys, time
from pathlib import Path

PY, TOOL, OUT, ROUNDS = sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve(), int(sys.argv[4])
HERE = Path(__file__).resolve().parent
SWIFT = "https://docs.swift.org/latest/documentation/the-swift-programming-language/"
SITES = {
    "uv": ("https://docs.astral.sh/uv/", "https://docs.astral.sh/uv/"),
    "flask": ("https://flask.palletsprojects.com/en/stable/", "https://flask.palletsprojects.com/en/stable/"),
    "swift": (SWIFT, SWIFT),
}


def command(tool, site, out):
    start, prefix = SITES[site]
    if tool == "docs-fetch":
        return [PY, TOOL, "--url", start, "--out", str(out)]
    flags = {"crawl4ai-idle": ["--wait-idle"], "crawl4ai-http": ["--http"]}.get(tool, [])
    return [PY, str(HERE / "run_crawl4ai.py"), start, prefix, str(out), *flags]


tools = sys.argv[5].split(",")
sites = sys.argv[6].split(",") if len(sys.argv) > 6 else list(SITES)
log = OUT / "times.jsonl"
for n in range(1, ROUNDS + 1):
    for site in sites:
        for tool in (tools if n % 2 else tools[::-1]):
            out = OUT / f"{tool}_{site}_{n}"
            t = time.perf_counter()
            r = subprocess.run(command(tool, site, out), capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
            row = {"tool": tool, "site": site, "round": n, "seconds": round(time.perf_counter() - t, 1), "rc": r.returncode,
                   "last": (r.stdout.strip().splitlines() or [""])[-1][:300], "err": r.stderr[-300:] if r.returncode else ""}
            with log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(row, flush=True)
            time.sleep(5)
