# hermes-crawl4ai

Crawl4AI web crawler and scraper plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent).

Turns web pages into LLM-ready markdown, extracts structured JSON with CSS
selectors, and batches many URLs — using the [Crawl4AI](https://github.com/unclecode/crawl4ai)
library with a local Playwright Chromium.

This project uses Crawl4AI (https://github.com/unclecode/crawl4ai) for web data extraction.

## Tools

| Tool | What it does |
|------|--------------|
| `crawl_url` | Clean markdown of one page (JS rendered, boilerplate pruned). Optional `output: screenshot\|pdf`, `css_selector`, `wait_for`. |
| `extract_json` | Structured extraction with a CSS schema, no LLM. `{"_base": ".quote", "text": ".text", "author": ".author"}` for lists. |
| `crawl_batch` | Up to 20 URLs at once via the memory-adaptive dispatcher; per-page markdown truncation. |

## Why a sidecar venv

crawl4ai 0.9.x pins `snowballstemmer~=2.2`; Hermes core pins `snowballstemmer==3.2.1`
on Python 3.14. The two cannot coexist in Hermes' shared PM environment, and
plugin `[tool.uv]` overrides are not permitted there. So the plugin declares
`python_runtime: external` and **no** Python dependencies: every crawl runs in
a dedicated venv via `bridge.py` (subprocess, JSON over stdio). crawl4ai's
heavy stack (Playwright, litellm, stealth) stays out of Hermes entirely.

(crawl4ai only calls `stemWord()`, which exists in both 2.x and 3.x — the pin
is stale, not a real incompatibility — but isolating the dependency tree is
the robust architecture regardless.)

## Setup (once)

```bash
# 1. sidecar venv with crawl4ai
uv venv ~/.hermes/crawl4ai-venv
uv pip install --python ~/.hermes/crawl4ai-venv/bin/python crawl4ai
~/.hermes/crawl4ai-venv/bin/crawl4ai-setup   # installs Playwright Chromium

# 2. install the plugin
hermes plugins install https://github.com/soggywhale/hermes-crawl4ai
hermes plugins enable crawl4ai

# 3. verify
hermes crawl4ai
```

Use a different venv: set `CRAWL4AI_VENV=/path/to/venv` (in `~/.hermes/.env`
or your shell). Without `CRAWL4AI_VENV`, `~/.hermes/crawl4ai-venv` and then a
`crawl4ai` on PATH are probed.

## Config (optional env)

| Var | Default | Meaning |
|-----|---------|---------|
| `CRAWL4AI_VENV` | `~/.hermes/crawl4ai-venv` | venv containing crawl4ai |
| `CRAWL4AI_TIMEOUT` | `60` | per-URL timeout, seconds |
| `CRAWL4AI_MAX_CONCURRENCY` | `5` | parallel pages for crawl_batch |

## Development

```bash
uv venv .venv && uv pip install --python .venv/bin/python crawl4ai
.venv/bin/crawl4ai-setup
hermes plugins validate .          # manifest + security checks
CRAWL4AI_VENV=$PWD/.venv hermes crawl4ai
```

Test a tool directly through the bridge:

```bash
echo '{"tool":"crawl_url","args":{"url":"https://example.com"}}' \
  | CRAWL4AI_VENV=$PWD/.venv .venv/bin/python -c "..."  # see crawl4ai_tools.py
```

Artifacts (screenshots/PDFs) land in `$TMPDIR/hermes-crawl4ai/`.

## Crawl4AI docs (offline reference)

The upstream documentation source (`docs/md_v2` from
https://github.com/unclecode/crawl4ai, the source of docs.crawl4ai.com v0.9.x)
is vendored at `vendor/crawl4ai-docs/` and gitignored. Refresh with:

```bash
git clone --depth 1 https://github.com/unclecode/crawl4ai /tmp/c4a-src
cp -r /tmp/c4a-src/docs/md_v2 vendor/crawl4ai-docs
```

Most relevant pages for this plugin: `core/browser-crawler-config.md`,
`core/markdown-generation.md`, `core/cache-modes.md`,
`advanced/multi-url-crawling.md`, `advanced/crawl-dispatcher.md`.