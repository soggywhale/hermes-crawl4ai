# AGENTS.md — hermes-crawl4ai

Orientation for any agent (or human) picking up this repo cold.

## What this is

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that
exposes Crawl4AI as three tools: `crawl_url` (one page → clean markdown,
optional screenshot/PDF), `extract_json` (CSS-schema structured extraction,
no LLM), `crawl_batch` (up to 20 URLs via the memory-adaptive dispatcher).

## The one architectural fact that matters

**crawl4ai NEVER runs inside Hermes' Python environment.** It pins
`snowballstemmer~=2.2` while Hermes core pins `==3.2.1` on Python 3.14, and
plugin dependency overrides are not permitted. So:

- `pyproject.toml` declares **zero** Python dependencies on purpose. Do not
  add crawl4ai (or Playwright, litellm, etc.) to it.
- `plugin.yaml` declares `python_runtime: external`.
- Every crawl is a **subprocess**: `crawl4ai_tools.py` locates a venv that
  contains crawl4ai, then runs `bridge.py` inside it. The bridge speaks JSON
  over stdio: reads `{"tool": "<name>", "args": {...}}` on stdin, writes one
  JSON result line on stdout. All crawl4ai logging is fd-redirected to stderr
  so stdout stays pure JSON.

Venv resolution order (`crawl4ai_tools.py::_find_python`):
1. `$CRAWL4AI_VENV/bin/python`
2. `~/.hermes/crawl4ai-venv/bin/python`
3. a `crawl4ai` console script on PATH (venv derived from its shebang)

If none is found, `check_available()` returns False and the tools are simply
not registered — that is the designed degradation, not a bug.

## File map

| File | Role |
|------|------|
| `__init__.py` | Plugin entry point: `register(ctx)` wires tools, CLI, and `check_available` |
| `crawl4ai_schemas.py` | The three tool schemas (names, descriptions, JSON-schema params) |
| `crawl4ai_tools.py` | Hermes-side handlers: venv discovery, subprocess spawn, JSON parsing, `hermes crawl4ai` CLI check |
| `bridge.py` | Runs INSIDE the crawl4ai venv: stdlib + crawl4ai only; dispatch table `HANDLERS`; artifact saving |
| `plugin.yaml` | Plugin manifest (name, version, `python_runtime: external`, optional env) |
| `pyproject.toml` | Packaging metadata only — no dependencies, by design |
| `vendor/crawl4ai-docs/` | Offline copy of upstream docs (gitignored). See README "Crawl4AI docs" |

## Conventions when editing

- `bridge.py` must stay importable with **only stdlib + crawl4ai**. No Hermes
  imports, no third-party libs beyond what crawl4ai already pulls in.
- Every bridge handler returns a JSON *string* with `success` first; errors
  are `{"success": false, "error": "..."}` — never raise out of a handler.
- Tool schemas in `crawl4ai_schemas.py` and handlers in `crawl4ai_tools.py`
  must stay in sync (same arg names, same result shape).
- Version lives in `plugin.yaml` AND `pyproject.toml` — bump both together.
- Artifacts (screenshots/PDFs) go to `$TMPDIR/hermes-crawl4ai/`, never the repo.
- No machine-local absolute paths in committed files (this repo is published
  at https://github.com/soggywhale/hermes-crawl4ai).

## Setup & verify

```bash
# one-time: sidecar venv (README has the full steps)
uv venv ~/.hermes/crawl4ai-venv
uv pip install --python ~/.hermes/crawl4ai-venv/bin/python crawl4ai
~/.hermes/crawl4ai-venv/bin/crawl4ai-setup   # Playwright Chromium

# health check through Hermes
hermes crawl4ai
```

## Testing a tool directly (no Hermes needed)

The bridge is self-contained; feed it JSON on stdin:

```bash
echo '{"tool":"crawl_url","args":{"url":"https://example.com"}}' \
  | ~/.hermes/crawl4ai-venv/bin/python bridge.py
```

Expected: one JSON line on stdout with `markdown` (and `links` counts).
stderr carries crawl4ai's logs — ignore them unless stdout is empty.

For `extract_json`, the schema uses `_base` for list pages:

```bash
echo '{"tool":"extract_json","args":{"url":"https://example.com",
  "schema":{"_base":".quote","text":".text","author":".author"}}}' \
  | ~/.hermes/crawl4ai-venv/bin/python bridge.py
```

## Pitfalls

- **stdout contamination**: anything printed to fd 1 by library code lands in
  the JSON channel. `bridge.py::main` redirects fd 1 → fd 2 around the whole
  crawl; keep that invariant if you touch the bridge.
- **Timeouts are two-layer**: `CRAWL4AI_TIMEOUT` (per crawl, default 60s)
  inside the bridge; `SUBPROCESS_TIMEOUT` (300s hard cap) in
  `crawl4ai_tools.py`. Batch timeout scales with waves of concurrency.
- **`extract_json` lists need `_base`**: without it the base selector is
  `body` and a list page collapses to one record (see `_normalize_schema`).
- **Don't "fix" the snowballstemmer conflict** by adding a dependency or an
  override — the sidecar isolation is the architecture, not a workaround.

## Reference docs

Upstream crawl4ai source docs are vendored at `vendor/crawl4ai-docs/`
(gitignored; refresh command in README.md). Most relevant:
`core/browser-crawler-config.md`, `core/markdown-generation.md`,
`core/cache-modes.md`, `advanced/multi-url-crawling.md`,
`advanced/crawl-dispatcher.md`. Live site: https://docs.crawl4ai.com/