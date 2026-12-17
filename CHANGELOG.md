# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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
