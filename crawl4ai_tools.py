"""Tool handlers for the crawl4ai toolset.

Runs crawl4ai's AsyncWebCrawler in-process (verified against crawl4ai 0.9.x).
The crawler is created per call and closed after: browser start/stop costs a
second or two, but keeping a pool alive across turns risks leaking a Chromium
process from a crashed or killed session. If latency becomes a problem this
can be upgraded to a module-level cached crawler with an idle-shutdown hook.

Crawl4AI attribution (required by its license):
This project uses Crawl4AI (https://github.com/unclecode/crawl4ai) for web
data extraction.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import tempfile
import time
from pathlib import Path

MAX_BATCH_URLS = 20
DEFAULT_TIMEOUT = 60
DEFAULT_CONCURRENCY = 5
DEFAULT_PAGE_LIMIT = 8000


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def check_available() -> bool:
    """Only expose the tools when crawl4ai is importable."""
    try:
        import crawl4ai  # noqa: F401
    except ImportError:
        return False
    return True


def _run(coro_factory, timeout: int | None = None):
    """Run an async crawl with a timeout guard; returns (result, error)."""
    timeout = timeout or _env_int("CRAWL4AI_TIMEOUT", DEFAULT_TIMEOUT)

    async def _wrapped():
        return await asyncio.wait_for(coro_factory(), timeout=timeout)

    try:
        return asyncio.run(_wrapped()), None
    except asyncio.TimeoutError:
        return None, f"crawl timed out after {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def _artifact_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "hermes-crawl4ai"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save_b64(b64: str, suffix: str) -> str | None:
    """Decode a base64 screenshot/pdf payload and save it; returns the path."""
    if not b64:
        return None
    try:
        blob = base64.b64decode(b64)
    except Exception:  # noqa: BLE001
        blob = str(b64).encode()
    path = _artifact_dir() / f"crawl-{int(time.time())}-{os.getpid()}.{suffix}"
    path.write_bytes(blob)
    return str(path)


def _result_to_json(result) -> dict:
    """Compact, serializable view of a CrawlResult (v0.9 CrawlResultContainer)."""
    out = {"success": bool(result.success), "url": str(result.url)}
    if not result.success:
        err = getattr(result, "error_message", None)
        out["error"] = str(err) if err else "unknown crawl error"
        return out

    md = getattr(result, "markdown", None)
    text = getattr(md, "raw_markdown", None)
    if text is None:
        text = md if isinstance(md, str) else (str(md) if md else "")
    out["markdown"] = text

    links = getattr(result, "links", None)
    if isinstance(links, dict):
        out["links"] = {
            "internal": len(links.get("internal", []) or []),
            "external": len(links.get("external", []) or []),
        }
    return out


async def _crawl_one(url: str, output: str, css_selector: str | None,
                     wait_for: str | None, viewport_width: int | None) -> dict:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    browser_conf = BrowserConfig(headless=True, verbose=False)
    if viewport_width:
        browser_conf.viewport_width = viewport_width

    run_conf = CrawlerRunConfig(
        css_selector=css_selector or None,
        wait_for=wait_for or None,
        screenshot=(output == "screenshot"),
        pdf=(output == "pdf"),
        verbose=False,
    )
    async with AsyncWebCrawler(config=browser_conf) as crawler:
        result = await crawler.arun(url=url, config=run_conf)

    data = _result_to_json(result)
    if not result.success:
        return data

    if output == "screenshot":
        path = _save_b64(getattr(result, "screenshot", None), "png")
        if path:
            data["screenshot"] = path
    elif output == "pdf":
        pdf = getattr(result, "pdf", None)
        if pdf:
            if isinstance(pdf, str):
                path = _save_b64(pdf, "pdf")
            else:
                slug = re.sub(r"[^a-z0-9]+", "-", url.lower()).strip("-")[:60] or "page"
                path = str(_artifact_dir() / f"crawl-{int(time.time())}-{slug}.pdf")
                Path(path).write_bytes(bytes(pdf))
            if path:
                data["pdf"] = path
    return data


def handle_crawl_url(args: dict, **kwargs) -> str:
    url = args.get("url", "")
    output = args.get("output", "markdown")
    if not url:
        return json.dumps({"success": False, "error": "url is required"})

    async def _go():
        return await _crawl_one(
            url, output,
            args.get("css_selector"), args.get("wait_for"), args.get("max_width"),
        )

    data, err = _run(_go)
    if err:
        return json.dumps({"success": False, "error": err, "url": url})
    return json.dumps(data, ensure_ascii=False)


def _normalize_schema(schema: dict) -> dict:
    """Accept {field: css} shorthand or full per-field dicts; emit crawl4ai's
    {name, baseSelector, fields:[{name, selector, type}]} form.

    Reserved keys (stripped from fields):
      _base: CSS selector for the repeating element when extracting lists
             (e.g. '.quote' on quotes.toscrape.com). Without it, baseSelector
             is 'body' and list pages collapse to a single record.
    Per-field advanced form: {css|selector, name, type, multiple, attribute}.
    """
    base = schema.pop("_base", None) if "_base" in schema else None
    fields = []
    for name, spec in schema.items():
        if isinstance(spec, str):
            fields.append({"name": name, "selector": spec, "type": "text"})
        elif isinstance(spec, dict):
            selector = spec.get("css") or spec.get("selector") or ""
            f = {
                "name": spec.get("name", name),
                "selector": selector,
                "type": spec.get("type", "text"),
            }
            if "multiple" in spec:
                f["multiple"] = bool(spec["multiple"])
            if "attribute" in spec:
                f["attribute"] = spec["attribute"]
            fields.append(f)
        else:
            raise ValueError(f"bad schema entry for '{name}': expected a CSS string or object")
    out = {"name": "hermes-extraction", "baseSelector": base or "body", "fields": fields}
    return out


def handle_extract_json(args: dict, **kwargs) -> str:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, JsonCssExtractionStrategy

    url = args.get("url", "")
    schema = args.get("schema") or {}
    if not url or not schema:
        return json.dumps({"success": False, "error": "url and schema are required"})

    try:
        normalized = _normalize_schema(dict(schema))
    except ValueError as exc:
        return json.dumps({"success": False, "error": str(exc)})

    extraction = JsonCssExtractionStrategy(normalized)

    async def _go():
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
            result = await crawler.arun(
                url=url,
                config=CrawlerRunConfig(extraction_strategy=extraction, verbose=False),
            )
        if not result.success:
            return {"success": False,
                    "error": str(getattr(result, "error_message", "") or "crawl failed"),
                    "url": url}
        data = getattr(result, "extracted_content", None)
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = {"raw": data}
        return {"success": True, "url": url, "data": data}

    out, err = _run(_go)
    if err:
        return json.dumps({"success": False, "error": err, "url": url})
    return json.dumps(out, ensure_ascii=False)


def handle_crawl_batch(args: dict, **kwargs) -> str:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, MemoryAdaptiveDispatcher

    urls = args.get("urls") or []
    limit = args.get("per_page_limit", DEFAULT_PAGE_LIMIT)
    if not urls:
        return json.dumps({"success": False, "error": "urls is required"})
    urls = [str(u) for u in urls][:MAX_BATCH_URLS]
    concurrency = min(_env_int("CRAWL4AI_MAX_CONCURRENCY", DEFAULT_CONCURRENCY), len(urls))

    async def _go():
        dispatcher = MemoryAdaptiveDispatcher(
            memory_threshold_percent=80.0,
            max_session_permit=concurrency,
        )
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
            results = await crawler.arun_many(
                urls=urls,
                config=CrawlerRunConfig(verbose=False),
                dispatcher=dispatcher,
            )
        pages = []
        for r in results:
            item = _result_to_json(r)
            md = item.get("markdown")
            if item.get("success") and isinstance(md, str):
                if len(md) > limit:
                    item["markdown"] = md[:limit] + f"\n\n... [truncated, {len(md) - limit} chars omitted]"
                item["markdown_chars"] = len(md)
            pages.append(item)
        return {"success": True, "count": len(pages), "pages": pages}

    # generous timeout: per-URL timeout * waves
    waves = max(1, -(-len(urls) // concurrency))
    out, err = _run(_go, timeout=_env_int("CRAWL4AI_TIMEOUT", DEFAULT_TIMEOUT) * waves + 30)
    if err:
        return json.dumps({"success": False, "error": err})
    return json.dumps(out, ensure_ascii=False)


def handle_cli(args=None, **kwargs) -> str:
    """`hermes crawl4ai` — check the backend installation."""
    try:
        import crawl4ai
        try:
            from crawl4ai.__version__ import __version__ as ver
        except ImportError:
            ver = "?"
        lines = [f"crawl4ai {ver} installed."]
    except ImportError:
        return (
            "crawl4ai is not installed in the Hermes environment.\n"
            "The plugin declares it in pyproject.toml; run `hermes pm install` to sync, "
            "then set up the browser once with crawl4ai-setup in the Hermes venv."
        )

    try:
        from playwright._impl._driver import compute_driver_executable  # type: ignore
        lines.append("Playwright present.")
    except Exception:  # noqa: BLE001
        pass
    lines.append(
        "If crawls fail with browser errors, run once in the Hermes venv:\n"
        "  crawl4ai-setup   (or: python -m playwright install --with-deps chromium)"
    )
    lines.append("Tools: crawl_url, extract_json, crawl_batch (toolset: crawl4ai)")
    return "\n".join(lines)