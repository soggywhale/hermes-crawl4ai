#!/usr/bin/env python3
"""crawl4ai sidecar bridge — runs INSIDE the crawl4ai venv, never in Hermes.

Reads a JSON payload from stdin:  {"tool": "<name>", "args": {...}}
Writes the tool's JSON result to stdout.

All library output (crawl4ai's rich logs, banners) is redirected to stderr at
the file-descriptor level for the duration of the crawl, so stdout carries
only the final JSON result. The parent (crawl4ai_tools.py) parses stdout and
keeps stderr for error diagnostics.

This file is executed in place by the parent (crawl4ai_tools.py) as a
subprocess inside the crawl4ai venv; it must only use the standard library
plus crawl4ai.

This project uses Crawl4AI (https://github.com/unclecode/crawl4ai) for web
data extraction.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys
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


def _artifact_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "hermes-crawl4ai"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save_b64(b64: str, suffix: str) -> str | None:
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

    timeout = _env_int("CRAWL4AI_TIMEOUT", DEFAULT_TIMEOUT)

    async def _guarded():
        return await asyncio.wait_for(_go(), timeout=timeout)

    try:
        data = asyncio.run(_guarded())
    except asyncio.TimeoutError:
        return json.dumps({"success": False, "error": f"crawl timed out after {timeout}s", "url": url})
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}", "url": url})
    return json.dumps(data, ensure_ascii=False)


def _normalize_schema(schema: dict) -> dict:
    """Accept {field: css} shorthand or full per-field dicts; emit crawl4ai's
    {name, baseSelector, fields:[{name, selector, type}]} form.

    Reserved keys:
      _base: CSS selector for the repeating element when extracting lists
             (e.g. '.quote'). Without it, baseSelector is 'body' and list
             pages collapse to a single record.
    Per-field advanced form: {css|selector, name, type, multiple, attribute}.
    """
    schema = dict(schema)
    base = schema.pop("_base", None)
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
    return {"name": "hermes-extraction", "baseSelector": base or "body", "fields": fields}


def handle_extract_json(args: dict, **kwargs) -> str:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, JsonCssExtractionStrategy

    url = args.get("url", "")
    schema = args.get("schema") or {}
    if not url or not schema:
        return json.dumps({"success": False, "error": "url and schema are required"})

    try:
        normalized = _normalize_schema(schema)
    except ValueError as exc:
        return json.dumps({"success": False, "error": str(exc)})

    extraction = JsonCssExtractionStrategy(normalized)
    timeout = _env_int("CRAWL4AI_TIMEOUT", DEFAULT_TIMEOUT)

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

    async def _guarded():
        return await asyncio.wait_for(_go(), timeout=timeout)

    try:
        out = asyncio.run(_guarded())
    except asyncio.TimeoutError:
        return json.dumps({"success": False, "error": f"crawl timed out after {timeout}s", "url": url})
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}", "url": url})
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

    waves = max(1, -(-len(urls) // concurrency))
    timeout = _env_int("CRAWL4AI_TIMEOUT", DEFAULT_TIMEOUT) * waves + 30

    async def _guarded():
        return await asyncio.wait_for(_go(), timeout=timeout)

    try:
        out = asyncio.run(_guarded())
    except asyncio.TimeoutError:
        return json.dumps({"success": False, "error": f"batch timed out after {timeout}s"})
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}"})
    return json.dumps(out, ensure_ascii=False)


HANDLERS = {
    "crawl_url": handle_crawl_url,
    "extract_json": handle_extract_json,
    "crawl_batch": handle_crawl_batch,
}


def main() -> int:
    os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")

    try:
        payload = json.load(sys.stdin)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"success": False, "error": f"bad stdin payload: {exc}"}))
        return 1

    tool = payload.get("tool")
    args = payload.get("args") or {}
    handler = HANDLERS.get(tool)
    if handler is None:
        print(json.dumps({"success": False, "error": f"unknown tool '{tool}'"}))
        return 1

    # Redirect fd 1 (stdout) to stderr for the whole crawl so library logging
    # can never contaminate the JSON result; restore before writing output.
    real_stdout = os.dup(1)
    try:
        os.dup2(2, 1)
        result = handler(args)
    except Exception as exc:  # noqa: BLE001
        os.dup2(real_stdout, 1)
        print(json.dumps({"success": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    finally:
        os.dup2(real_stdout, 1)

    sys.stdout.write(result + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())