# Contributing

Thanks for helping. The tool is one file, `docs_fetch.py`, with no dependencies outside the
Python standard library. Please keep it that way.

## Set up

Fork and clone the repository, then from its folder:

```sh
python -m pip install -e ".[test]"
python -m pytest -q
```

The tests run against a local fake HTTP server in `tests/test_docs_fetch.py`. They never touch
the network, so they must pass offline.

## A bug on a real site

Open an issue with the exact command, the last lines of output and, if you can, `index.json`.
Then reproduce the site's shape in the fake server (a new path in the `H` handler or in `CHAIN`)
and add a test that fails before your fix and passes after it.

## Pull requests

- One change per pull request, with a test.
- If you add a check, show it can fail: the suite has negative controls (`test_negative_control_*`)
  that turn a behavior off and confirm the same assertion catches it.
- Be polite to the sites: do not raise the default connection count, and do not bypass
  `robots.txt` by default.
- Add a line under `[Unreleased]` in `CHANGELOG.md`.
- If you change `docs_fetch.py`, copy it to `skills/fetch-docs/scripts/docs_fetch.py`. A test checks it.

## License

By contributing you agree that your contribution is licensed under the MIT License.
